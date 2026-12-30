"""記録の保存。画面や端末には表示しない。Flask も使わない。"""

import datetime
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from budget.validation import MAX_OPENING_BALANCE

DATA_DIR_ENV = "BUDGET_DATA_DIR"
FILE_NAME = "budget.db"

# このファイルは budget/src/budget/ にある（pip install -e . が前提）
PROJECT_DIR = Path(__file__).resolve().parents[2]

# データの形の版。版1は SCHEMA だけ、版2はそれに SETTINGS_SCHEMA を足したもの
USER_VERSION = 2
SCHEMA = (
    """
CREATE TABLE records (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  kind     TEXT NOT NULL,
  date     TEXT NOT NULL,
  amount   INTEGER NOT NULL,
  category TEXT NOT NULL,
  memo     TEXT NOT NULL
)
""",
    "CREATE INDEX idx_records_date ON records (date)",
)
SETTINGS_SCHEMA = (
    """
CREATE TABLE settings (
  id              INTEGER PRIMARY KEY CHECK (id = 1),
  opening_balance INTEGER NOT NULL
)
""",
    "INSERT INTO settings (id, opening_balance) VALUES (1, 0)",
)

BUSY_TIMEOUT_SECONDS = 5
MAX_ID = 2**63 - 1


class StorageError(Exception):
    """データを読み書きできない。path はデータファイルの絶対パス。"""

    def __init__(self, path: Path):
        super().__init__(str(path))
        self.path = path


class RecordNotFound(Exception):
    """対象の記録がない。"""


@dataclass(frozen=True)
class Record:
    id: int
    kind: str
    date: str
    amount: int
    category: str
    memo: str


@dataclass(frozen=True)
class Month:
    """1か月分の記録と合計。"""

    records: list[Record]
    income: int
    expense: int


def data_file() -> Path:
    """データファイルの絶対パスを返す。ファイルやフォルダには触れない。"""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(os.path.abspath(override)) / FILE_NAME
    return PROJECT_DIR / "data" / FILE_NAME


