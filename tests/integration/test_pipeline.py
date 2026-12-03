"""Postgres + pgvector を使った、取り込みから座標付き検索までの通しテスト。"""

import pytest

from mmrag import catalog, migrate
from mmrag.embed import HashingEmbedder
from mmrag.ingest.content_list import ingest_content_list
from mmrag.ingest.rows import ingest_rows
from mmrag.locator import PageLocator, RowLocator
from mmrag.search import search
from mmrag.worker import process_embedding_queue

pytestmark = pytest.mark.integration

EMBEDDER = HashingEmbedder()


def test_migrate_is_idempotent(conn):
    assert migrate.migrate(conn) == []
    versions = {r[0] for r in conn.execute("SELECT version FROM rag.schema_migrations")}
    assert {"0001_rag_schema", "0002_hybrid_search"} <= versions


def test_catalog_turns_foreign_keys_into_edges(conn):
    edges = {
        (e.from_table, e.from_column, e.to_table, e.to_column) for e in catalog.foreign_keys(conn)
    }
    assert ("shop.claim", "product_id", "shop.product", "id") in edges
    assert ("shop.claim", "purchase_id", "shop.purchase", "id") in edges
    assert catalog.primary_key(conn, "shop.claim") == ["id"]
    desc = conn.execute(
        "SELECT description FROM rag.schema_catalog"
        " WHERE table_name = 'product' AND column_name = 'price_jpy'"
    ).fetchone()[0]
    assert "税込価格" in desc


def test_ingest_rows_links_self_and_foreign_keys(conn):
    assert ingest_rows(conn, "shop.claim", "body") == 7
    assert ingest_rows(conn, "shop.claim", "body") == 7  # 再実行しても重複しない
    n = conn.execute(
        "SELECT count(*) FROM rag.evidence WHERE source_table = 'shop.claim'"
    ).fetchone()[0]
    assert n == 7
    roles = {
        r[0]
        for r in conn.execute(
            """
            SELECT l.role FROM rag.evidence_link l
              JOIN rag.evidence e ON e.id = l.evidence_id
             WHERE e.locator @> '{"pk": {"id": 1}}' AND e.source_table = 'shop.claim'
            """
        )
    }
    assert roles == {"self", "fk:product_id", "fk:purchase_id"}


def test_embedding_queue_and_resync_on_update(conn):
    ingest_rows(conn, "shop.review", "body")
    assert process_embedding_queue(conn, EMBEDDER) > 0
    assert conn.execute("SELECT count(*) FROM rag.embedding_queue").fetchone()[0] == 0

    # 元の表現が変わると、埋め込みが捨てられてキューに積み直される
    rep_id = conn.execute(
        "SELECT id FROM rag.representation WHERE kind = 'raw' ORDER BY id LIMIT 1"
    ).fetchone()[0]
    conn.execute("UPDATE rag.representation SET text = text || '!' WHERE id = %s", (rep_id,))
    assert (
        conn.execute(
            "SELECT count(*) FROM rag.representation WHERE derived_from = %s", (rep_id,)
        ).fetchone()[0]
        == 0
    )
    assert process_embedding_queue(conn, EMBEDDER) == 1
    assert (
        conn.execute(
            "SELECT count(*) FROM rag.representation WHERE derived_from = %s", (rep_id,)
        ).fetchone()[0]
        == 1
    )


def test_search_returns_row_coordinates(conn):
    ingest_rows(conn, "shop.claim", "body")
    process_embedding_queue(conn, EMBEDDER)
    hits = search(conn, "外箱の角がつぶれていた", EMBEDDER, k=3)
    assert hits
    top = hits[0]
    assert isinstance(top.locator, RowLocator)
    assert top.locator.table in {"shop.claim", "shop.review"}
    assert "外箱" in (top.snippet or "")
    assert top.keyword_rank is not None and top.semantic_rank is not None


def test_search_prefilter_by_entity(conn):
    ingest_rows(conn, "shop.claim", "body")
    ingest_rows(conn, "shop.review", "body")
    process_embedding_queue(conn, EMBEDDER)
    hits = search(
        conn, "欠けていた", EMBEDDER, k=20, entity_table="shop.product", entity_pks=[{"id": 1}]
    )
    assert hits
    linked = {
        r[0]
        for r in conn.execute(
            "SELECT evidence_id FROM rag.evidence_link"
            " WHERE entity_table = 'shop.product' AND entity_pk = '{\"id\": 1}'"
        )
    }
    assert {h.evidence_id for h in hits} <= linked


def test_content_list_ingest_and_search(conn):
    items = [
        {"type": "text", "text": "保証期間は購入日から1年です。", "page_idx": 0},
        {
            "type": "image",
            "img_path": "/x/fig.png",
            "image_caption": ["電源ボタンの位置"],
            "page_idx": 1,
            "bbox": [0, 0, 100, 80],
        },
    ]
    n = ingest_content_list(
        conn,
        uri="sample://manuals/kettle.pdf",
        mime="application/pdf",
        items=items,
        links=[("shop.product", {"id": 3}, "about")],
    )
    assert n == 2
    process_embedding_queue(conn, EMBEDDER)
    hits = search(
        conn, "保証期間", EMBEDDER, k=5, entity_table="shop.product", entity_pks=[{"id": 3}]
    )
    pages = [h for h in hits if isinstance(h.locator, PageLocator)]
    assert pages and pages[0].locator.page == 0


def test_track_source_changes_trigger(conn):
    conn.execute(
        "CREATE TRIGGER rag_track AFTER INSERT OR UPDATE OR DELETE ON shop.claim"
        " FOR EACH ROW EXECUTE FUNCTION rag.track_source_changes('id')"
    )
    try:
        conn.execute("UPDATE shop.claim SET body = body || '。' WHERE id = 5")
        row = conn.execute(
            "SELECT source_table, source_pk, op FROM rag.source_change_queue"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert row == ("shop.claim", {"id": 5}, "UPDATE")
    finally:
        conn.execute("DROP TRIGGER rag_track ON shop.claim")
