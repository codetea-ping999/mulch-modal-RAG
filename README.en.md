# mulch-modal-RAG

[日本語](README.md) · [Search SQL](db/migrations/0002_hybrid_search.sql) · [CLI](src/mmrag/cli.py)

Which review mentions a cracked lid? Narrow the search to one product, combine keyword and vector ranks, then follow the result to the exact field in PostgreSQL.

![Fictional product 42 leads to the body of review 91 through keyword and vector rank fusion](docs/trace.svg)

The illustration uses invented IDs. In `shop.review[id=91].body`, the table, primary key and column identify the source. Reciprocal rank fusion (RRF) combines the two rankings. The score is a retrieval signal, not a probability.

## Run the bundled shop demo

Use Python 3.11+, uv and Docker Compose in a fresh checkout on a trusted local machine. Reserve port 5432 for this disposable database. The demo applies migrations and loads sample rows. Never point it at an existing database.

```bash
docker compose up -d --wait
uv venv
uv pip install -e ".[dev]"
export MMRAG_DATABASE_URL=postgresql://mmrag:mmrag@localhost:5432/mmrag
export MMRAG_EMBEDDER=hashing
.venv/bin/mmrag demo
```

The CLI catalogs foreign keys, ingests text columns and processes the embedding queue. Look for a locator in the first result set. The second query restricts evidence to product 2 before ranking. Stop the containers with `docker compose down`. The named volume persists.

## Phase 0 limits

The deterministic hash embedder exercises the pipeline without a model service. It cannot demonstrate semantic retrieval quality. The [content-list importer](src/mmrag/ingest/content_list.py) accepts structured input. Automatic PDF parsing, image embeddings, LLM query planning and generated answers remain future work.

[MIT](LICENSE) · [Third-party notices](NOTICE)
