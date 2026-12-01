"""rag.embedding_queue を処理して、テキスト表現から埋め込み表現を作る。

埋め込みは「DB から派生するビュー」なので、元の表現が変われば
トリガーがキューに積み直し、ここで作り直す。
"""

from __future__ import annotations

import psycopg

from .db import vector_literal
from .embed import Embedder


def process_embedding_queue(
    conn: psycopg.Connection, embedder: Embedder, *, batch_size: int = 64
) -> int:
    """キューが空になるまで処理し、作った埋め込みの数を返す。"""
    total = 0
    while True:
        with conn.transaction():
            rows = conn.execute(
                """
                SELECT q.representation_id, r.evidence_id, r.text
                  FROM rag.embedding_queue q
                  JOIN rag.representation r ON r.id = q.representation_id
                 ORDER BY q.enqueued_at, q.representation_id
                 LIMIT %s
                 FOR UPDATE OF q SKIP LOCKED
                """,
                (batch_size,),
            ).fetchall()
            if not rows:
                return total
            vectors = embedder.embed([text for _, _, text in rows])
            for (rep_id, evidence_id, _), vec in zip(rows, vectors, strict=True):
                conn.execute(
                    """
                    INSERT INTO rag.representation
                        (evidence_id, kind, model, vector, derived_from)
                    VALUES (%s, 'embedding', %s, %s::vector, %s)
                    ON CONFLICT (evidence_id, kind, model, coalesce(derived_from, 0))
                    DO UPDATE SET vector = EXCLUDED.vector, created_at = now()
                    """,
                    (evidence_id, embedder.model, vector_literal(vec), rep_id),
                )
            conn.execute(
                "DELETE FROM rag.embedding_queue WHERE representation_id = ANY (%s)",
                ([r[0] for r in rows],),
            )
            total += len(rows)
