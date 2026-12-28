# mulch-modal-rag

[English](README.en.md)

![架空の商品42に対象を絞り、キーワードとベクトルの順位を統合しレビュー91の本文まで辿る例](docs/trace.svg)

「蓋が割れていた」という記述はどの商品に対する、どのレビューにあるのか。商品を指定して検索し、結果の表名・主キー・列名から原文を確認できます。図のIDは架空で、付属デモとは異なります。

[検索SQL](db/migrations/0002_hybrid_search.sql)はキーワードとベクトルの順位をRRFで統合します。既定のハッシュ埋め込みは動作確認用です。意味検索の精度は示せません。PDFの自動解析や画像埋め込みは今後の予定です。

> 現在は **フェーズ0 (土台)** です。DB スキーマ、サンプルDB、取り込み、座標付きハイブリッド検索、CI までが入っています。
> LLM によるクエリ計画と回答生成はフェーズ1で追加します。

## 6つの原則

1. **DB が真実、ベクトルは索引**: 埋め込みは DB から派生するビュー。元が変わればキューで作り直す
2. **チャンクではなくエンティティ**: 文の一節・画像の領域・セル・音声区間はすべて「証拠」で、エンティティ行に紐づく
3. **スキーマがそのまま知識グラフ**: 外部キーをグラフの辺とみなす。別途グラフDBは作らない
4. **質問をクエリ計画にコンパイルする**: SQL フィルタ、関係の探索、ベクトル検索を組み合わせる (フェーズ1)
5. **根拠は座標で返す**: `shop.claim[id=3].body` や `p.2 bbox=[...]` の形で引用する
6. **モダリティは表現の一つ**: 1つの証拠が raw / ocr / caption / embedding など複数の表現を持つ

## クイックスタート

デモは接続先にマイグレーションとサンプルデータを書き込みます。既存DBを避け、信頼できるローカル環境でポート5432を専用に確保し、Composeの既定ポートを使ってください。

