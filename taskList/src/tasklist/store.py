"""タスクの保存。画面や端末には表示しない。Flask も使わない。"""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

DATA_DIR_ENV = "TASKLIST_DATA_DIR"
FILE_NAME = "tasks.db"

# このファイルは taskList/src/tasklist/ にある（pip install -e . が前提）
PROJECT_DIR = Path(__file__).resolve().parents[2]

USER_VERSION = 1
SCHEMA = """
CREATE TABLE tasks (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  title         TEXT NOT NULL,
  due           TEXT,
  memo          TEXT NOT NULL,
  completed_seq INTEGER
)
"""

BUSY_TIMEOUT_SECONDS = 5


class StorageError(Exception):
    """データを読み書きできない。path はデータファイルの絶対パス。"""

    def __init__(self, path: Path):
        super().__init__(str(path))
        self.path = path


class TaskNotFound(Exception):
    """対象のタスクがない。"""


@dataclass(frozen=True)
class Task:
    id: int
    title: str
    due: str | None
    memo: str
    completed: bool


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
        """起動時に1回呼ぶ。ファイルがなければ作り、あれば壊れていないか確かめる。"""
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self.path.exists() or self.path.stat().st_size == 0:
                self._create()
        except (sqlite3.Error, OSError) as e:
            raise StorageError(self.path) from e
        self._check()

    def list_all(self) -> list[Task]:
        """未完了（期限の早い順、期限なしは最後）、完了（新しく完了にした順）で返す。"""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM tasks
                ORDER BY completed_seq IS NOT NULL, completed_seq DESC,
                         due IS NULL, due, id
                """
            ).fetchall()
        return [_to_task(row) for row in rows]

    def get(self, task_id: int) -> Task:
        with self.connect() as conn:
            return _to_task(_find(conn, task_id))

    def add(self, title: str, due: str | None, memo: str) -> int:
        """追加したタスクの ID を返す。"""
        with self.connect(write=True) as conn:
            return conn.execute(
                "INSERT INTO tasks (title, due, memo) VALUES (?, ?, ?)",
                (title, due, memo),
            ).lastrowid

    def update(self, task_id: int, title: str, due: str | None, memo: str) -> None:
        with self.connect(write=True) as conn:
            _find(conn, task_id)
            conn.execute(
                "UPDATE tasks SET title = ?, due = ?, memo = ? WHERE id = ?",
                (title, due, memo, task_id),
            )

    def complete(self, task_id: int) -> None:
        """すでに完了していれば、完了の順番も含めて何も変えない。"""
        with self.connect(write=True) as conn:
            _find(conn, task_id)
            conn.execute(
                """
                UPDATE tasks
                SET completed_seq =
                    (SELECT COALESCE(MAX(completed_seq), 0) + 1 FROM tasks)
                WHERE id = ? AND completed_seq IS NULL
                """,
                (task_id,),
            )

    def reopen(self, task_id: int) -> None:
        with self.connect(write=True) as conn:
            _find(conn, task_id)
            conn.execute(
                "UPDATE tasks SET completed_seq = NULL WHERE id = ?", (task_id,)
            )

    def delete(self, task_id: int) -> None:
        with self.connect(write=True) as conn:
            _find(conn, task_id)
            conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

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
            conn.execute(SCHEMA)
            conn.execute(f"PRAGMA user_version = {USER_VERSION}")
            conn.execute("COMMIT")

    def _check(self) -> None:
        with self.connect() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version != USER_VERSION:
                raise StorageError(self.path)
            result = [row[0] for row in conn.execute("PRAGMA quick_check")]
            if result != ["ok"]:
                raise StorageError(self.path)
            conn.execute(
                "SELECT id, title, due, memo, completed_seq FROM tasks"
            ).fetchall()


def _find(conn: sqlite3.Connection, task_id: int) -> sqlite3.Row:
    # SQLite の整数の範囲を超える値は渡せない（OverflowError になる）
    if not 0 < task_id < 2**63:
        raise TaskNotFound(task_id)
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise TaskNotFound(task_id)
    return row


def _to_task(row: sqlite3.Row) -> Task:
    return Task(
        id=row["id"],
        title=row["title"],
        due=row["due"],
        memo=row["memo"],
        completed=row["completed_seq"] is not None,
    )
