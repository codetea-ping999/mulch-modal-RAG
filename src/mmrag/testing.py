"""統合テスト用の使い捨てDB。

統合テストはスキーマを作り直すので、利用者のDBに誤って接続するとデータが消える。
そこで次を守る。

* 通常の接続先 (MMRAG_DATABASE_URL) は一切使わない。専用の管理用DSN
  (MMRAG_TEST_ADMIN_URL) が無ければ、接続する前に止まる。
* 管理用DSNが通常の接続先と同じDBを指していれば、接続する前に止まる。
* 管理用DSNでは `mmrag_test_<ランダム>` という新しいDBを作るだけで、既存DBには
  DDL を流さない。テストはその新しいDBだけを使い、終わったらそのDBだけを消す。
* 新しいDBへの接続は、current_database() が作ったDB名と一致し、かつ管理用接続と
  同じクラスタ (pg_control_system().system_identifier が同じ) であることを確かめてから使う。
* CREATE DATABASE から DROP DATABASE まで、管理用接続は1本を保ち続ける。張り直すと
  別のホストに繋がって作ったDBを消し損ねるおそれがあるので、張り直しはしない。
* 複数ホストを並べた DSN は、どこに繋がるかが接続ごとに変わりうるので受け付けない。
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


class TestDatabaseCleanupError(RuntimeError):
    """使い捨てDBを削除できなかった。database に残っている可能性のあるDB名を持つ。

    メッセージには DB 名と失敗した例外の型名だけを入れ、DSN や元の例外の文言は含めない。
    """

    __test__ = False  # pytest に収集させない

    def __init__(self, message: str, database: str) -> None:
        super().__init__(message)
        self.database = database


def _cleanup_message(name: str, error: BaseException) -> str:
    return (
        f"使い捨てDB {name} を削除できませんでした ({type(error).__name__})。"
        f"残っている場合は手動で DROP DATABASE {name} を実行してください"
    )


def _target(conninfo: str) -> tuple[str, str, str]:
    d = conninfo_to_dict(conninfo)
    return (
        str(d.get("host") or "localhost"),
        str(d.get("port") or "5432"),
        str(d.get("dbname") or d.get("user") or ""),
    )


def _is_multi_host(conninfo: str) -> bool:
    d = conninfo_to_dict(conninfo)
    return any("," in str(d.get(key) or "") for key in ("host", "hostaddr", "port"))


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
    except psycopg.ProgrammingError:
        # DSN にはパスワードが含まれうるので、元の例外も DSN の中身も出さない
        raise UnsafeTestDatabase(f"{ADMIN_URL_ENV} を解釈できません") from None
    if _is_multi_host(admin):
        raise UnsafeTestDatabase(
            f"{ADMIN_URL_ENV} に複数のホストは指定できません。1台のサーバーを指してください"
        )
    if admin_target[2].startswith(TEST_DB_PREFIX):
        raise UnsafeTestDatabase(
            f"{ADMIN_URL_ENV} はテスト用DBではなく、"
            "それを作る管理用DB (例: postgres) を指してください"
        )
    app = env.get(APP_URL_ENV, "").strip()
    if app:
        try:
            app_target = _target(app)
        except psycopg.ProgrammingError:
            # 比べられないなら安全とは言えないので止める (DSN の中身は出さない)
            raise UnsafeTestDatabase(f"{APP_URL_ENV} を解釈できず、比較できません") from None
        if app_target == admin_target:
            raise UnsafeTestDatabase(
                f"{ADMIN_URL_ENV} が {APP_URL_ENV} と同じDBを指しています。"
                "専用の接続先を指定してください"
            )
    return admin


def new_test_db_name() -> str:
    return TEST_DB_PREFIX + secrets.token_hex(6)


_SYSTEM_ID_SQL = "SELECT system_identifier FROM pg_control_system()"


@contextmanager
def isolated_database(
    admin_url: str,
    *,
    connect: Callable[..., Any] = psycopg.connect,
) -> Iterator[Any]:
    """新しいDBを作り、そこへの「確認済みの接続」を渡す。抜けるときにそのDBだけを消す。

    * 管理用接続は1本だけ開き、CREATE から DROP まで同じ接続を使う (張り直さない)
    * 渡す接続は、current_database() が作ったDB名と一致し、管理用接続と同じクラスタで
      あることを確かめたもの。呼び出し側はこの接続だけを使い、別の接続を開かないこと
    """
    if _is_multi_host(admin_url):
        raise UnsafeTestDatabase("複数ホストを指す DSN には対応していません")
    name = new_test_db_name()
    assert name.startswith(TEST_DB_PREFIX)
    with connect(admin_url, autocommit=True) as admin:
        cluster = admin.execute(_SYSTEM_ID_SQL).fetchone()[0]
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        body_error: BaseException | None = None
        try:
            with connect(make_conninfo(admin_url, dbname=name), autocommit=True) as conn:
                current = conn.execute("SELECT current_database()").fetchone()[0]
                if current != name:
                    raise UnsafeTestDatabase(f"作ったDB {name} ではなく {current} に接続しました")
                if conn.execute(_SYSTEM_ID_SQL).fetchone()[0] != cluster:
                    raise UnsafeTestDatabase(
                        f"テスト用DB {name} への接続が、作成したのと別のサーバーに繋がりました"
                    )
                yield conn
        except BaseException as e:
            body_error = e
            raise
        finally:
            # 作成に使ったのと同じ管理用接続で消す。失敗しても張り直しや再試行はしない
            # (使い捨て環境の残余リスク。DB名を知らせて手動で消してもらう)
            try:
                admin.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
                )
            except Exception as drop_error:
                message = _cleanup_message(name, drop_error)
                if body_error is None:
                    # 削除だけ失敗: 元の例外は文言に秘密情報を含みうるので繋がない
                    raise TestDatabaseCleanupError(message, name) from None
                # 本体も失敗: 本体の例外を主にしたまま、削除の失敗と残りうるDB名を書き添える
                body_error.add_note(message)
