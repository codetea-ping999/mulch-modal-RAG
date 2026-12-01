"""SQL マイグレーションの適用。

db/migrations/*.sql をファイル名順に流し、rag.schema_migrations に記録する。
Docker の初期化スクリプトと同じファイルを使うので、どちらで流しても結果は同じ。
"""

from __future__ import annotations

from pathlib import Path

import psycopg

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"
SAMPLE_DIR = REPO_ROOT / "db" / "sample"


def applied_versions(conn: psycopg.Connection) -> set[str]:
    exists = conn.execute("SELECT to_regclass('rag.schema_migrations') IS NOT NULL").fetchone()
    if not exists or not exists[0]:
        return set()
    return {row[0] for row in conn.execute("SELECT version FROM rag.schema_migrations")}


def migrate(conn: psycopg.Connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """未適用のマイグレーションを流し、流したバージョン名を返す。"""
    done = applied_versions(conn)
    applied: list[str] = []
    for path in sorted(directory.glob("*.sql")):
        version = path.stem
        if version in done:
            continue
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO rag.schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING",
                (version,),
            )
        applied.append(version)
    return applied


def load_sample(conn: psycopg.Connection, directory: Path = SAMPLE_DIR) -> list[str]:
    """サンプルDB (shop スキーマ) を流す。何度流しても同じ状態になる。"""
    loaded: list[str] = []
    for path in sorted(directory.glob("*.sql")):
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
        loaded.append(path.stem)
    return loaded
