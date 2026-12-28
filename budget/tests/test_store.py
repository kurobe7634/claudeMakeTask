import os
import sqlite3
import stat
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from budget import store
from budget.store import RecordNotFound, StorageError, Store

PROJECT = Path(__file__).resolve().parents[1]


class TestDataFile:
    def test_何も指定しないテストでは一時フォルダの中になる(self, tmp_path):
        assert store.data_file() == tmp_path / "data" / "budget.db"
        assert PROJECT not in store.data_file().parents

    def test_環境変数がなければプロジェクトのdataになる(self, tmp_path, monkeypatch):
        monkeypatch.delenv("BUDGET_DATA_DIR")
        monkeypatch.chdir(tmp_path)
        assert store.data_file() == PROJECT / "data" / "budget.db"

    def test_環境変数が空ならプロジェクトのdataになる(self, tmp_path, monkeypatch):
        monkeypatch.setenv("BUDGET_DATA_DIR", "")
        monkeypatch.chdir(tmp_path)
        assert store.data_file() == PROJECT / "data" / "budget.db"

    def test_相対パスなら起動したフォルダを基準に絶対パスになる(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("BUDGET_DATA_DIR", "some/dir")
        monkeypatch.chdir(tmp_path)
        assert store.data_file() == tmp_path / "some" / "dir" / "budget.db"


def test_データと仮想環境はgitに入らない():
    result = subprocess.run(
        ["git", "check-ignore", "data/budget.db", ".venv/x"],
        cwd=PROJECT, capture_output=True, text=True,
    )
    assert result.returncode == 0
    assert result.stdout.splitlines() == ["data/budget.db", ".venv/x"]


INSERT = "INSERT INTO records (kind, date, amount, category, memo) VALUES (?, ?, ?, ?, ?)"
SALARY = ("income", "2026-12-25", 250000, "給与", "")
FOOD = ("expense", "2026-12-26", 1980, "食費", "スーパー")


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


def rows(db):
    with db.connect() as conn:
        return [tuple(r) for r in conn.execute("SELECT * FROM records ORDER BY id")]


def assert_new_file(path):
    """design 3.2 の形の、空のファイルであることを確かめる。"""
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        # name, type, notnull, pk
        columns = [
            (r[1], r[2], r[3], r[5])
            for r in conn.execute("PRAGMA table_info(records)")
        ]
        indexed = [r[2] for r in conn.execute("PRAGMA index_info(idx_records_date)")]
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'records'"
        ).fetchone()[0]
        assert conn.execute("SELECT * FROM records").fetchall() == []
    assert columns == [
        ("id", "INTEGER", 0, 1),
        ("kind", "TEXT", 1, 0),
        ("date", "TEXT", 1, 0),
        ("amount", "INTEGER", 1, 0),
        ("category", "TEXT", 1, 0),
        ("memo", "TEXT", 1, 0),
    ]
    assert indexed == ["date"]
    assert "AUTOINCREMENT" in sql


def assert_refused_without_change(db):
    before = db.path.read_bytes()
    with pytest.raises(StorageError) as e:
        db.prepare()
    assert e.value.path == db.path
    assert db.path.read_bytes() == before
    assert os.listdir(db.path.parent) == [db.path.name]


