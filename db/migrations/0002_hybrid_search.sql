-- 0002: 先絞り + ハイブリッド検索 (ベクトル + キーワードを RRF で統合)
--
-- RRF の SQL 構成は pgvector-python の examples/hybrid_search/rrf.py
-- (MIT License, Copyright (c) 2021-2026 Andrew Kane) を元に、次の点を変えている:
--   * 対象を rag.representation にし、結果を evidence 単位にまとめる
--   * evidence_link による「先絞り」(エンティティで候補を限定してから検索)
--   * 日本語向けに、キーワード側を「文字 2-gram の被覆率 + 語の完全一致数」で採点
--     (pg_bigm 相当の考え方を拡張なしで実現。pg_bigm 導入後は索引で高速化する)
-- ライセンス全文は third_party/licenses/pgvector-python.LICENSE.txt を参照。

CREATE OR REPLACE FUNCTION rag.hybrid_search(
    p_query         text,
    p_query_vec     vector DEFAULT NULL,
    p_model         text DEFAULT NULL,
    p_k             int DEFAULT 10,
    p_entity_table  text DEFAULT NULL,
    p_entity_pks    jsonb[] DEFAULT NULL,
    p_rrf_k         int DEFAULT 60,
    p_candidates    int DEFAULT 50,
    p_min_coverage  float8 DEFAULT 0.5
)
RETURNS TABLE (
    evidence_id     bigint,
    score           double precision,
    semantic_rank   bigint,
    keyword_rank    bigint,
    modality        text,
    locator         jsonb,
    asset_uri       text,
    snippet         text
)
LANGUAGE sql STABLE AS $$
WITH candidate AS (
    -- 先絞り: エンティティ指定があれば、それに紐づく証拠だけを候補にする
    SELECT e.id
      FROM rag.evidence e
     WHERE p_entity_table IS NULL
        OR EXISTS (
            SELECT 1 FROM rag.evidence_link l
             WHERE l.evidence_id = e.id
               AND l.entity_table = p_entity_table
               AND (p_entity_pks IS NULL OR l.entity_pk = ANY (p_entity_pks))
        )
),
semantic AS (
    SELECT s.evidence_id, RANK() OVER (ORDER BY s.distance) AS rank
      FROM (
        SELECT r.evidence_id, min(r.vector <=> p_query_vec) AS distance
          FROM rag.representation r
          JOIN candidate c ON c.id = r.evidence_id
         WHERE p_query_vec IS NOT NULL
           AND r.kind = 'embedding'
           AND r.model = p_model
           AND vector_dims(r.vector) = vector_dims(p_query_vec)
         GROUP BY r.evidence_id
         ORDER BY distance
         LIMIT p_candidates
      ) s
),
terms AS (
    SELECT DISTINCT lower(t) AS term
      FROM regexp_split_to_table(btrim(coalesce(p_query, '')), '\s+') AS t
     WHERE t <> ''
),
grams AS (
    -- 日本語は空白で区切られないので、語を文字 2-gram に分けて照合する (pg_bigm と同じ考え方)
    SELECT DISTINCT CASE WHEN length(term) < 2 THEN term ELSE substr(term, i, 2) END AS gram
      FROM terms, generate_series(1, greatest(length(term) - 1, 1)) AS i
),
keyword AS (
    SELECT k.evidence_id, RANK() OVER (ORDER BY k.kscore DESC) AS rank
      FROM (
        SELECT m.evidence_id, max(m.coverage + m.exact) AS kscore
          FROM (
            SELECT r.evidence_id,
                   (SELECT count(*) FROM grams WHERE strpos(lower(r.text), grams.gram) > 0)::float8
                     / greatest((SELECT count(*) FROM grams), 1)        AS coverage,
                   (SELECT count(*) FROM terms WHERE strpos(lower(r.text), terms.term) > 0)
                                                                        AS exact
              FROM rag.representation r
              JOIN candidate c ON c.id = r.evidence_id
             WHERE r.kind <> 'embedding'
          ) m
         WHERE m.coverage >= p_min_coverage
         GROUP BY m.evidence_id
         ORDER BY kscore DESC
         LIMIT p_candidates
      ) k
),
fused AS (
    SELECT coalesce(s.evidence_id, k.evidence_id) AS evidence_id,
           coalesce(1.0 / (p_rrf_k + s.rank), 0.0)
         + coalesce(1.0 / (p_rrf_k + k.rank), 0.0) AS score,
           s.rank AS semantic_rank,
           k.rank AS keyword_rank
      FROM semantic s
      FULL OUTER JOIN keyword k ON s.evidence_id = k.evidence_id
)
SELECT f.evidence_id,
       f.score::double precision,
       f.semantic_rank,
       f.keyword_rank,
       e.modality,
       e.locator,
       a.uri AS asset_uri,
       (SELECT left(r.text, 200)
          FROM rag.representation r
         WHERE r.evidence_id = e.id AND r.kind <> 'embedding'
         ORDER BY CASE r.kind WHEN 'raw' THEN 0 WHEN 'caption' THEN 1 ELSE 2 END, r.id
         LIMIT 1) AS snippet
  FROM fused f
  JOIN rag.evidence e ON e.id = f.evidence_id
  LEFT JOIN rag.asset a ON a.id = e.asset_id
 ORDER BY f.score DESC, f.evidence_id
 LIMIT p_k;
$$;

INSERT INTO rag.schema_migrations (version) VALUES ('0002_hybrid_search')
ON CONFLICT DO NOTHING;
