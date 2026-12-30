"""URLの受け付けと画面の表示。SQL と入力の決まりは書かない。"""

import datetime
import re
from collections.abc import Callable

from flask import Flask, abort, redirect, render_template, request, url_for
from werkzeug.routing import BaseConverter

from budget.store import RecordNotFound, StorageError, Store
from budget.validation import (
    CATEGORIES,
    MAX_DATE,
    MIN_DATE,
    validate,
    validate_opening_balance,
)

LOCAL_HOST = re.compile(r"(127\.0\.0\.1|localhost)(:[0-9]+)?", re.IGNORECASE)
MONTH = re.compile(r"([0-9]{4})-(0[1-9]|1[0-2])")

# 日本には夏時間がないため、いつも UTC+9 でよい
JAPAN = datetime.timezone(datetime.timedelta(hours=9))

KIND_NAMES = {"expense": "支出", "income": "収入"}
FIELDS = ("kind", "date", "amount", "category", "memo")


def today_in_japan(now: datetime.datetime | None = None) -> datetime.date:
    """日本時間での日付。now を省くと今の時刻を使う。"""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return now.astimezone(JAPAN).date()


class RecordId(BaseConverter):
    """URLの中の記録の番号。標準の int は全角の数字も受け付けるため、使わない。"""

    regex = "[0-9]+"

    def to_python(self, value: str) -> int:
        # とても長い数字は int() がエラーにするため、20桁で切る。
        # 20桁の番号は SQLite の範囲を超えていて、どの記録にも当たらない
        return int(value.lstrip("0")[:20] or "0")


def create_app(store: Store, today: Callable[[], datetime.date]) -> Flask:
    """store は、起動時の確認（prepare）が済んだものを渡す。

    today は、今日の日付を返す関数。
    """
    app = Flask(__name__)
    # とても長いメモでも、入力の誤りとして文言を出せるように、上限を外す
    app.config["MAX_FORM_MEMORY_SIZE"] = None
    app.url_map.converters["record_id"] = RecordId
    app.jinja_env.filters["yen"] = lambda amount: f"{amount:,}円"

    @app.before_request
    def refuse_other_sites():
        """ログインがないため、ほかのサイトからの読み取りと操作を断る。"""
        host = request.headers.get("Host", "")
        if not LOCAL_HOST.fullmatch(host):
            abort(403)
        origin = request.headers.get("Origin")
        if request.method == "POST" and origin is not None:
            if origin.lower() != f"http://{host}".lower():
                abort(403)

    @app.after_request
    def refuse_framing(response):
        """ほかのサイトに画面を埋め込まれ、操作させられるのを防ぐ。"""
        response.headers["X-Frame-Options"] = "DENY"
        return response

    def index_page(first_day: datetime.date, form=None, errors=()):
        """first_day の月の一覧画面。form を省くと、入力欄は初期値になる。"""
        initial = {name: "" for name in FIELDS}
        initial |= {"kind": "expense", "date": today().isoformat()}
        return render_template(
            "index.html",
            first_day=first_day,
            previous=_previous_month(first_day),
            following=_next_month(first_day),
            month=store.month(first_day.year, first_day.month),
            balance=store.balance(today()),
            kind_names=KIND_NAMES,
            categories=CATEGORIES,
            min_date=MIN_DATE,
            max_date=MAX_DATE,
            form=form or initial,
            errors=errors,
        )

    @app.get("/")
    def index():
        text = request.args.get("month")
        first_day = _this_month(today()) if text is None else _parse_month(text)
        if first_day is None:
            abort(404)
        return index_page(first_day)

    @app.post("/records")
    def add():
        # 整える前の入力。送られてこない項目は空とする
        form = {name: request.form.get(name, "") for name in FIELDS}
        checked = validate(**form)
        if checked.errors:
            shown = _parse_month(request.form.get("month", ""))
            page = index_page(shown or _this_month(today()), form, checked.errors)
            return page, 400
        store.add(
            checked.kind, checked.date, checked.amount, checked.category, checked.memo
        )
        return redirect(url_for("index", month=checked.date[:7]), 303)

    @app.get("/records/<record_id:record_id>/delete")
    def confirm_delete(record_id):
        record = store.get(record_id)
        return render_template(
            "delete.html",
            record=record,
            kind_name=KIND_NAMES[record.kind],
            month=record.date[:7],
        )

    @app.post("/records/<record_id:record_id>/delete")
    def delete(record_id):
        record = store.delete(record_id)
        return redirect(url_for("index", month=record.date[:7]), 303)

    @app.get("/opening-balance")
    def opening_balance():
        return render_template("opening_balance.html", amount=store.opening_balance())

    @app.post("/opening-balance")
    def save_opening_balance():
        text = request.form.get("amount", "")
        amount, errors = validate_opening_balance(text)
        if errors:
            page = render_template("opening_balance.html", amount=text, errors=errors)
            return page, 400
        store.set_opening_balance(amount)
        return redirect(url_for("index"), 303)

    @app.errorhandler(RecordNotFound)
    def record_not_found(_):
        # 記録が消えていて、どの月だったか分からないため、今月を表示する
        message = "記録が見つかりません。すでに削除された可能性があります。"
        return index_page(_this_month(today()), errors=[message]), 404

    @app.errorhandler(403)
    def forbidden(_):
        return _error_page("この操作は許可されていません。", 403)

    @app.errorhandler(404)
    def page_not_found(_):
        return _error_page("ページが見つかりません。", 404)

    @app.errorhandler(405)
    def method_not_allowed(_):
        return _error_page("この操作はできません。", 405)

    @app.errorhandler(StorageError)
    def storage_error(e):
        return _error_page(
            f"データを読み書きできません。（ファイル：{e.path}）", 500
        )

    @app.errorhandler(500)
    def unexpected_error(_):
        # 詳しい内容は、ここに来る前に Flask が標準エラー出力に出している
        return _error_page("エラーが発生しました。", 500)

    return app


# 月は、その月の1日の日付で表す


def _this_month(today: datetime.date) -> datetime.date:
    """今日の月。扱える範囲の外なら、範囲の端の月。"""
    return min(max(today, MIN_DATE), MAX_DATE).replace(day=1)


def _parse_month(text: str) -> datetime.date | None:
    """YYYY-MM の形で、扱える範囲の中なら月を返す。"""
    match = MONTH.fullmatch(text)
    if not match or not MIN_DATE.year <= int(match[1]) <= MAX_DATE.year:
        return None
    return datetime.date(int(match[1]), int(match[2]), 1)


def _previous_month(first_day: datetime.date) -> datetime.date | None:
    if first_day <= MIN_DATE:
        return None
    return (first_day - datetime.timedelta(days=1)).replace(day=1)


def _next_month(first_day: datetime.date) -> datetime.date | None:
    following = (first_day + datetime.timedelta(days=31)).replace(day=1)
    return following if following <= MAX_DATE else None


def _error_page(message: str, status: int) -> tuple[str, int]:
    return render_template("error.html", message=message), status
