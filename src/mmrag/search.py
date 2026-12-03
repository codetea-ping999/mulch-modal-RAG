"""証拠の検索。結果は必ず座標 (locator) 付きで返す。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import psycopg

from .db import vector_literal
from .embed import Embedder
from .locator import Locator, parse


@dataclass(frozen=True)
class Hit:
    evidence_id: int
    score: float
    semantic_rank: int | None
    keyword_rank: int | None
    modality: str
    locator: Locator
    asset_uri: str | None
    snippet: str | None

    def cite(self) -> str:
        if self.asset_uri:
            return f"{self.asset_uri} {self.locator.cite()}"
        return self.locator.cite()


def search(
    conn: psycopg.Connection,
    query: str,
    embedder: Embedder | None = None,
    *,
    k: int = 10,
    entity_table: str | None = None,
    entity_pks: list[dict[str, Any]] | None = None,
) -> list[Hit]:
    """ハイブリッド検索。entity_table/entity_pks を渡すと、そのエンティティに
    紐づく証拠だけに先に絞ってから検索する。"""
    vec = model = None
    if embedder is not None:
        vec = vector_literal(embedder.embed([query])[0])
        model = embedder.model
    pks = [json.dumps(p, default=str) for p in entity_pks] if entity_pks is not None else None
    rows = conn.execute(
        """
        SELECT * FROM rag.hybrid_search(
            p_query        => %s,
            p_query_vec    => %s::vector,
            p_model        => %s,
            p_k            => %s,
            p_entity_table => %s,
            p_entity_pks   => %s::jsonb[]
        )
        """,
        (query, vec, model, k, entity_table, pks),
    ).fetchall()
    return [
        Hit(
            evidence_id=r[0],
            score=float(r[1]),
            semantic_rank=r[2],
            keyword_rank=r[3],
            modality=r[4],
            locator=parse(r[5]),
            asset_uri=r[6],
            snippet=r[7],
        )
        for r in rows
    ]
