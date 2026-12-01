"""統合テスト用の使い捨てDB。

統合テストはスキーマを作り直すので、利用者のDBに誤って接続するとデータが消える。
そこで次を守る。

* 通常の接続先 (MMRAG_DATABASE_URL) は一切使わない。専用の管理用DSN
  (MMRAG_TEST_ADMIN_URL) が無ければ、接続する前に止まる。
* 管理用DSNが通常の接続先と同じDBを指していれば、接続する前に止まる。
* 管理用DSNでは `mmrag_test_<ランダム>` という新しいDBを作るだけで、既存DBには
  DDL を流さない。テストはその新しいDBだけを使い、終わったらそのDBだけを消す。
* 新しいDBに接続したら、current_database() が作ったDB名と一致することを確かめてから使う。
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ADMIN_URL_ENV = "MMRAG_TEST_ADMIN_URL"
APP_URL_ENV = "MMRAG_DATABASE_URL"
TEST_DB_PREFIX = "mmrag_test_"


class UnsafeTestDatabase(RuntimeError):
    """統合テストを安全に実行できない設定。接続や DDL の前に送出する。"""


class MissingTestDatabase(UnsafeTestDatabase):
    """専用の管理用DSNが設定されていない。"""


def _target(conninfo: str) -> tuple[str, str, str]:
    d = conninfo_to_dict(conninfo)
    return (
        str(d.get("host") or "localhost"),
        str(d.get("port") or "5432"),
        str(d.get("dbname") or d.get("user") or ""),
    )


def admin_url_from_env(env: Mapping[str, str]) -> str:
    """環境変数から管理用DSNを取り出して検証する。接続はしない。"""
    admin = env.get(ADMIN_URL_ENV, "").strip()
    if not admin:
        hint = ""
        if env.get(APP_URL_ENV):
            hint = f" ({APP_URL_ENV} は通常の接続先なので統合テストには使いません)"
        raise MissingTestDatabase(f"{ADMIN_URL_ENV} が設定されていません{hint}")
    try:
        admin_target = _target(admin)
    except psycopg.ProgrammingError as e:
        raise UnsafeTestDatabase(f"{ADMIN_URL_ENV} を解釈できません: {e}") from e
    if admin_target[2].startswith(TEST_DB_PREFIX):
        raise UnsafeTestDatabase(
            f"{ADMIN_URL_ENV} はテスト用DBではなく、"
            "それを作る管理用DB (例: postgres) を指してください"
        )
    app = env.get(APP_URL_ENV, "").strip()
    if app:
        try:
            app_target = _target(app)
        except psycopg.ProgrammingError as e:
            # 比べられないなら安全とは言えないので止める
            raise UnsafeTestDatabase(f"{APP_URL_ENV} を解釈できず、比較できません: {e}") from e
        if app_target == admin_target:
            raise UnsafeTestDatabase(
                f"{ADMIN_URL_ENV} が {APP_URL_ENV} と同じDBを指しています。"
                "専用の接続先を指定してください"
            )
    return admin


def new_test_db_name() -> str:
    return TEST_DB_PREFIX + secrets.token_hex(6)


@contextmanager
def isolated_database(
    admin_url: str,
    *,
    connect: Callable[..., Any] = psycopg.connect,
) -> Iterator[str]:
    """新しいDBを作って、その接続先を返す。抜けるときにそのDBだけを消す。"""
    name = new_test_db_name()
    assert name.startswith(TEST_DB_PREFIX)
    with connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(admin_url, dbname=name)
    try:
        with connect(url, autocommit=True) as check:
            current = check.execute("SELECT current_database()").fetchone()[0]
        if current != name:
            raise UnsafeTestDatabase(f"作ったDB {name} ではなく {current} に接続しました")
        yield url
    finally:
        with connect(admin_url, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
