import math

from mmrag.embed import HashingEmbedder


def cos(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_deterministic_and_normalized():
    e = HashingEmbedder(dim=64)
    a1, a2 = e.embed(["外箱が破損していた", "外箱が破損していた"])
    assert a1 == a2
    assert math.isclose(math.sqrt(sum(v * v for v in a1)), 1.0, rel_tol=1e-9)


def test_similar_japanese_text_is_closer():
    e = HashingEmbedder()
    q, near, far = e.embed(["外箱の角がつぶれていた", "外箱の角もつぶれていた", "風量は十分です"])
    assert cos(q, near) > cos(q, far)


def test_empty_text_is_not_zero_vector():
    (v,) = HashingEmbedder(dim=8).embed([""])
    assert any(v)


def test_model_name_encodes_settings():
    assert HashingEmbedder(dim=128).model == "hashing-ngram-1-2-3-d128"
