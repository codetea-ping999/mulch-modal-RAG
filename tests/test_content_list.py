from mmrag.ingest.content_list import normalize
from mmrag.locator import PageLocator

# RAG-Anything README の content list 例と同じ形
ITEMS = [
    {"type": "text", "text": "This is the introduction.", "page_idx": 0},
    {
        "type": "image",
        "img_path": "/abs/figure1.jpg",
        "image_caption": ["Figure 1: System Architecture"],
        "image_footnote": ["Source: Authors"],
        "page_idx": 1,
        "bbox": [10, 20, 110, 220],
    },
    {
        "type": "table",
        "table_body": "| Method | F1 |\n|---|---|\n| Ours | 0.94 |",
        "table_caption": ["Table 1"],
        "page_idx": 2,
    },
    {"type": "equation", "latex": "P(d|q)", "text": "relevance", "page_idx": 3},
    {"type": "text", "text": "   ", "page_idx": 4},
    {"type": "unknown", "page_idx": 5},
]


def test_normalize_maps_types_to_modalities():
    out = normalize(ITEMS)
    assert [n.modality for n in out] == ["text", "image", "table", "equation"]


def test_locator_keeps_page_bbox_and_block():
    out = normalize(ITEMS)
    assert out[0].locator == PageLocator(page=0, block=0)
    assert out[1].locator == PageLocator(page=1, bbox=(10.0, 20.0, 110.0, 220.0), block=1)


def test_representations_per_modality():
    out = normalize(ITEMS)
    assert out[1].texts == [("caption", "Figure 1: System Architecture\nSource: Authors")]
    assert out[1].metadata == {"img_path": "/abs/figure1.jpg"}
    assert [k for k, _ in out[2].texts] == ["table_md", "caption"]
    assert out[3].texts == [("raw", "P(d|q)"), ("caption", "relevance")]


def test_mineru_field_names_are_accepted():
    out = normalize([{"type": "image", "img_caption": ["図1"], "page_idx": 0}])
    assert out[0].texts == [("caption", "図1")]