class TestPrepare:
    def test_フォルダとファイルがなければ作る(self, db):
        db.prepare()
        assert stat.S_IMODE(db.path.parent.stat().st_mode) == 0o700
        assert_new_file(db.path)

    def test_0バイトのファイルも同じ形になる(self, db):
        db.path.parent.mkdir()
        db.path.touch()
        db.prepare()
        assert_new_file(db.path)

    def test_途中の親フォルダがなくても作る(self, tmp_path):
        path = tmp_path / "a" / "b" / "budget.db"
        Store(path).prepare()
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        assert_new_file(path)

    def test_正しいファイルなら中の記録は変わらない(self, db):
        db.prepare()
        with db.connect(write=True) as conn:
            conn.executemany(INSERT, [SALARY, FOOD])
        before = db.path.read_bytes()

        Store(db.path).prepare()

        assert db.path.read_bytes() == before
        assert os.listdir(db.path.parent) == [db.path.name]
        assert rows(db) == [(1, *SALARY), (2, *FOOD)]

    def test_SQLiteでないファイルはエラーで中身は変わらない(self, db):
        db.path.parent.mkdir()
        db.path.write_bytes("これはデータベースではありません".encode() * 100)
        assert_refused_without_change(db)

    @pytest.mark.parametrize("version", [0, 2])
    def test_版が1でないファイルはエラーで中身は変わらない(self, db, version):
        make_file(db.path, *store.SCHEMA, f"PRAGMA user_version = {version}")
        assert_refused_without_change(db)

    def test_recordsの表がないファイルはエラーで中身は変わらない(self, db):
        make_file(db.path, "CREATE TABLE other (x)", "PRAGMA user_version = 1")
        assert_refused_without_change(db)

    def test_途中が壊れたファイルはエラーで中身は変わらない(self, db):
        db.prepare()
        with db.connect(write=True) as conn:
            conn.executemany(
                INSERT, [("expense", "2026-12-26", 1980, "食費", "あ" * 100)] * 500
            )
        data = bytearray(db.path.read_bytes())
        middle = len(data) // 2 // 4096 * 4096
        assert middle > 0
        data[middle : middle + 4096] = b"\xff" * 4096
        db.path.write_bytes(data)
        assert_refused_without_change(db)

    def test_読み取り専用のファイルはエラーで中身は変わらない(self, db):
        db.prepare()
        db.path.chmod(0o400)
        if os.access(db.path, os.W_OK):
            pytest.skip("この利用者には、読み取り専用の設定が効かない")
        assert_refused_without_change(db)

    def test_フォルダを作れなければエラーで絶対パスを持つ(self, tmp_path):
        (tmp_path / "file").write_text("フォルダではない")
        path = tmp_path / "file" / "data" / "budget.db"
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
                conn.execute(INSERT, FOOD)
                1 / 0
        assert rows(db) == []

    def test_使用中でも5秒以内に終われば成功する(self, db):
        db.prepare()
        locked = threading.Event()

        def hold():
            with db.connect(write=True) as conn:
                conn.execute(INSERT, SALARY)
                locked.set()
                time.sleep(1)

        thread = threading.Thread(target=hold)
        thread.start()
        try:
            assert locked.wait(5)
            with db.connect(write=True) as conn:
                conn.execute(INSERT, FOOD)
        finally:
            thread.join()
        assert rows(db) == [(1, *SALARY), (2, *FOOD)]

    def test_使用中のまま5秒たつとエラー(self, db):
        db.prepare()
        with db.connect(write=True):
            start = time.monotonic()
            with pytest.raises(StorageError):
                with db.connect(write=True):
                    pass
            waited = time.monotonic() - start
        assert 4.5 <= waited < 7


@pytest.fixture
def ready(db):
    """準備が済んだ Store。"""
    db.prepare()
    return db


def values(record):
    return (record.kind, record.date, record.amount, record.category, record.memo)


def expense(date, amount=100, memo=""):
    return ("expense", date, amount, "食費", memo)


class TestAdd:
    def test_開き直しても同じ内容で一覧にある(self, ready):
        salary = ready.add(*SALARY)
        food = ready.add(*FOOD)

        records = Store(ready.path).month(2026, 12).records

        assert [(r.id, *values(r)) for r in records] == [
            (food, *FOOD), (salary, *SALARY),
        ]

    def test_同じ内容を2回登録すると別のIDの2件になる(self, ready):
        ids = [ready.add(*FOOD), ready.add(*FOOD)]
        assert ids[0] != ids[1]
        records = ready.month(2026, 12).records
        assert sorted(r.id for r in records) == ids
        assert [values(r) for r in records] == [FOOD, FOOD]


