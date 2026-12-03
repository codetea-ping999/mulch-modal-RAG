-- 0001: Entity-Grounded RAG のメタデータ層 (rag スキーマ)
--
-- 利用者の既存テーブルには手を入れず、その横に rag スキーマだけを置く。
--   schema_catalog : 既存テーブル/列/外部キーの目録 (スキーマ = 知識グラフ)
--   asset          : 画像・PDF・音声などの元ファイル
--   evidence       : 検索できる最小単位の証拠 (文の一節、画像領域、セル、音声区間、DB行)
--   representation : 証拠ごとの複数の表現 (raw / ocr / caption / embedding ...)
--   evidence_link  : 証拠と既存DBのエンティティ行の紐づけ
-- 加えて、埋め込みを「DBから派生するビュー」として同期するためのキューを持つ。

CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA IF NOT EXISTS rag;

CREATE TABLE IF NOT EXISTS rag.schema_migrations (
    version     text PRIMARY KEY,
    applied_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- schema_catalog: 1行 = 1列。外部キーは fk_to に "schema.table.column" で持つ。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag.schema_catalog (
    table_schema  text NOT NULL,
    table_name    text NOT NULL,
    column_name   text NOT NULL,
    data_type     text NOT NULL,
    is_pk         boolean NOT NULL DEFAULT false,
    fk_to         text,
    description   text,
    embedding     vector,
    refreshed_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (table_schema, table_name, column_name)
);

-- ---------------------------------------------------------------------------
-- asset: 元ファイル。中身はDBに入れず URI と sha256 で指す。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag.asset (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    uri         text NOT NULL,
    mime        text NOT NULL,
    sha256      text,
    metadata    jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (uri)
);

-- ---------------------------------------------------------------------------
-- evidence: 証拠。locator はモダリティごとの座標で、そのまま回答の引用になる。
--   row   : {"kind":"row","table":"shop.claim","pk":{"id":3},"column":"body"}
--   page  : {"kind":"page","page":2,"bbox":[x0,y0,x1,y1]}
--   time  : {"kind":"time","start_ms":1000,"end_ms":4200}
--   image : {"kind":"image","bbox":[x0,y0,x1,y1]}  (bbox 省略で画像全体)
-- asset 由来なら asset_id、DB行由来なら source_table/source_pk を持つ。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag.evidence (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id      bigint REFERENCES rag.asset (id) ON DELETE CASCADE,
    source_table  text,
    source_pk     jsonb,
    modality      text NOT NULL CHECK (modality IN ('text', 'image', 'table', 'audio', 'video', 'equation', 'row')),
    locator       jsonb NOT NULL,
    metadata      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CHECK ((asset_id IS NOT NULL) <> (source_table IS NOT NULL)),
    CHECK (locator ? 'kind')
);

-- 同じ座標の証拠は1つだけ (再取り込みを冪等にする)
CREATE UNIQUE INDEX IF NOT EXISTS evidence_asset_locator_uq
    ON rag.evidence (asset_id, locator) WHERE asset_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS evidence_row_locator_uq
    ON rag.evidence (source_table, locator) WHERE source_table IS NOT NULL;

-- ---------------------------------------------------------------------------
-- representation: 1つの証拠が複数の表現を持つ。新モダリティ = 表現の追加。
--   kind=embedding のときは vector を持ち、derived_from に元表現を指す。
--   vector は次元を固定しない (複数モデル併存のため)。ANN索引はモデルごとに
--   部分式インデックスで張る:
--     CREATE INDEX ON rag.representation
--       USING hnsw ((vector::vector(384)) vector_cosine_ops)
--       WHERE model = 'xxx';
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag.representation (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    evidence_id   bigint NOT NULL REFERENCES rag.evidence (id) ON DELETE CASCADE,
    kind          text NOT NULL CHECK (kind IN ('raw', 'ocr', 'caption', 'transcript', 'table_md', 'embedding')),
    model         text NOT NULL DEFAULT '',
    text          text,
    vector        vector,
    derived_from  bigint REFERENCES rag.representation (id) ON DELETE CASCADE,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CHECK ((kind = 'embedding') = (vector IS NOT NULL)),
    CHECK (kind = 'embedding' OR text IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS representation_uq
    ON rag.representation (evidence_id, kind, model, coalesce(derived_from, 0));

-- ---------------------------------------------------------------------------
-- evidence_link: 証拠 → エンティティ行。role は 'self' (その行自身) や
-- 'fk:product_id' (外部キーを辿った先) など。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag.evidence_link (
    evidence_id   bigint NOT NULL REFERENCES rag.evidence (id) ON DELETE CASCADE,
    entity_table  text NOT NULL,
    entity_pk     jsonb NOT NULL,
    role          text NOT NULL DEFAULT 'mention',
    confidence    real NOT NULL DEFAULT 1.0 CHECK (confidence >= 0 AND confidence <= 1),
    PRIMARY KEY (evidence_id, entity_table, entity_pk, role)
);

CREATE INDEX IF NOT EXISTS evidence_link_entity_idx
    ON rag.evidence_link (entity_table, entity_pk);

-- ---------------------------------------------------------------------------
-- embedding_queue: テキスト表現が増えたり変わったら、埋め込みの再計算を積む。
-- 「DBが真実、ベクトルは索引」を守るための同期機構 (pgai Vectorizer の発想)。
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag.embedding_queue (
    representation_id  bigint PRIMARY KEY REFERENCES rag.representation (id) ON DELETE CASCADE,
    enqueued_at        timestamptz NOT NULL DEFAULT now(),
    attempts           int NOT NULL DEFAULT 0,
    last_error         text
);

CREATE OR REPLACE FUNCTION rag.enqueue_embedding() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind <> 'embedding' THEN
        -- 古い埋め込みは捨てて作り直す
        IF TG_OP = 'UPDATE' THEN
            DELETE FROM rag.representation
             WHERE derived_from = NEW.id AND kind = 'embedding';
        END IF;
        INSERT INTO rag.embedding_queue (representation_id)
        VALUES (NEW.id)
        ON CONFLICT (representation_id)
        DO UPDATE SET enqueued_at = now(), attempts = 0, last_error = NULL;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS representation_enqueue_embedding ON rag.representation;
CREATE TRIGGER representation_enqueue_embedding
    AFTER INSERT OR UPDATE OF text ON rag.representation
    FOR EACH ROW EXECUTE FUNCTION rag.enqueue_embedding();

-- ---------------------------------------------------------------------------
-- source_change_queue: 利用者のテーブルの変更検知 (CDC の最小版)。
-- 取り込み対象テーブルに rag.track_source_changes() をトリガーとして付ける:
--   CREATE TRIGGER rag_track AFTER INSERT OR UPDATE OR DELETE ON shop.claim
--     FOR EACH ROW EXECUTE FUNCTION rag.track_source_changes('id');
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag.source_change_queue (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_table  text NOT NULL,
    source_pk     jsonb NOT NULL,
    op            text NOT NULL CHECK (op IN ('INSERT', 'UPDATE', 'DELETE')),
    enqueued_at   timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION rag.track_source_changes() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    pk_cols text[] := TG_ARGV;
    rec     jsonb;
    pk      jsonb := '{}'::jsonb;
    col     text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        rec := to_jsonb(OLD);
    ELSE
        rec := to_jsonb(NEW);
    END IF;
    FOREACH col IN ARRAY pk_cols LOOP
        pk := pk || jsonb_build_object(col, rec -> col);
    END LOOP;
    INSERT INTO rag.source_change_queue (source_table, source_pk, op)
    VALUES (TG_TABLE_SCHEMA || '.' || TG_TABLE_NAME, pk, TG_OP);
    RETURN NULL;
END;
$$;

INSERT INTO rag.schema_migrations (version) VALUES ('0001_rag_schema')
ON CONFLICT DO NOTHING;
