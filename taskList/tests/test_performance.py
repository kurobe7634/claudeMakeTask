"""1000件のタスクがある状態での応答時間（design.md の 4.3）。"""

import time

import pytest

from tasklist import store, web
from tasklist.store import Store

LIMIT_SECONDS = 1.0
TITLE = "あ" * 100
MEMO = "い" * 1000

TODO_ID = 1  # 未完了のタスク
DONE_ID = 501  # 完了したタスク


@pytest.fixture
def tasks():
    """未完了500件（ID 1〜500）と、完了500件（ID 501〜1000）。"""
    s = Store(store.data_file())
    s.prepare()
    rows = [
        (TITLE, f"2027-{i % 12 + 1:02}-{i % 28 + 1:02}", MEMO, None)
        for i in range(500)
    ] + [(TITLE, None, MEMO, i + 1) for i in range(500)]
    with s.connect(write=True) as conn:
        conn.executemany(
            "INSERT INTO tasks (title, due, memo, completed_seq) VALUES (?, ?, ?, ?)",
            rows,
        )
    loaded = s.list_all()
    assert len(loaded) == 1000
    assert sum(t.completed for t in loaded) == 500
    assert not s.get(TODO_ID).completed and s.get(DONE_ID).completed
    return s


FORM = {"title": "う" * 100, "due": "2027-06-15", "memo": "え" * 1000}


@pytest.mark.parametrize(
    "method, url, data, status",
    [
        ("GET", "/", None, 200),
        ("POST", "/tasks", FORM, 303),
        ("GET", f"/tasks/{TODO_ID}/edit", None, 200),
        ("POST", f"/tasks/{TODO_ID}/edit", FORM, 303),
        ("POST", f"/tasks/{TODO_ID}/complete", None, 303),
        ("POST", f"/tasks/{DONE_ID}/reopen", None, 303),
        ("GET", f"/tasks/{TODO_ID}/delete", None, 200),
        ("POST", f"/tasks/{TODO_ID}/delete", None, 303),
    ],
    ids=[
        "一覧",
        "追加",
        "編集画面",
        "編集の保存",
        "完了",
        "未完了に戻す",
        "削除の確認画面",
        "削除",
    ],
)
def test_1000件で1秒以内に応答する(tasks, record_property, method, url, data, status):
    client = web.create_app(tasks).test_client()

    start = time.perf_counter()
    r = client.open(url, method=method, data=data)
    elapsed = time.perf_counter() - start

    record_property("seconds", f"{elapsed:.3f}")
    assert r.status_code == status
    assert elapsed <= LIMIT_SECONDS, f"{elapsed:.3f}秒かかった"
