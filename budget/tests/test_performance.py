"""10,000件での応答時間（収支の設計 4.3、残高表示の設計 4.2）。"""

import datetime
import time

import pytest

from budget import store, web
from budget.store import Store

LIMIT_SECONDS = 1.0
TOTAL = 10_000
SHOWN = 100
TODAY = datetime.date(2026, 12, 27)
MEMO = "あ" * 100  # 登録できる一番長いメモ


def fill(records):
    """表示する月（2026年12月）に100件、ほかの99か月に100件ずつ入れる。"""
    months = [(2026, 12)] + [(2018 + i // 12, i % 12 + 1) for i in range(99)]
    rows = [
        ("expense", f"{year}-{month:02}-{i % TODAY.day + 1:02}", 99_999_999, "水道光熱費", MEMO)
        for year, month in months
        for i in range(SHOWN)
    ]
    with records.connect(write=True) as conn:
        conn.executemany(
            "INSERT INTO records (kind, date, amount, category, memo)"
            " VALUES (?, ?, ?, ?, ?)",
            rows,
        )


@pytest.fixture
def records(data_dir):
    s = Store(store.data_file())
    s.prepare()
    fill(s)
    with s.connect() as conn:
        # 残高の計算に入る記録が一番多い場合で測るため、すべて今日以前にする
        assert conn.execute(
            "SELECT COUNT(*), SUM(date <= ?) FROM records", (TODAY.isoformat(),)
        ).fetchone()[:] == (TOTAL, TOTAL)
    assert len(s.month(2026, 12).records) == SHOWN
    return s


FORM = {
    "kind": "expense", "date": "2026-12-27", "amount": "99999999",
    "category": "水道光熱費", "memo": MEMO, "month": "2026-12",
}

# ID が1の記録は、表示する月にある
REQUESTS = {
    "今月の一覧": ("GET", "/", None, 200),
    "指定した月の一覧": ("GET", "/?month=2026-12", None, 200),
    "登録": ("POST", "/records", FORM, 303),
    "削除の確認画面": ("GET", "/records/1/delete", None, 200),
    "削除": ("POST", "/records/1/delete", None, 303),
    "最初の金額の設定画面": ("GET", "/opening-balance", None, 200),
    "最初の金額の保存": ("POST", "/opening-balance", {"amount": "999999999"}, 303),
}


def measure(records, name):
    """1回だけ送り、応答を返し終えるまでの秒数を返す。"""
    method, url, data, status = REQUESTS[name]
    client = web.create_app(records, lambda: TODAY).test_client()
    start = time.perf_counter()
    response = client.open(url, method=method, data=data)
    body = response.get_data()
    seconds = time.perf_counter() - start
    assert response.status_code == status
    if name.endswith("一覧"):
        assert body.count(b'<tr class="record">') == SHOWN
    return seconds


@pytest.mark.parametrize("name", REQUESTS)
def test_1秒以内に応答する(records, name):
    seconds = measure(records, name)
    print(f"{name}：{seconds:.3f}秒")
    assert seconds <= LIMIT_SECONDS
