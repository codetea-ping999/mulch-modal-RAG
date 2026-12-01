# 先行OSSの調査と取り込み方針

「似たリポジトリを吸収して土台を作る」方針で、マルチモーダルRAG と DB 中心の検索に関わる OSS を調べ、
**ライセンスを確認したうえで** 何をどう取り込むかを決めた (調査日: 2026-12-01)。

原則は次の3つ。

1. **丸ごとのコピーはしない。** 本リポジトリの核 (エンティティ接地、座標付き引用) は自前で書く。
2. **取り込むのは許容的ライセンス (MIT / Apache-2.0 / BSD / PostgreSQL) のものだけ。**
   コードを改変して取り込んだ場合は `NOTICE` と `third_party/licenses/` に出典とライセンス全文を置く。
3. **ライセンスが不明・非互換・追加条項付きのものは参考にとどめ**、同梱しない。

## 取り込んだもの

| OSS | ライセンス | 取り込み方 | 本リポジトリでの場所 |
|---|---|---|---|
| [pgvector](https://github.com/pgvector/pgvector) | PostgreSQL | 依存 (Docker イメージ `pgvector/pgvector:pg17`) | `docker-compose.yml`, `rag.representation.vector` |
| [pgvector-python](https://github.com/pgvector/pgvector-python) | MIT | **コードを改変して取り込み**: `examples/hybrid_search/rrf.py` の RRF の SQL 構成 | `db/migrations/0002_hybrid_search.sql` (出典を明記) |
| [psycopg 3](https://github.com/psycopg/psycopg) | LGPL-3.0 | 依存 (Python パッケージ、改変なし・動的リンク) | `src/mmrag/db.py` |
| [RAG-Anything](https://github.com/HKUDS/RAG-Anything) | MIT | **入力形式の互換**: 解析済み文書の「content list」をそのまま取り込める。コードは流用なし | `src/mmrag/ingest/content_list.py` |
| [pgai](https://github.com/timescale/pgai) | PostgreSQL | **設計の取り込み**: Vectorizer の「トリガー + キューで埋め込みを元データと同期する」考え方。コードは流用なし | `rag.embedding_queue`, `rag.enqueue_embedding()`, `src/mmrag/worker.py` |

## 参考にとどめたもの (次のフェーズの候補)

| OSS | ライセンス | 参考にした点 | 扱い |
|---|---|---|---|
| [LightRAG](https://github.com/HKUDS/LightRAG) | MIT | エンティティと関係のグラフで検索を広げる | 本プロジェクトは LLM でグラフを抽出せず、**DB の外部キーをそのままグラフにする** (`rag.schema_catalog.fk_to`)。ここが差分 |
| [Microsoft GraphRAG](https://github.com/microsoft/graphrag) | MIT | コミュニティ要約による大域的な質問への回答 | フェーズ3以降、エンティティ集合の要約として検討 |
| [Vanna](https://github.com/vanna-ai/vanna) | MIT | DDL・ドキュメント・過去の SQL を検索して Text-to-SQL | フェーズ1の「スキーマリンク → 計画生成」で、`schema_catalog` の使い方の参考 |
| [Docling](https://github.com/docling-project/docling) | MIT | PDF 解析結果がページと bbox の出所 (provenance) を持つ | フェーズ2の PDF 解析の第一候補。出力を content list に変換して取り込む |
| [ColPali](https://github.com/illuin-tech/colpali) | MIT (コード。モデル重みは個別ライセンス) | ページ画像を直接埋め込む検索 | `representation` の1種 (kind=embedding, 別 model) として後から追加できる |
| [RAGFlow](https://github.com/infiniflow/ragflow) | Apache-2.0 | 文書解析 (DeepDoc) と引用の見せ方 | UI と引用表示の参考。コードは取り込まない |
| [MinerU](https://github.com/opendatalab/MinerU) | Apache-2.0 + 追加条項 (MinerU Open Source License) | content list 形式の出力元 | 追加条項があるため同梱しない。利用者が別途インストールして出力 JSON を渡す形にする |
| [pg_bigm](https://github.com/pgbigm/pg_bigm) | PostgreSQL | 日本語の 2-gram 全文検索 | 公式 pgvector イメージに含まれずビルドが必要なため、フェーズ1でカスタムイメージ化を検討。それまでは拡張なしの SQL で「文字 2-gram の被覆率」を計算して同じ考え方で採点する (`rag.hybrid_search`) |

## 採用を見送ったもの

| OSS | ライセンス | 理由 |
|---|---|---|
| [PyMuPDF](https://github.com/pymupdf/PyMuPDF) | AGPL-3.0 または商用 | 設計ドキュメントで PDF 解析の候補にしていたが、AGPL は本リポジトリの MIT と組み合わせると配布条件が重くなる。**pypdfium2 (Apache-2.0 / BSD-3-Clause) か Docling (MIT) に置き換える** |

## 本プロジェクトの差分 (何が新しいか)

上の OSS はいずれも「文書 (ファイル) を検索する」ことが出発点で、DB は保存先にすぎない。
本プロジェクトは逆に **DB を一次情報源にし、ファイル由来の証拠も DB の行 (エンティティ) に紐づける**。

- 証拠の単位はチャンクではなく `rag.evidence` で、DB の行もファイルの領域も同じ表で扱う
- 外部キーがそのまま知識グラフになり、検索前に構造条件で候補を絞れる (`rag.hybrid_search` の `p_entity_table`)
- 引用は `locator` の座標 (`table/pk/column` や `page/bbox`) で返す
