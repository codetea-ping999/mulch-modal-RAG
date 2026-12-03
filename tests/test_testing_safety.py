"""統合テストの安全装置の回帰テスト。実DBには接続しない。"""

import traceback
from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict

from mmrag.testing import (
    TEST_DB_PREFIX,
    MissingTestDatabase,
    TestDatabaseCleanupError,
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


class FakeCluster:
    """接続ごとに繋がるサーバーを差し替えられる偽の Postgres 群。

    routes: n 回目の connect() が繋がるサーバー名。足りなければ最後のものを使い続ける。
    """

    def __init__(self, routes, servers=("A", "B"), drop_error=None):
        self.routes = list(routes)
        self.drop_error = drop_error  # DROP DATABASE で送出する例外 (管理用接続の切断を模す)
        self.dbs = {s: {"postgres"} for s in servers}
        self.sysid = {s: 1000 + i for i, s in enumerate(servers)}
        self.log = []  # (接続番号, サーバー, DB, SQL)
        self.connections = []

    def connect(self, url, autocommit=False):
        server = self.routes[min(len(self.connections), len(self.routes) - 1)]
        conn = FakeConn(self, len(self.connections), server, conninfo_to_dict(url)["dbname"])
        self.connections.append(conn)
        return conn


class FakeConn:
    def __init__(self, cluster, number, server, dbname):
        self.cluster, self.number, self.server, self.dbname = cluster, number, server, dbname
        self._result = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, query):
        text = query.as_string(None) if hasattr(query, "as_string") else query
        self.cluster.log.append((self.number, self.server, self.dbname, text))
        dbs = self.cluster.dbs[self.server]
        if text.startswith("CREATE DATABASE"):
            dbs.add(text.split('"')[1])
        elif text.startswith("DROP DATABASE"):
            if self.cluster.drop_error is not None:
                raise self.cluster.drop_error
            dbs.discard(text.split('"')[1])
        elif "current_database()" in text:
            self._result = self.dbname
        elif "system_identifier" in text:
            self._result = self.cluster.sysid[self.server]
        return self

    def fetchone(self):
        return (self._result,)


def _created_name(cluster):
    return next(t.split('"')[1] for *_, t in cluster.log if t.startswith("CREATE DATABASE"))


def _ddl(cluster):
    return [e for e in cluster.log if not e[3].startswith("SELECT")]


