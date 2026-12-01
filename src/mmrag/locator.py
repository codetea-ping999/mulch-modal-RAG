"""証拠の座標 (locator)。

回答の引用はこの座標で返す。rag.evidence.locator (jsonb) と 1対1 に対応する。

    row   (DB の行とセル)
          {"kind": "row", "table": "shop.claim", "pk": {"id": 3}, "column": "body"}
    page  (文書のページと領域、block はページ内の要素番号)
          {"kind": "page", "page": 2, "bbox": [x0, y0, x1, y1], "block": 5}
    image (画像の領域)
          {"kind": "image", "bbox": [x0, y0, x1, y1]}
    time  (音声・動画の区間)
          {"kind": "time", "start_ms": 1000, "end_ms": 4200}
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

BBox = tuple[float, float, float, float]


class LocatorError(ValueError):
    pass


def _bbox(value: Any) -> BBox | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise LocatorError(f"bbox must be [x0, y0, x1, y1], got {value!r}")
    x0, y0, x1, y1 = (float(v) for v in value)
    if x1 < x0 or y1 < y0:
        raise LocatorError(f"bbox must satisfy x0<=x1 and y0<=y1, got {value!r}")
    return (x0, y0, x1, y1)


@dataclass(frozen=True)
class RowLocator:
    table: str
    pk: dict[str, Any]
    column: str | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": "row", "table": self.table, "pk": dict(self.pk)}
        if self.column is not None:
            out["column"] = self.column
        return out

    def cite(self) -> str:
        pk = ",".join(f"{k}={v}" for k, v in sorted(self.pk.items()))
        col = f".{self.column}" if self.column else ""
        return f"{self.table}[{pk}]{col}"


@dataclass(frozen=True)
class PageLocator:
    """page は 0 始まり。block はページ内の要素番号 (bbox が無い入力でも座標を一意にする)。"""

    page: int
    bbox: BBox | None = None
    block: int | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": "page", "page": self.page}
        if self.bbox is not None:
            out["bbox"] = list(self.bbox)
        if self.block is not None:
            out["block"] = self.block
        return out

    def cite(self) -> str:
        area = f" bbox={list(self.bbox)}" if self.bbox else ""
        block = f" #{self.block}" if self.block is not None else ""
        return f"p.{self.page + 1}{block}{area}"


@dataclass(frozen=True)
class ImageLocator:
    bbox: BBox | None = None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": "image"}
        if self.bbox is not None:
            out["bbox"] = list(self.bbox)
        return out

    def cite(self) -> str:
        return f"image bbox={list(self.bbox)}" if self.bbox else "image"


@dataclass(frozen=True)
class TimeLocator:
    start_ms: int
    end_ms: int

    def to_json(self) -> dict[str, Any]:
        return {"kind": "time", "start_ms": self.start_ms, "end_ms": self.end_ms}

    def cite(self) -> str:
        return f"{self.start_ms / 1000:.1f}s-{self.end_ms / 1000:.1f}s"


Locator = RowLocator | PageLocator | ImageLocator | TimeLocator


def parse(data: dict[str, Any]) -> Locator:
    """jsonb から Locator に戻す。形が不正なら LocatorError。"""
    if not isinstance(data, dict) or "kind" not in data:
        raise LocatorError(f"locator must be an object with 'kind', got {data!r}")
    kind = data["kind"]
    if kind == "row":
        if not data.get("table") or not isinstance(data.get("pk"), dict) or not data["pk"]:
            raise LocatorError("row locator needs 'table' and a non-empty 'pk' object")
        return RowLocator(table=data["table"], pk=dict(data["pk"]), column=data.get("column"))
    if kind == "page":
        page = data.get("page")
        if not isinstance(page, int) or page < 0:
            raise LocatorError("page locator needs a 0-based integer 'page'")
        block = data.get("block")
        if block is not None and (not isinstance(block, int) or block < 0):
            raise LocatorError("page locator 'block' must be a non-negative integer")
        return PageLocator(page=page, bbox=_bbox(data.get("bbox")), block=block)
    if kind == "image":
        return ImageLocator(bbox=_bbox(data.get("bbox")))
    if kind == "time":
        start, end = data.get("start_ms"), data.get("end_ms")
        if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start:
            raise LocatorError("time locator needs integers 0 <= start_ms <= end_ms")
        return TimeLocator(start_ms=start, end_ms=end)
    raise LocatorError(f"unknown locator kind {kind!r}")
