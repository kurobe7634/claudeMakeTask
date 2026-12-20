"""URLの受け付けと画面の表示。SQL と入力の決まりは書かない。"""

import re

from flask import Flask, abort, redirect, render_template, request, url_for

from tasklist.store import StorageError, Store, TaskNotFound
from tasklist.validation import validate

LOCAL_HOST = re.compile(r"(127\.0\.0\.1|localhost)(:[0-9]+)?", re.IGNORECASE)

EMPTY_FORM = {"title": "", "due": "", "memo": ""}


def create_app(store: Store) -> Flask:
    """store は、起動時の確認（prepare）が済んだものを渡す。"""
    app = Flask(__name__)
    # とても長いメモでも、入力の誤りとして文言を出せるように、上限を外す
    app.config["MAX_FORM_MEMORY_SIZE"] = None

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

    def index_page(form=EMPTY_FORM, errors=()):
        return render_template(
            "index.html", tasks=store.list_all(), form=form, errors=errors
        )

    @app.get("/")
    def index():
        return index_page()

    @app.post("/tasks")
    def add():
        form = _read_form()
        values, errors = validate(**form)
        if errors:
            return index_page(form, errors), 400
        store.add(values.title, values.due, values.memo)
        return redirect(url_for("index"), 303)

    @app.get("/tasks/<int:task_id>/edit")
    def edit(task_id):
        task = store.get(task_id)
        form = {"title": task.title, "due": task.due or "", "memo": task.memo}
        return render_template("edit.html", task_id=task_id, form=form)

    @app.post("/tasks/<int:task_id>/edit")
    def save(task_id):
        # 入力の誤りより先に、タスクがあることを確かめる（なければ TaskNotFound）
        store.get(task_id)
        form = _read_form()
        values, errors = validate(**form)
        if errors:
            page = render_template(
                "edit.html", task_id=task_id, form=form, errors=errors
            )
            return page, 400
        store.update(task_id, values.title, values.due, values.memo)
        return redirect(url_for("index"), 303)

    @app.post("/tasks/<int:task_id>/complete")
    def complete(task_id):
        store.complete(task_id)
        return redirect(url_for("index"), 303)

    @app.post("/tasks/<int:task_id>/reopen")
    def reopen(task_id):
        store.reopen(task_id)
        return redirect(url_for("index"), 303)

    @app.get("/tasks/<int:task_id>/delete")
    def confirm_delete(task_id):
        return render_template("delete.html", task=store.get(task_id))

    @app.post("/tasks/<int:task_id>/delete")
    def delete(task_id):
        store.delete(task_id)
        return redirect(url_for("index"), 303)

    @app.errorhandler(TaskNotFound)
    def task_not_found(_):
        message = "タスクが見つかりません。すでに削除された可能性があります。"
        return index_page(errors=[message]), 404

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


def _read_form() -> dict[str, str]:
    """送られてきた入力を、整えずに返す。送られてこない項目は空とする。"""
    return {name: request.form.get(name, "") for name in EMPTY_FORM}


def _error_page(message: str, status: int) -> tuple[str, int]:
    return render_template("error.html", message=message), status
