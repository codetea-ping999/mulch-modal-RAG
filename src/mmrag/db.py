from __future__ import annotations

import psycopg

from .config import database_url


def connect(url: str | None = None, *, autocommit: bool = False) -> psycopg.Connection:
    return psycopg.connect(url or database_url(), autocommit=autocommit)


def vector_literal(values: list[float]) -> str:
    """pgvector のテキスト表現。`%s::vector` と組み合わせて渡す。"""
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"
