"""記録の保存。画面や端末には表示しない。Flask も使わない。"""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

DATA_DIR_ENV = "BUDGET_DATA_DIR"
FILE_NAME = "budget.db"

# このファイルは budget/src/budget/ にある（pip install -e . が前提）
PROJECT_DIR = Path(__file__).resolve().parents[2]

USER_VERSION = 1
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

    def prepare(self) -> None:
        """起動時に1回呼ぶ。ファイルがなければ作り、使えるかを確かめる。"""
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self.path.exists() or self.path.stat().st_size == 0:
                self._create()
            self._check()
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
            for statement in SCHEMA:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {USER_VERSION}")
            conn.execute("COMMIT")

    def _check(self) -> None:
        with closing(self._open("rw")) as conn:
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version != USER_VERSION:
                raise StorageError(self.path)
            result = [row[0] for row in conn.execute("PRAGMA quick_check")]
            if result != ["ok"]:
                raise StorageError(self.path)
            conn.execute(
                "SELECT id, kind, date, amount, category, memo FROM records"
            ).fetchall()
            # BEGIN IMMEDIATE は読み取り専用のファイルでも成功するため、
            # 同じ値を書いてみて、確定せずに元に戻す
            conn.execute(f"PRAGMA user_version = {USER_VERSION}")
            conn.execute("ROLLBACK")


def _find(conn: sqlite3.Connection, record_id: int) -> Record:
    # SQLite の整数の範囲を超える値は渡せない（OverflowError になる）
    if record_id <= MAX_ID:
        row = conn.execute(
            "SELECT * FROM records WHERE id = ?", (record_id,)
        ).fetchone()
        if row:
            return Record(**row)
    raise RecordNotFound
