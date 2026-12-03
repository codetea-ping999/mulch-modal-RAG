"""mmrag コマンド。

mmrag migrate                         rag スキーマを作る/更新する
mmrag load-sample                     サンプルDB (shop スキーマ) を入れる
mmrag catalog shop                    スキーマ目録を作る (外部キー = グラフの辺)
mmrag ingest-rows shop.claim body     DB の自由記述列を証拠にする
mmrag ingest-content-list doc.json --uri file://manual.pdf --link shop.product '{"id":3}'
mmrag embed                           埋め込みキューを処理する
mmrag search "破損 外箱"              座標付きで検索する
mmrag demo                            サンプルDBで上の流れを一通り実行する
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import catalog, migrate
from .db import connect
from .embed import get_embedder
from .ingest.content_list import ingest_content_list
from .ingest.rows import ingest_rows
from .search import Hit, search
from .worker import process_embedding_queue

SAMPLE_TEXT_COLUMNS = [
    ("shop.product", "description"),
    ("shop.review", "body"),
    ("shop.claim", "body"),
    ("shop.product_image", "alt_text"),
]


def _print_hits(hits: list[Hit]) -> None:
    if not hits:
        print("(no hits)")
    for i, h in enumerate(hits, 1):
        snippet = (h.snippet or "").replace("\n", " ")
        print(f"{i:2d}. score={h.score:.4f} [{h.modality}] {h.cite()}")
        print(f"    {snippet}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mmrag", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--database-url", help="既定は MMRAG_DATABASE_URL")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate")
    sub.add_parser("load-sample")

    p = sub.add_parser("catalog")
    p.add_argument("schemas", nargs="+")

    p = sub.add_parser("ingest-rows")
    p.add_argument("table", help="schema.table")
    p.add_argument("text_column")

    p = sub.add_parser("ingest-content-list")
    p.add_argument("path", type=Path)
    p.add_argument("--uri", required=True)
    p.add_argument("--mime", default="application/pdf")
    p.add_argument(
        "--link",
        nargs=2,
        action="append",
        metavar=("TABLE", "PK_JSON"),
        default=[],
        help="全証拠をこのエンティティに紐づける",
    )

    p = sub.add_parser("embed")
    p.add_argument("--embedder")

    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("-k", type=int, default=10)
    p.add_argument("--embedder")
    p.add_argument("--entity-table")
    p.add_argument("--entity-pk", action="append", help="JSON。複数指定可")

    sub.add_parser("demo")

    args = parser.parse_args(argv)

    with connect(args.database_url, autocommit=True) as conn:
        if args.command == "migrate":
            applied = migrate.migrate(conn)
            print("applied: " + (", ".join(applied) if applied else "(up to date)"))
        elif args.command == "load-sample":
            print("loaded: " + ", ".join(migrate.load_sample(conn)))
        elif args.command == "catalog":
            n = catalog.refresh_catalog(conn, args.schemas)
            print(f"cataloged {n} columns")
            for e in catalog.foreign_keys(conn):
                print(f"  {e.from_table}.{e.from_column} -> {e.to_table}.{e.to_column}")
        elif args.command == "ingest-rows":
            n = ingest_rows(conn, args.table, args.text_column)
            print(f"ingested {n} rows from {args.table}.{args.text_column}")
        elif args.command == "ingest-content-list":
            items = json.loads(args.path.read_text(encoding="utf-8"))
            links = [(t, json.loads(pk), "about") for t, pk in args.link]
            n = ingest_content_list(conn, uri=args.uri, mime=args.mime, items=items, links=links)
            print(f"ingested {n} evidence from {args.path}")
        elif args.command == "embed":
            n = process_embedding_queue(conn, get_embedder(args.embedder))
            print(f"embedded {n} representations")
        elif args.command == "search":
            pks = [json.loads(p) for p in args.entity_pk] if args.entity_pk else None
            hits = search(
                conn,
                args.query,
                get_embedder(args.embedder),
                k=args.k,
                entity_table=args.entity_table,
                entity_pks=pks,
            )
            _print_hits(hits)
        elif args.command == "demo":
            migrate.migrate(conn)
            migrate.load_sample(conn)
            catalog.refresh_catalog(conn, ["shop"])
            for table, column in SAMPLE_TEXT_COLUMNS:
                ingest_rows(conn, table, column)
            embedder = get_embedder()
            print(f"embedded {process_embedding_queue(conn, embedder)} representations")
            for q, kwargs in [
                ("外箱の角がつぶれていた", {}),
                ("ヒビ 割れ", {"entity_table": "shop.product", "entity_pks": [{"id": 2}]}),
            ]:
                scope = ""
                if kwargs:
                    scope = f" (先絞り: {kwargs['entity_table']} {kwargs['entity_pks']})"
                print(f"\n> {q}{scope}")
                _print_hits(search(conn, q, embedder, k=5, **kwargs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
