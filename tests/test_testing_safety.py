"""統合テストの安全装置の回帰テスト。実DBには接続しない。"""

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


class FakeConn:
    """接続先と実行した SQL を記録するだけの偽接続。"""

    def __init__(self, log, url, current_db):
        self.log, self.url, self.current_db = log, url, current_db

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, query):
        text = query.as_string(None) if hasattr(query, "as_string") else query
        self.log.append((conninfo_to_dict(self.url).get("dbname"), text))
        return self

    def fetchone(self):
        return (self.current_db,)


def fake_connect(log, current_db=None):
    def connect(url, autocommit=False):
        db = conninfo_to_dict(url).get("dbname")
        return FakeConn(log, url, current_db or db)

    return connect


def test_isolated_database_only_touches_the_db_it_created():
    log = []
    with isolated_database(ADMIN, connect=fake_connect(log)) as url:
        name = conninfo_to_dict(url)["dbname"]
        assert name.startswith(TEST_DB_PREFIX)
    assert log[0] == ("postgres", f'CREATE DATABASE "{name}"')
    assert log[1] == (name, "SELECT current_database()")
    assert log[2] == ("postgres", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    assert len(log) == 3


def test_isolated_database_stops_if_connected_db_differs():
    log = []
    with pytest.raises(UnsafeTestDatabase):
        with isolated_database(ADMIN, connect=fake_connect(log, current_db="mmrag")):
            pytest.fail("別のDBに繋がったのにテスト本体が実行された")
    name = log[0][1].split('"')[1]
    # 作ったDBを消すだけで、繋がってしまった mmrag には何もしない
    assert [entry for entry in log if entry[1] != "SELECT current_database()"] == [
        ("postgres", f'CREATE DATABASE "{name}"'),
        ("postgres", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'),
    ]
