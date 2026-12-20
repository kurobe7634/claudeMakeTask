import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

import pytest

from tasklist import store
from tasklist.store import StorageError, Store, TaskNotFound

PROJECT = Path(__file__).resolve().parents[1]


class TestDataFile:
    def test_何も指定しないテストでは一時フォルダの中になる(self, tmp_path):
        assert store.data_file() == tmp_path / "data" / "tasks.db"
        assert PROJECT not in store.data_file().parents

    def test_環境変数がなければプロジェクトのdataになる(self, tmp_path, monkeypatch):
        monkeypatch.delenv("TASKLIST_DATA_DIR")
        monkeypatch.chdir(tmp_path)
        assert store.data_file() == PROJECT / "data" / "tasks.db"

    def test_環境変数が空ならプロジェクトのdataになる(self, tmp_path, monkeypatch):
        monkeypatch.setenv("TASKLIST_DATA_DIR", "")
        monkeypatch.chdir(tmp_path)
        assert store.data_file() == PROJECT / "data" / "tasks.db"

    def test_相対パスなら起動したフォルダを基準に絶対パスになる(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("TASKLIST_DATA_DIR", "some/dir")
        monkeypatch.chdir(tmp_path)
        assert store.data_file() == tmp_path / "some" / "dir" / "tasks.db"


INSERT = "INSERT INTO tasks (title, due, memo, completed_seq) VALUES (?, ?, ?, ?)"


@pytest.fixture
def db(data_dir):
    """まだ準備していない Store。"""
    return Store(store.data_file())


def make_file(path, *statements):
    """Store を通さずに、SQLite のファイルを直接作る。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        for statement in statements:
            conn.execute(statement)
        conn.commit()


def user_version(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def assert_refused_without_change(db):
    before = db.path.read_bytes()
    with pytest.raises(StorageError):
        db.prepare()
    assert db.path.read_bytes() == before
    assert os.listdir(db.path.parent) == [db.path.name]


class TestPrepare:
    def test_フォルダとファイルがなければ作る(self, db):
        db.prepare()
        assert stat.S_IMODE(db.path.parent.stat().st_mode) == 0o700
        assert user_version(db.path) == 1
        with db.connect() as conn:
            assert conn.execute("SELECT * FROM tasks").fetchall() == []

    def test_0バイトのファイルも同じ形になる(self, db):
        db.path.parent.mkdir()
        db.path.touch()
        db.prepare()
        assert user_version(db.path) == 1
        with db.connect() as conn:
            columns = [row[1] for row in conn.execute("PRAGMA table_info(tasks)")]
        assert columns == ["id", "title", "due", "memo", "completed_seq"]

    def test_正しいファイルなら中のタスクは変わらない(self, db):
        db.prepare()
        with db.connect(write=True) as conn:
            conn.execute(INSERT, ("牛乳を買う", "2026-12-25", "低脂肪", None))
            conn.execute(INSERT, ("本を返す", None, "", 1))
        before = db.path.read_bytes()

        Store(db.path).prepare()

        assert db.path.read_bytes() == before
        with db.connect() as conn:
            rows = [tuple(r) for r in conn.execute("SELECT * FROM tasks ORDER BY id")]
        assert rows == [
            (1, "牛乳を買う", "2026-12-25", "低脂肪", None),
            (2, "本を返す", None, "", 1),
        ]

    def test_SQLiteでないファイルはエラーで中身は変わらない(self, db):
        db.path.parent.mkdir()
        db.path.write_bytes("これはデータベースではありません".encode() * 100)
        assert_refused_without_change(db)

    @pytest.mark.parametrize("version", [0, 2])
    def test_版が1でないファイルはエラーで中身は変わらない(self, db, version):
        make_file(db.path, store.SCHEMA, f"PRAGMA user_version = {version}")
        assert_refused_without_change(db)

    def test_tasksの表がないファイルはエラーで中身は変わらない(self, db):
        make_file(db.path, "CREATE TABLE other (x)", "PRAGMA user_version = 1")
        assert_refused_without_change(db)

    def test_途中が壊れたファイルはエラーで中身は変わらない(self, db):
        db.prepare()
        with db.connect(write=True) as conn:
            conn.executemany(INSERT, [("あ" * 100, None, "い" * 1000, None)] * 50)
        data = bytearray(db.path.read_bytes())
        middle = len(data) // 2 // 4096 * 4096
        data[middle : middle + 4096] = b"\xff" * 4096
        db.path.write_bytes(data)
        assert_refused_without_change(db)

    def test_フォルダを作れなければエラーで絶対パスを持つ(self, tmp_path):
        (tmp_path / "file").write_text("フォルダではない")
        path = tmp_path / "file" / "data" / "tasks.db"
        with pytest.raises(StorageError) as e:
            Store(path).prepare()
        assert e.value.path == path
        assert e.value.path.is_absolute()


class TestConnect:
    @pytest.mark.parametrize("write", [False, True])
    def test_起動後にファイルがなくなるとエラーで新しく作らない(self, db, write):
        db.prepare()
        db.path.unlink()
        with pytest.raises(StorageError) as e:
            with db.connect(write=write):
                pass
        assert e.value.path == db.path
        assert not db.path.exists()

    def test_途中で失敗すると操作の前に戻る(self, db):
        db.prepare()
        with pytest.raises(ZeroDivisionError):
            with db.connect(write=True) as conn:
                conn.execute(INSERT, ("牛乳を買う", None, "", None))
                1 / 0
        with db.connect() as conn:
            assert conn.execute("SELECT * FROM tasks").fetchall() == []

    def test_ほかの処理が使用中なら5秒まで待ってエラー(self, db, monkeypatch):
        assert store.BUSY_TIMEOUT_SECONDS == 5
        monkeypatch.setattr(store, "BUSY_TIMEOUT_SECONDS", 0.1)
        db.prepare()
        with db.connect(write=True):
            with pytest.raises(StorageError):
                with db.connect(write=True):
                    pass


@pytest.fixture
def tasks(db):
    """準備が済んだ Store。"""
    db.prepare()
    return db


def titles(tasks):
    return [t.title for t in tasks.list_all()]


class TestAdd:
    def test_開き直しても同じ内容で一覧にある(self, tasks):
        first = tasks.add("牛乳を買う", "2026-12-25", "低脂肪\nのもの")
        second = tasks.add("本を返す", None, "")

        one, two = Store(tasks.path).list_all()
        assert (one.id, one.title, one.due, one.memo, one.completed) == (
            first, "牛乳を買う", "2026-12-25", "低脂肪\nのもの", False,
        )
        assert (two.id, two.title, two.due, two.memo, two.completed) == (
            second, "本を返す", None, "", False,
        )

    def test_同じタイトルでも別のIDになる(self, tasks):
        assert tasks.add("牛乳", None, "") != tasks.add("牛乳", None, "")
        assert titles(tasks) == ["牛乳", "牛乳"]


class TestOrder:
    def test_0件なら空(self, tasks):
        assert tasks.list_all() == []

    def test_未完了は期限の早い順で期限なしは後ろ_同じなら追加した順(self, tasks):
        for title, due in [
            ("なし1", None),
            ("遅い", "2027-01-10"),
            ("同じ1", "2026-12-25"),
            ("なし2", None),
            ("同じ2", "2026-12-25"),
            ("早い", "2025-01-01"),
        ]:
            tasks.add(title, due, "")
        assert titles(tasks) == ["早い", "同じ1", "同じ2", "遅い", "なし1", "なし2"]

    def test_完了は未完了の後ろで最後に完了にしたものから並ぶ(self, tasks):
        a = tasks.add("A", "2025-01-01", "")
        b = tasks.add("B", "2025-01-02", "")
        c = tasks.add("C", None, "")
        tasks.add("未完了", None, "")
        for task_id in (b, c, a):
            tasks.complete(task_id)
        assert titles(tasks) == ["未完了", "A", "C", "B"]

        # 未完了に戻してからもう一度完了にすると、一番新しい完了になる
        tasks.reopen(b)
        assert titles(tasks) == ["B", "未完了", "A", "C"]
        tasks.complete(b)
        assert titles(tasks) == ["未完了", "B", "A", "C"]


class TestComplete:
    def test_完了にしても未完了に戻しても内容は変わらない(self, tasks):
        task_id = tasks.add("牛乳を買う", "2026-12-25", "低脂肪")
        before = tasks.get(task_id)

        tasks.complete(task_id)
        done = tasks.get(task_id)
        assert done.completed is True
        assert (done.title, done.due, done.memo) == ("牛乳を買う", "2026-12-25", "低脂肪")

        tasks.reopen(task_id)
        assert tasks.get(task_id) == before

    def test_もう一度完了にしても完了の順番は変わらない(self, tasks):
        a = tasks.add("A", None, "")
        b = tasks.add("B", None, "")
        tasks.complete(a)
        tasks.complete(b)
        tasks.complete(a)
        assert titles(tasks) == ["B", "A"]

    def test_未完了のものを未完了に戻しても何も変わらない(self, tasks):
        task_id = tasks.add("A", None, "")
        before = tasks.list_all()
        assert [(t.id, t.completed) for t in before] == [(task_id, False)]
        tasks.reopen(task_id)
        assert tasks.list_all() == before


class TestUpdate:
    def test_3項目が置き換わりほかのタスクは変わらない(self, tasks):
        task_id = tasks.add("牛乳", "2026-12-25", "低脂肪")
        other = tasks.add("本", "2026-12-26", "図書館")
        before = tasks.get(other)

        tasks.update(task_id, "卵", None, "")

        after = tasks.get(task_id)
        assert (after.id, after.title, after.due, after.memo) == (task_id, "卵", None, "")
        assert after.completed is False
        assert tasks.get(other) == before

    def test_完了の状態と順番は変わらない(self, tasks):
        a = tasks.add("A", None, "")
        b = tasks.add("B", None, "")
        tasks.complete(a)
        tasks.complete(b)
        tasks.update(a, "A2", "2020-01-01", "メモ")
        assert tasks.get(a).completed is True
        assert titles(tasks) == ["B", "A2"]


class TestDelete:
    def test_そのタスクだけがなくなる(self, tasks):
        a = tasks.add("A", None, "")
        tasks.add("B", None, "")
        c = tasks.add("C", None, "")
        tasks.complete(c)
        tasks.delete(a)
        assert titles(tasks) == ["B", "C"]
        tasks.delete(c)
        assert titles(tasks) == ["B"]

    def test_一番大きいIDを削除しても使い回さない(self, tasks):
        tasks.add("A", None, "")
        last = tasks.add("B", None, "")
        tasks.delete(last)
        assert tasks.add("C", None, "") > last


@pytest.mark.parametrize("missing", [999, 0, -1, 2**63, 10**30])
@pytest.mark.parametrize(
    "operate",
    [
        lambda s, i: s.get(i),
        lambda s, i: s.update(i, "X", None, ""),
        lambda s, i: s.complete(i),
        lambda s, i: s.reopen(i),
        lambda s, i: s.delete(i),
    ],
    ids=["取得", "編集", "完了", "未完了に戻す", "削除"],
)
def test_ないIDへの操作はTaskNotFoundでほかは変わらない(tasks, operate, missing):
    tasks.add("A", "2026-12-25", "メモ")
    tasks.complete(tasks.add("B", None, ""))
    before = tasks.list_all()
    with pytest.raises(TaskNotFound):
        operate(tasks, missing)
    assert tasks.list_all() == before
