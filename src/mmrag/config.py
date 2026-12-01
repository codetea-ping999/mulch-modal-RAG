from __future__ import annotations

import os

DEFAULT_DATABASE_URL = "postgresql://mmrag:mmrag@localhost:5432/mmrag"


def database_url() -> str:
    return os.environ.get("MMRAG_DATABASE_URL", DEFAULT_DATABASE_URL)