必要なもの: Docker、Python 3.11 以上 (推奨は [uv](https://github.com/astral-sh/uv))。

```bash
# 1. サンプルDB入りの Postgres + pgvector を起動 (rag スキーマと shop スキーマが自動で入る)
docker compose up -d --wait

# 2. Python パッケージを入れる
uv venv && uv pip install -e ".[dev]"
export MMRAG_DATABASE_URL=postgresql://mmrag:mmrag@localhost:5432/mmrag
export MMRAG_EMBEDDER=hashing

# 3. サンプルDBで「目録 → 取り込み → 埋め込み → 検索」を一通り動かす
.venv/bin/mmrag demo
```

`mmrag demo` の出力例:

```
> ヒビ 割れ (先絞り: shop.product [{'id': 2}])
 1. score=0.0328 [row] shop.product_image[id=5].alt_text
    ガラスの蓋に斜めに入ったヒビと、へこんだ外箱
 2. score=0.0325 [row] shop.product_image[id=4].alt_text
    蓋のつまみが割れて破片が箱の中に散らばっている
 3. score=0.0323 [row] shop.review[id=10].body
    ガラスの蓋にヒビが入っていました。緩衝材が少ない印象です。
```

結果はすべて `shop.claim[id=4].body` のような座標付きです。2つ目の質問は、外部キーで商品 id=2 に
紐づく証拠だけに先に絞ってから検索しています。

下記は `source .venv/bin/activate` の実行後に使えます。個別のコマンドは `mmrag --help` を参照してください。

```bash
mmrag catalog shop                         # 外部キーを辺として目録化
mmrag ingest-rows shop.claim body          # DB の自由記述列を証拠にする
mmrag ingest-content-list examples/manual_content_list.json \
      --uri sample://manuals/kettle.pdf --link shop.product '{"id": 3}'
mmrag embed                                # 埋め込みキューを処理
mmrag search "保証期間" --entity-table shop.product --entity-pk '{"id": 3}'
```

## 構成

```
db/
  migrations/      rag スキーマ (証拠・表現・紐づけ・目録・同期キュー) と検索関数
  sample/          サンプルDB: 小さなECサイト (商品・注文・レビュー・クレーム・画像)
docker/initdb/     コンテナ初回起動時にマイグレーションとサンプルを流すスクリプト
src/mmrag/
  locator.py       証拠の座標 (row / page / image / time)
  catalog.py       スキーマ自動収集と外部キー (グラフの辺)
  ingest/rows.py   DB の行 → 証拠 (自身と外部キー先に紐づけ)
  ingest/content_list.py  解析済み文書 (RAG-Anything / MinerU 形式) → 証拠
  embed.py         埋め込みの差し替え口 (既定はテスト用のハッシュ埋め込み)
  worker.py        埋め込み同期キューの処理
  search.py        先絞り + ハイブリッド検索 (RRF)
docs/prior-art.md  先行OSSの調査と取り込み方針 (ライセンス付き)
```

### rag スキーマ

| テーブル | 役割 |
|---|---|
| `rag.schema_catalog` | 既存テーブルの列・主キー・外部キー・コメント。外部キーがグラフの辺 |
| `rag.asset` | 画像・PDF・音声などの元ファイル (URI で指す) |
| `rag.evidence` | 検索できる最小単位の証拠。`locator` に座標を持つ |
| `rag.representation` | 証拠ごとの表現 (raw / ocr / caption / table_md / embedding ...) |
| `rag.evidence_link` | 証拠とエンティティ行の紐づけ (`self`, `fk:product_id` など) |
| `rag.embedding_queue` | テキスト表現が変わったら埋め込みを作り直すためのキュー |
| `rag.source_change_queue` | 利用者のテーブルの変更検知 (`rag.track_source_changes()` トリガー) |

## 開発

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/pytest -m "not integration"                # DB 不要の単体テスト
MMRAG_TEST_ADMIN_URL=postgresql://mmrag:mmrag@localhost:5432/postgres \
  .venv/bin/pytest -m integration                    # Postgres を使う通しテスト
```

統合テストは安全のため、通常の接続先 `MMRAG_DATABASE_URL` は使いません。
専用の管理用DSN `MMRAG_TEST_ADMIN_URL` を使って、テストごとに `mmrag_test_<ランダム>` という
新しいDBを作り、そこだけで実行して最後に消します。既存のDBには DDL を流しません。
`MMRAG_TEST_ADMIN_URL` が無い場合は接続せずにスキップし、`MMRAG_DATABASE_URL` と同じDBを
指している場合は接続前に失敗します。

残余リスク: テストの途中で管理用接続が切れると、使い捨てDBを削除できずに残ることがあります。
安全のため自動の再接続や再削除はしません。その場合は残ったDB名をエラー
(`TestDatabaseCleanupError`、またはテスト失敗時の例外に添えられた注記) で知らせるので、
手動で `DROP DATABASE mmrag_test_...` を実行してください。CI のような使い捨て環境では
コンテナごと消えるので影響はありません。

## ロードマップ

- **フェーズ0 土台** (このリポジトリの現状): スキーマ、サンプルDB、取り込み、座標付き検索、CI
- **フェーズ1 テキスト + DB**: 実際の埋め込みモデル、クエリ計画 DSL と実行器、Claude による座標付き回答、評価セット、pg_bigm
- **フェーズ2 画像と PDF**: Docling などで PDF をページと領域に分解、キャプションと画像埋め込み、エンティティへの自動紐づけ
- **フェーズ3 汎用化**: 論理レプリケーションによる変更検知、MySQL などのアダプタ、音声、Web UI

設計の詳細は設計ドキュメント「DB中心マルチモーダルRAG 設計ドキュメント」を参照してください。
取り込んだ OSS とライセンスは [docs/prior-art.md](docs/prior-art.md) と [NOTICE](NOTICE) にまとめています。

## ライセンス

[MIT](LICENSE)。第三者の成果物については [NOTICE](NOTICE) を参照してください。
