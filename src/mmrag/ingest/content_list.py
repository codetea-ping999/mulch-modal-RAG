"""解析済み文書 (content list) の取り込み。

RAG-Anything / MinerU が出力する「content list」形式 (JSON の配列) を受け付ける。
文書解析そのものはそれらの実績あるパーサに任せ、こちらは結果を
証拠・表現・座標に変換することに集中する。

    [
      {"type": "text",     "text": "...", "page_idx": 0, "bbox": [x0, y0, x1, y1]},
      {"type": "image",    "img_path": "...", "image_caption": ["..."], "page_idx": 1},
      {"type": "table",    "table_body": "| a | b |...", "table_caption": ["..."], "page_idx": 2},
      {"type": "equation", "latex": "...", "text": "...", "page_idx": 3}
    ]

フィールド名は RAG-Anything の README (MIT License) の例に合わせている。コードは流用していない。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import psycopg

from ..locator import PageLocator


@dataclass
class NormalizedItem:
    modality: str
    locator: PageLocator
    texts: list[tuple[str, str]]  # (representation.kind, text)
    metadata: dict[str, Any] = field(default_factory=dict)


def _join(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "\n".join(str(v) for v in value if v)
    return str(value)


def normalize(items: list[dict[str, Any]]) -> list[NormalizedItem]:
    """content list を証拠の候補に変換する。空の要素と未知の type は飛ばす。"""
    out: list[NormalizedItem] = []
    for block, item in enumerate(items):
        kind = item.get("type")
        page = int(item.get("page_idx", 0))
        loc = PageLocator(
            page=page,
            bbox=tuple(float(v) for v in item["bbox"]) if item.get("bbox") else None,
            block=block,
        )
        texts: list[tuple[str, str]] = []
        metadata: dict[str, Any] = {}
        if kind == "text":
            modality = "text"
            texts.append(("raw", _join(item.get("text"))))
        elif kind == "image":
            modality = "image"
            caption = _join(item.get("image_caption") or item.get("img_caption"))
            footnote = _join(item.get("image_footnote") or item.get("img_footnote"))
            texts.append(("caption", "\n".join(t for t in (caption, footnote) if t)))
            if item.get("img_path"):
                metadata["img_path"] = item["img_path"]
        elif kind == "table":
            modality = "table"
            texts.append(("table_md", _join(item.get("table_body"))))
            caption = _join(item.get("table_caption"))
            footnote = _join(item.get("table_footnote"))
            texts.append(("caption", "\n".join(t for t in (caption, footnote) if t)))
            if item.get("img_path"):
                metadata["img_path"] = item["img_path"]
        elif kind == "equation":
            modality = "equation"
            texts.append(("raw", _join(item.get("latex"))))
            texts.append(("caption", _join(item.get("text"))))
        else:
            continue
        texts = [(k, t) for k, t in texts if t.strip()]
        if not texts and not metadata:
            continue
        out.append(NormalizedItem(modality, loc, texts, metadata))
    return out


def ingest_content_list(
    conn: psycopg.Connection,
    *,
    uri: str,
    mime: str,
    items: list[dict[str, Any]],
    links: list[tuple[str, dict[str, Any], str]] | None = None,
) -> int:
    """1つの文書 (asset) の content list を取り込み、証拠の数を返す。

    links は (entity_table, entity_pk, role) のリストで、全証拠をそのエンティティに紐づける
    (例: 取扱説明書 PDF を shop.product id=3 に紐づける)。
    """
    normalized = normalize(items)
    with conn.transaction():
        asset_id = conn.execute(
            """
            INSERT INTO rag.asset (uri, mime) VALUES (%s, %s)
            ON CONFLICT (uri) DO UPDATE SET mime = EXCLUDED.mime
            RETURNING id
            """,
            (uri, mime),
        ).fetchone()[0]
        for n in normalized:
            evidence_id = conn.execute(
                """
                INSERT INTO rag.evidence (asset_id, modality, locator, metadata)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (asset_id, locator) WHERE asset_id IS NOT NULL
                DO UPDATE SET modality = EXCLUDED.modality, metadata = EXCLUDED.metadata
                RETURNING id
                """,
                (asset_id, n.modality, json.dumps(n.locator.to_json()), json.dumps(n.metadata)),
            ).fetchone()[0]
            for kind, text in n.texts:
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
            for table, pk, role in links or []:
                conn.execute(
                    """
                    INSERT INTO rag.evidence_link (evidence_id, entity_table, entity_pk, role)
                    VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING
                    """,
                    (evidence_id, table, json.dumps(pk, default=str), role),
                )
    return len(normalized)