class TestMonth:
    @pytest.mark.parametrize(
        ("year", "month", "inside", "outside"),
        [
            (2026, 12, ["2026-12-31", "2026-12-01"], ["2026-11-30", "2027-01-01"]),
            (2026, 4, ["2026-04-30", "2026-04-01"], ["2026-03-31", "2026-05-01"]),
            (2028, 2, ["2028-02-29", "2028-02-01"], ["2028-01-31", "2028-03-01"]),
            (2000, 1, ["2000-01-31", "2000-01-01"], ["2000-02-01"]),
            (2099, 12, ["2099-12-31", "2099-12-01"], ["2099-11-30"]),
        ],
    )
    def test_1日から末日までだけが入る(self, ready, year, month, inside, outside):
        for date in inside + outside:
            ready.add(*expense(date))
        assert [r.date for r in ready.month(year, month).records] == inside

    def test_日付の新しい順で同じ日付ならIDの大きい順(self, ready):
        a = ready.add(*expense("2026-12-10"))
        b = ready.add(*expense("2026-12-20"))
        c = ready.add(*expense("2026-12-10"))
        d = ready.add(*expense("2026-12-05"))
        assert [r.id for r in ready.month(2026, 12).records] == [b, c, a, d]

    def test_合計はその月の記録だけ(self, ready):
        ready.add(*SALARY)
        ready.add("income", "2026-12-31", 1, "その他", "")
        ready.add(*FOOD)
        ready.add(*expense("2026-12-01", 20))
        ready.add("income", "2026-11-30", 7_000_000, "賞与", "")
        ready.add(*expense("2027-01-01", 9_000_000))

        month = ready.month(2026, 12)

        assert (month.income, month.expense) == (250_001, 2000)

    def test_記録がない月は合計がどちらも0(self, ready):
        ready.add(*FOOD)
        month = ready.month(2026, 11)
        assert month.records == []
        assert (month.income, month.expense) == (0, 0)


class TestGet:
    def test_1件を取り出せる(self, ready):
        ready.add(*SALARY)
        record_id = ready.add(*FOOD)
        record = ready.get(record_id)
        assert (record.id, *values(record)) == (record_id, *FOOD)


class TestDelete:
    def test_その記録だけがなくなり消した記録を返す(self, ready):
        salary = ready.add(*SALARY)
        food = ready.add(*FOOD)

        deleted = ready.delete(food)

        assert (deleted.id, *values(deleted)) == (food, *FOOD)
        assert rows(ready) == [(salary, *SALARY)]

    def test_一番大きいIDを消してもそのIDは使い回さない(self, ready):
        ready.add(*SALARY)
        last = ready.add(*FOOD)
        ready.delete(last)
        assert ready.add(*FOOD) > last


@pytest.mark.parametrize("record_id", [0, 2, 2**63 - 1, 2**63, 10**100])
@pytest.mark.parametrize("operation", ["get", "delete"])
def test_ないIDはRecordNotFoundでほかの記録は変わらない(ready, operation, record_id):
    ready.add(*FOOD)
    with pytest.raises(RecordNotFound):
        getattr(ready, operation)(record_id)
    assert rows(ready) == [(1, *FOOD)]


@pytest.mark.parametrize("action", ["INSERT", "DELETE"])
def test_登録と削除の途中で失敗すると操作の前のまま(ready, action):
    ready.add(*FOOD)
    with ready.connect(write=True) as conn:
        # 行を変えた直後に失敗させる。FAIL は、変えた行を自動では戻さない
        conn.execute(
            f"CREATE TRIGGER fail AFTER {action} ON records"
            " BEGIN SELECT RAISE(FAIL, 'テスト'); END"
        )
    with pytest.raises(StorageError):
        if action == "INSERT":
            ready.add(*SALARY)
        else:
            ready.delete(1)
    assert rows(ready) == [(1, *FOOD)]
