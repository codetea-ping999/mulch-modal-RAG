"""統合テストの安全装置の回帰テスト。実DBには接続しない。"""

import traceback
from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict

from mmrag.testing import (
    TEST_DB_PREFIX,
    MissingTestDatabase,
    UnsafeTestDatabase,
    admin_url_from_env,
    isolated_database,
)

APP = "postgresql://mmrag:mmrag@localhost:5432/mmrag"
ADMIN = "postgresql://mmrag:mmrag@localhost:5432/postgres"


def test_only_app_dsn_stops_before_connecting():
    with pytest.raises(MissingTestDatabase, match="MMRAG_DATABASE_URL"):
        admin_url_from_env({"MMRAG_DATABASE_URL": APP})


def test_nothing_set_stops():
    with pytest.raises(MissingTestDatabase):
        admin_url_from_env({})


@pytest.mark.parametrize(
    "admin",
    [
        APP,
        "postgresql://other:pw@localhost/mmrag",  # ユーザーが違っても同じDB
        "host=localhost port=5432 dbname=mmrag user=mmrag",
    ],
)
def test_admin_pointing_at_app_db_is_refused(admin):
    with pytest.raises(UnsafeTestDatabase, match="同じDB"):
        admin_url_from_env({"MMRAG_DATABASE_URL": APP, "MMRAG_TEST_ADMIN_URL": admin})


def test_admin_pointing_at_a_test_db_is_refused():
    with pytest.raises(UnsafeTestDatabase):
        admin_url_from_env(
            {"MMRAG_TEST_ADMIN_URL": f"postgresql://u@localhost/{TEST_DB_PREFIX}abc"}
        )


def test_malformed_admin_dsn_is_refused():
    with pytest.raises(UnsafeTestDatabase):
        admin_url_from_env({"MMRAG_TEST_ADMIN_URL": "not a = valid = dsn"})


def test_unparseable_app_dsn_is_refused():
    env = {"MMRAG_DATABASE_URL": "not a = valid = dsn", "MMRAG_TEST_ADMIN_URL": ADMIN}
    with pytest.raises(UnsafeTestDatabase):
        admin_url_from_env(env)


def test_dedicated_admin_dsn_is_accepted():
    env = {"MMRAG_DATABASE_URL": APP, "MMRAG_TEST_ADMIN_URL": ADMIN}
    assert admin_url_from_env(env) == ADMIN


SECRET = "s3cr3t-dummy-pw"
# libpq はこの形の誤りで「"s3cr3t-dummy-pw" の後に = が無い」と値をそのまま返すので、
# 元の例外を出すとパスワードが漏れる
LEAKY_DSN = f"host=localhost user=mmrag {SECRET}"


def _rendered(exc):
    return "".join(traceback.format_exception(exc))


@pytest.mark.parametrize(
    "env",
    [
        {"MMRAG_TEST_ADMIN_URL": LEAKY_DSN},
        {"MMRAG_TEST_ADMIN_URL": ADMIN, "MMRAG_DATABASE_URL": LEAKY_DSN},
    ],
)
def test_bad_dsn_error_does_not_leak_secrets(env):
    with pytest.raises(UnsafeTestDatabase) as info:
        admin_url_from_env(env)
    exc = info.value
    assert exc.__cause__ is None and exc.__suppress_context__
    assert SECRET not in str(exc)
    assert SECRET not in _rendered(exc)


class FakeConn:
    """接続先と実行した SQL を記録するだけの偽接続。"""

    def __init__(self, log, url, current_db):
        self.log, self.url, self.current_db = log, url, current_db
        self.dbname = conninfo_to_dict(url).get("dbname")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, query):
        text = query.as_string(None) if hasattr(query, "as_string") else query
        self.log.append((self.dbname, text))
        return self

    def fetchone(self):
        return (self.current_db,)


def fake_connect(log, test_db_answers=None):
    """test_db_answers: テスト用DBへの n 回目の接続で current_database() が返す値。
    None なら本当に繋いだ先の名前を返す。"""
    answers = list(test_db_answers or [])
    opened = []

    def connect(url, autocommit=False):
        db = conninfo_to_dict(url).get("dbname")
        current = db
        if db.startswith(TEST_DB_PREFIX):
            opened.append(db)
            if answers:
                current = answers.pop(0) or db
        return FakeConn(log, url, current)

    connect.opened = opened
    return connect


def test_isolated_database_only_touches_the_db_it_created():
    log = []
    with isolated_database(ADMIN, connect=fake_connect(log)) as conn:
        name = conn.dbname
        assert name.startswith(TEST_DB_PREFIX)
        conn.execute("CREATE TABLE t ()")
    assert log == [
        ("postgres", f'CREATE DATABASE "{name}"'),
        (name, "SELECT current_database()"),
        (name, "CREATE TABLE t ()"),
        ("postgres", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'),
    ]


def test_isolated_database_stops_if_connected_db_differs():
    log = []
    with pytest.raises(UnsafeTestDatabase):
        with isolated_database(ADMIN, connect=fake_connect(log, ["mmrag"])):
            pytest.fail("別のDBに繋がったのにテスト本体が実行された")
    name = log[0][1].split('"')[1]
    # 作ったDBを消すだけで、確認以外の SQL は流さない
    assert [entry for entry in log if entry[1] != "SELECT current_database()"] == [
        ("postgres", f'CREATE DATABASE "{name}"'),
        ("postgres", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'),
    ]


def test_ddl_runs_on_the_verified_connection_not_a_second_one():
    """確認用の接続は正しいDBに、2本目の接続だけが別DBに繋がる環境 (複数ホストや
    接続ルーティング) を想定。確認した接続そのものを渡すので、2本目は開かれない。"""
    log = []
    connect = fake_connect(log, [None, "mmrag"])
    with isolated_database(ADMIN, connect=connect) as conn:
        name = conn.dbname
        assert conn.execute("SELECT current_database()").fetchone()[0] == name
        conn.execute("CREATE SCHEMA rag")
    assert connect.opened == [name]  # テスト用DBへの接続は確認済みの1本だけ
    assert (name, "CREATE SCHEMA rag") in log
    assert all(db != "mmrag" for db, _ in log)


def test_integration_fixture_uses_the_yielded_connection():
    """conftest が別の接続を開かず、isolated_database の接続に DDL を流していること。"""
    source = (Path(__file__).parent / "integration" / "conftest.py").read_text(encoding="utf-8")
    assert "with isolated_database(admin_url) as c:" in source
    assert "psycopg.connect(" not in source
