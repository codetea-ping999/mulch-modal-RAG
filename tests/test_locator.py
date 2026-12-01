import pytest

from mmrag.locator import (
    ImageLocator,
    LocatorError,
    PageLocator,
    RowLocator,
    TimeLocator,
    parse,
)


@pytest.mark.parametrize(
    "loc",
    [
        RowLocator("shop.claim", {"id": 3}, "body"),
        RowLocator("shop.claim", {"id": 3}),
        PageLocator(2, (0.0, 10.0, 100.0, 50.0), block=4),
        PageLocator(0),
        ImageLocator((1.0, 2.0, 3.0, 4.0)),
        ImageLocator(),
        TimeLocator(1000, 4200),
    ],
)
def test_roundtrip(loc):
    assert parse(loc.to_json()) == loc


def test_cite_is_human_readable():
    assert RowLocator("shop.claim", {"id": 3}, "body").cite() == "shop.claim[id=3].body"
    assert PageLocator(0, block=2).cite() == "p.1 #2"
    assert TimeLocator(1500, 3000).cite() == "1.5s-3.0s"


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"kind": "nope"},
        {"kind": "row", "table": "t", "pk": {}},
        {"kind": "page", "page": -1},
        {"kind": "page", "page": 0, "bbox": [0, 0, 1]},
        {"kind": "image", "bbox": [5, 0, 1, 1]},
        {"kind": "time", "start_ms": 10, "end_ms": 5},
    ],
)
def test_invalid(data):
    with pytest.raises(LocatorError):
        parse(data)
