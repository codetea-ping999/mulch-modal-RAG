"""埋め込みの差し替え口。

rag.representation.model に名前を残すので、複数モデルを併存できる。
既定の HashingEmbedder は外部モデルなしで動く決定的な埋め込みで、
CI と動作確認のためのもの (品質は期待しない)。実モデルはフェーズ1で追加する。
"""

from __future__ import annotations

import hashlib
import math
import os
from typing import Protocol


class Embedder(Protocol):
    @property
    def model(self) -> str: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """文字 1〜3-gram を符号付きハッシュで固定次元に落とし、L2 正規化する。

    日本語のように空白で区切らない言語でも、部分文字列の重なりで似たものが近くなる。
    """

    def __init__(self, dim: int = 256, ngrams: tuple[int, ...] = (1, 2, 3)) -> None:
        if dim <= 0:
            raise ValueError("dim must be positive")
        self.dim = dim
        self.ngrams = ngrams

    @property
    def model(self) -> str:
        return f"hashing-ngram-{'-'.join(map(str, self.ngrams))}-d{self.dim}"

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        normalized = "".join(text.lower().split())
        for n in self.ngrams:
            for i in range(len(normalized) - n + 1):
                digest = hashlib.blake2b(normalized[i : i + n].encode(), digest_size=8).digest()
                h = int.from_bytes(digest, "little")
                sign = 1.0 if (h >> 63) & 1 else -1.0
                vec[h % self.dim] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0:
            # 空文字列でもゼロベクトルにしない (cosine 距離が NaN になるため)
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]


def get_embedder(name: str | None = None) -> Embedder:
    name = name or os.environ.get("MMRAG_EMBEDDER", "hashing")
    if name == "hashing":
        return HashingEmbedder()
    raise ValueError(f"unknown embedder {name!r} (available: hashing)")