def test_isolated_database_only_touches_the_db_it_created():
    c = FakeCluster(["A"])
    with isolated_database(ADMIN, connect=c.connect) as conn:
        name = conn.dbname
        assert name.startswith(TEST_DB_PREFIX)
        conn.execute("CREATE TABLE t ()")
    assert _ddl(c) == [
        (0, "A", "postgres", f'CREATE DATABASE "{name}"'),
        (1, "A", name, "CREATE TABLE t ()"),
        (0, "A", "postgres", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'),
    ]
    assert c.dbs["A"] == {"postgres"}  # 作ったDBは残らない
    # テスト用DBへの接続は確認済みの1本だけで、DDL もそこに流れる (2本目は開かない)
    assert len(c.connections) == 2


def test_admin_connection_is_never_reestablished():
    """作成 (A) → テスト (A) → 削除の順で、削除用に管理用接続を張り直すと B に
    繋がってしまう環境。張り直さず作成と同じ接続で消すので、A に DB が残らない。"""
    c = FakeCluster(["A", "A", "B"])
    with isolated_database(ADMIN, connect=c.connect):
        pass
    assert len(c.connections) == 2  # 管理用1本 + テスト用1本だけ
    name = _created_name(c)
    create = next(e for e in c.log if e[3].startswith("CREATE DATABASE"))
    drop = next(e for e in c.log if e[3].startswith("DROP DATABASE"))
    assert create[:2] == drop[:2] == (0, "A")
    assert name not in c.dbs["A"] and c.dbs["B"] == {"postgres"}


def test_drops_with_the_same_admin_connection_when_the_test_fails():
    c = FakeCluster(["A"])
    with pytest.raises(RuntimeError, match="boom"):
        with isolated_database(ADMIN, connect=c.connect):
            raise RuntimeError("boom")
    assert len(c.connections) == 2
    drop = next(e for e in c.log if e[3].startswith("DROP DATABASE"))
    assert drop[:2] == (0, "A")
    assert c.dbs["A"] == {"postgres"}


def test_test_connection_on_another_server_is_refused():
    """テスト用の接続だけが別サーバー (B) に繋がった場合、DDL を流さず止まり、
    作成先 (A) で作ったDBだけを消す。"""
    c = FakeCluster(["A", "B"])
    with pytest.raises(UnsafeTestDatabase, match="別のサーバー"):
        with isolated_database(ADMIN, connect=c.connect):
            pytest.fail("別サーバーなのにテスト本体が実行された")
    name = _created_name(c)
    assert _ddl(c) == [
        (0, "A", "postgres", f'CREATE DATABASE "{name}"'),
        (0, "A", "postgres", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'),
    ]
    assert c.dbs["A"] == {"postgres"}


def test_isolated_database_stops_if_connected_db_differs():
    c = FakeCluster(["A"])
    original = c.connect

    def connect(url, autocommit=False):
        conn = original(url, autocommit)
        if conn.number == 1:
            conn.dbname = "mmrag"  # ルーティングで別DBに着いた
        return conn

    with pytest.raises(UnsafeTestDatabase):
        with isolated_database(ADMIN, connect=connect):
            pytest.fail("別のDBに繋がったのにテスト本体が実行された")
    name = _created_name(c)
    assert all(e[2] != "mmrag" or e[3].startswith("SELECT") for e in c.log)
    assert c.dbs["A"] == {"postgres"} and name


class AdminConnectionLost(Exception):
    """管理用接続の切断を模した例外。文言に秘密情報が入っている想定。"""


def _lost():
    return AdminConnectionLost(f"server closed the connection; dsn=password={SECRET}")


SECRET_ADMIN = f"postgresql://mmrag:{SECRET}@localhost:5432/postgres"


def test_drop_failure_alone_names_the_leftover_db_without_secrets():
    c = FakeCluster(["A"], drop_error=_lost())
    with pytest.raises(TestDatabaseCleanupError) as info:
        with isolated_database(SECRET_ADMIN, connect=c.connect):
            pass
    exc = info.value
    name = _created_name(c)
    assert exc.database == name
    assert name in str(exc) and "AdminConnectionLost" in str(exc)
    # 元の例外は繋がず、DSN も元の文言も出さない
    assert exc.__cause__ is None and exc.__suppress_context__
    assert SECRET not in _rendered(exc)
    assert name in c.dbs["A"]  # 実際に残っている (再接続・自動削除はしない)
    assert len(c.connections) == 2


def test_body_and_drop_failures_keep_the_body_error_primary():
    c = FakeCluster(["A"], drop_error=_lost())
    with pytest.raises(RuntimeError, match="boom") as info:
        with isolated_database(SECRET_ADMIN, connect=c.connect):
            raise RuntimeError("boom")
    exc = info.value
    name = _created_name(c)
    assert type(exc) is RuntimeError  # 主例外は本体の失敗のまま
    notes = "\n".join(getattr(exc, "__notes__", []))
    assert name in notes and "AdminConnectionLost" in notes  # 後処理の失敗と残りうるDB名
    assert SECRET not in _rendered(exc)
    assert len(c.connections) == 2


@pytest.mark.parametrize(
    "admin",
    [
        "postgresql://mmrag:mmrag@db1,db2:5432/postgres",
        "host=db1,db2 dbname=postgres user=mmrag",
        "hostaddr=10.0.0.1,10.0.0.2 dbname=postgres user=mmrag",
    ],
)
def test_multi_host_admin_dsn_is_refused(admin):
    with pytest.raises(UnsafeTestDatabase, match="複数"):
        admin_url_from_env({"MMRAG_TEST_ADMIN_URL": admin})
    c = FakeCluster(["A"])
    with pytest.raises(UnsafeTestDatabase):
        with isolated_database(admin, connect=c.connect):
            pass
    assert c.connections == []  # 接続もしない


def test_integration_fixture_uses_the_yielded_connection():
    """conftest が別の接続を開かず、isolated_database の接続に DDL を流していること。"""
    source = (Path(__file__).parent / "integration" / "conftest.py").read_text(encoding="utf-8")
    assert "with isolated_database(admin_url) as c:" in source
    assert "psycopg.connect(" not in source
