"""DB の行を証拠にする。

自由記述の列 (クレーム本文、レビューなど) を1行1証拠として取り込み、
その行自身 (role='self') と、外部キーで辿れる先 (role='fk:<列名>') に紐づける。
"""

from __future__ import annotations

import json

import psycopg
from psycopg import sql

from ..catalog import foreign_keys, primary_key
from ..locator import RowLocator


def _ident(table: str) -> sql.Composable:
    schema, name = table.split(".", 1)
    return sql.Identifier(schema, name)


def ingest_rows(conn: psycopg.Connection, table: str, text_column: str) -> int:
    """table の text_column を取り込み、取り込んだ行数を返す。再実行しても重複しない。

    rag.schema_catalog が先に作られている必要がある (主キーと外部キーを使うため)。
    """
    pk_cols = primary_key(conn, table)
    if not pk_cols:
        raise ValueError(f"{table} has no primary key in rag.schema_catalog; run catalog first")
    edges = foreign_keys(conn, table)
    fk_cols = [e.from_column for e in edges]

    select_cols = list(dict.fromkeys([*pk_cols, text_column, *fk_cols]))
    query = sql.SQL("SELECT {cols} FROM {table} WHERE {text} IS NOT NULL").format(
        cols=sql.SQL(", ").join(sql.Identifier(c) for c in select_cols),
        table=_ident(table),
        text=sql.Identifier(text_column),
    )
    rows = conn.execute(query).fetchall()

    count = 0
    with conn.transaction():
        for row in rows:
            rec = dict(zip(select_cols, row, strict=True))
            pk = {c: rec[c] for c in pk_cols}
            loc = RowLocator(table=table, pk=pk, column=text_column).to_json()
            evidence_id = conn.execute(
                """
                INSERT INTO rag.evidence (source_table, source_pk, modality, locator)
                VALUES (%s, %s, 'row', %s)
                ON CONFLICT (source_table, locator) WHERE source_table IS NOT NULL
                DO UPDATE SET source_pk = EXCLUDED.source_pk
                RETURNING id
                """,
                (table, json.dumps(pk, default=str), json.dumps(loc, default=str)),
            ).fetchone()[0]
            _upsert_text(conn, evidence_id, "raw", str(rec[text_column]))
            _link(conn, evidence_id, table, pk, "self")
            for e in edges:
                value = rec[e.from_column]
                if value is not None:
                    role = f"fk:{e.from_column}"
                    _link(conn, evidence_id, e.to_table, {e.to_column: value}, role)
            count += 1
    return count


def _upsert_text(conn: psycopg.Connection, evidence_id: int, kind: str, text: str) -> None:
    # 文字列が変わったときだけ UPDATE する (変わらなければ埋め込みを作り直さない)
    conn.execute(
        """
        INSERT INTO rag.representation (evidence_id, kind, model, text)
        VALUES (%s, %s, '', %s)
        ON CONFLICT (evidence_id, kind, model, coalesce(derived_from, 0))
        DO UPDATE SET text = EXCLUDED.text
        WHERE rag.representation.text IS DISTINCT FROM EXCLUDED.text
        """,
        (evidence_id, kind, text),
    )


def _link(conn: psycopg.Connection, evidence_id: int, table: str, pk: dict, role: str) -> None:
    conn.execute(
        """
        INSERT INTO rag.evidence_link (evidence_id, entity_table, entity_pk, role)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (evidence_id, table, json.dumps(pk, default=str), role),
    )