class Store:
    def __init__(self, path: Path):
        self.path = path

    def prepare(self) -> Path | None:
        """起動時に1回呼ぶ。ファイルがなければ作り、使えるかを確かめる。

        版1のファイルは、控えを作ってから版2に変え、控えの場所を返す。
        """
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self.path.exists() or self.path.stat().st_size == 0:
                self._create()
            return self._check()
        except (sqlite3.Error, OSError) as e:
            raise StorageError(self.path) from e

    def add(
        self, kind: str, date: str, amount: int, category: str, memo: str
    ) -> int:
        """登録した記録の ID を返す。"""
        with self.connect(write=True) as conn:
            return conn.execute(
                "INSERT INTO records (kind, date, amount, category, memo)"
                " VALUES (?, ?, ?, ?, ?)",
                (kind, date, amount, category, memo),
            ).lastrowid

    def month(self, year: int, month: int) -> Month:
        """日付の新しい順（同じ日付なら、後に登録したものが先）で返す。"""
        prefix = f"{year:04}-{month:02}"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM records
                WHERE date BETWEEN ? AND ?
                ORDER BY date DESC, id DESC
                """,
                # 文字の順で比べるため、30日までの月でも31日と書いてよい
                (f"{prefix}-01", f"{prefix}-31"),
            ).fetchall()
        records = [Record(**row) for row in rows]
        return Month(
            records=records,
            income=sum(r.amount for r in records if r.kind == "income"),
            expense=sum(r.amount for r in records if r.kind == "expense"),
        )

    def get(self, record_id: int) -> Record:
        with self.connect() as conn:
            return _find(conn, record_id)

    def delete(self, record_id: int) -> Record:
        """削除した記録を返す。"""
        with self.connect(write=True) as conn:
            record = _find(conn, record_id)
            conn.execute("DELETE FROM records WHERE id = ?", (record_id,))
        return record

    def balance(self, today: datetime.date) -> int:
        """現在の残高。日付が today 以前の記録だけを入れる。"""
        with self.connect() as conn:
            return conn.execute(
                """
                SELECT opening_balance + (
                    SELECT COALESCE(
                        SUM(CASE kind WHEN 'income' THEN amount ELSE -amount END), 0
                    )
                    FROM records WHERE date <= ?
                )
                FROM settings
                """,
                (today.isoformat(),),
            ).fetchone()[0]

    def opening_balance(self) -> int:
        """最初の金額。設定していなければ0。"""
        with self.connect() as conn:
            return conn.execute("SELECT opening_balance FROM settings").fetchone()[0]

    def set_opening_balance(self, amount: int) -> None:
        with self.connect(write=True) as conn:
            conn.execute("UPDATE settings SET opening_balance = ?", (amount,))

    def back_up(self) -> Path:
        """版1のデータファイルの控えを同じフォルダに作り、その場所を返す。"""
        target = self._free_backup_path()
        # 途中で止まったものを正しい控えと間違えないように、書き終えてから名前を変える
        temporary = target.with_name(f"{target.name}.tmp")
        try:
            temporary.unlink(missing_ok=True)
            try:
                with (
                    closing(self._open("rw")) as source,
                    closing(sqlite3.connect(temporary)) as copy,
                ):
                    source.backup(copy)
                    _quick_check(copy)
                temporary.rename(target)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        except (sqlite3.Error, OSError) as e:
            raise StorageError(self.path) from e
        return target

    def _free_backup_path(self) -> Path:
        """budget-v1.db、budget-v1-2.db、… のうち、まだない名前。"""
        name = f"{self.path.stem}-v1"
        target = self.path.with_name(f"{name}{self.path.suffix}")
        number = 2
        while os.path.lexists(target):
            target = self.path.with_name(f"{name}-{number}{self.path.suffix}")
            number += 1
        return target

    @contextmanager
    def connect(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        """1つの操作のための接続。抜けると確定し、例外が出ると操作の前に戻る。"""
        try:
            # mode=rw：ファイルがなくても、新しく作らない
            with closing(self._open("rw")) as conn:
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield conn
                conn.execute("COMMIT")
                # 例外が出たときは、COMMIT せずに閉じることで元に戻る
        except (sqlite3.Error, OSError) as e:
            raise StorageError(self.path) from e

    def _open(self, mode: str) -> sqlite3.Connection:
        conn = sqlite3.connect(
            f"{self.path.as_uri()}?mode={mode}",
            uri=True,
            timeout=BUSY_TIMEOUT_SECONDS,
            isolation_level=None,  # トランザクションは自分で始めて終える
        )
        conn.row_factory = sqlite3.Row
        return conn

    def _create(self) -> None:
        with closing(self._open("rwc")) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for statement in SCHEMA + SETTINGS_SCHEMA:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {USER_VERSION}")
            conn.execute("COMMIT")

    def _check(self) -> Path | None:
        with closing(self._open("rw")) as conn:
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version not in (1, USER_VERSION):
                raise StorageError(self.path)
            _quick_check(conn)
            conn.execute(
                "SELECT id, kind, date, amount, category, memo FROM records"
            ).fetchall()
            if version == USER_VERSION and not _settings_ok(conn):
                raise StorageError(self.path)
            # BEGIN IMMEDIATE は読み取り専用のファイルでも成功するため、
            # 同じ値を書いてみて、書き込めることを確かめる
            conn.execute(f"PRAGMA user_version = {version}")
            if version == USER_VERSION:
                conn.execute("ROLLBACK")
                return None

            # 控えを作ってから確定するまで、ほかの処理には書き込ませない
            backup = self.back_up()
            for statement in SETTINGS_SCHEMA:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {USER_VERSION}")
            conn.execute("COMMIT")
            return backup


def _quick_check(conn: sqlite3.Connection) -> None:
    """ファイルが壊れていれば sqlite3.DatabaseError にする。"""
    result = [row[0] for row in conn.execute("PRAGMA quick_check")]
    if result != ["ok"]:
        raise sqlite3.DatabaseError(result[0])


def _settings_ok(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT opening_balance FROM settings WHERE id = 1").fetchone()
    return (
        row is not None
        and isinstance(row[0], int)
        and 0 <= row[0] <= MAX_OPENING_BALANCE
    )


def _find(conn: sqlite3.Connection, record_id: int) -> Record:
    # SQLite の整数の範囲を超える値は渡せない（OverflowError になる）
    if record_id <= MAX_ID:
        row = conn.execute(
            "SELECT * FROM records WHERE id = ?", (record_id,)
        ).fetchone()
        if row:
            return Record(**row)
    raise RecordNotFound
