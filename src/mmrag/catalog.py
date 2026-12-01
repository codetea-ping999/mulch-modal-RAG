"""スキーマの自動収集。外部キーをそのまま知識グラフの辺として使う。

pg_catalog から列・主キー・外部キー・コメントを読み、rag.schema_catalog に入れる。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import psycopg

_COLUMNS_SQL = """
SELECT n.nspname                                   AS table_schema,
       c.relname                                   AS table_name,
       a.attname                                   AS column_name,
       format_type(a.atttypid, a.atttypmod)        AS data_type,
       EXISTS (
           SELECT 1 FROM pg_constraint pk
            WHERE pk.conrelid = c.oid AND pk.contype = 'p' AND a.attnum = ANY (pk.conkey)
       )                                           AS is_pk,
       (
           SELECT fn.nspname || '.' || fc.relname || '.' || fa.attname
             FROM pg_constraint fk
             JOIN pg_class fc      ON fc.oid = fk.confrelid
             JOIN pg_namespace fn  ON fn.oid = fc.relnamespace
             JOIN pg_attribute fa  ON fa.attrelid = fk.confrelid
                                  AND fa.attnum = fk.confkey[array_position(fk.conkey, a.attnum)]
            WHERE fk.conrelid = c.oid AND fk.contype = 'f' AND a.attnum = ANY (fk.conkey)
            ORDER BY fk.conname
            LIMIT 1
       )                                           AS fk_to,
       nullif(concat_ws(' / ', obj_description(c.oid, 'pg_class'),
                               col_description(c.oid, a.attnum)), '') AS description
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  JOIN pg_attribute a ON a.attrelid = c.oid
 WHERE c.relkind IN ('r', 'p', 'v', 'm')
   AND a.attnum > 0 AND NOT a.attisdropped
   AND n.nspname = ANY (%(schemas)s)
 ORDER BY n.nspname, c.relname, a.attnum
"""


@dataclass(frozen=True)
class ForeignKey:
    """from_table.from_column -> to_table.to_column (テーブル名は schema.table)。"""

    from_table: str
    from_column: str
    to_table: str
    to_column: str


def refresh_catalog(conn: psycopg.Connection, schemas: Iterable[str]) -> int:
    """指定スキーマの目録を作り直し、収集した列数を返す。"""
    schemas = list(schemas)
    rows = conn.execute(_COLUMNS_SQL, {"schemas": schemas}).fetchall()
    with conn.transaction():
        conn.execute("DELETE FROM rag.schema_catalog WHERE table_schema = ANY (%s)", (schemas,))
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO rag.schema_catalog
                    (table_schema, table_name, column_name, data_type, is_pk, fk_to, description)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                rows,
            )
    return len(rows)


def foreign_keys(conn: psycopg.Connection, table: str | None = None) -> list[ForeignKey]:
    """目録から外部キー (グラフの辺) を返す。table を指定するとそのテーブルから出る辺だけ。"""
    sql = """
        SELECT table_schema || '.' || table_name, column_name, fk_to
          FROM rag.schema_catalog
         WHERE fk_to IS NOT NULL
           AND (%(table)s::text IS NULL OR table_schema || '.' || table_name = %(table)s)
         ORDER BY 1, 2
    """
    edges = []
    for from_table, from_column, fk_to in conn.execute(sql, {"table": table}):
        to_schema, to_table, to_column = fk_to.split(".", 2)
        edges.append(ForeignKey(from_table, from_column, f"{to_schema}.{to_table}", to_column))
    return edges


def primary_key(conn: psycopg.Connection, table: str) -> list[str]:
    schema, name = table.split(".", 1)
    rows = conn.execute(
        """
        SELECT column_name FROM rag.schema_catalog
         WHERE table_schema = %s AND table_name = %s AND is_pk
         ORDER BY column_name
        """,
        (schema, name),
    ).fetchall()
    return [r[0] for r in rows]
