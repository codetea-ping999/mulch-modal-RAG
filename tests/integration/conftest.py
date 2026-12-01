import os

import pytest

psycopg = pytest.importorskip("psycopg")


@pytest.fixture(scope="session")
def conn():
    url = os.environ.get("MMRAG_DATABASE_URL")
    if not url:
        pytest.skip("MMRAG_DATABASE_URL が無いので統合テストをスキップ")
    from mmrag import catalog, migrate

    with psycopg.connect(url, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS rag CASCADE")
        c.execute("DROP SCHEMA IF EXISTS shop CASCADE")
        migrate.migrate(c)
        migrate.load_sample(c)
        catalog.refresh_catalog(c, ["shop"])
        yield c
