import os

import pytest

psycopg = pytest.importorskip("psycopg")

from mmrag.testing import (  # noqa: E402
    MissingTestDatabase,
    admin_url_from_env,
    isolated_database,
)


@pytest.fixture(scope="session")
def admin_url():
    # 通常の MMRAG_DATABASE_URL は使わない。専用の管理用DSNが無ければ接続前にスキップ、
    # 設定が危険なら接続前に失敗させる。
    try:
        return admin_url_from_env(os.environ)
    except MissingTestDatabase as e:
        pytest.skip(f"統合テストをスキップ: {e}")


@pytest.fixture
def conn(admin_url):
    """テストごとに新しく作った使い捨てDBに、rag とサンプルDBを入れて渡す。"""
    from mmrag import catalog, migrate

    # isolated_database が current_database() を確かめた接続そのものに DDL を流す
    with isolated_database(admin_url) as c:
        migrate.migrate(c)
        migrate.load_sample(c)
        catalog.refresh_catalog(c, ["shop"])
        yield c
