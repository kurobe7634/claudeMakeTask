import re
import subprocess
import sys
from datetime import date
from html.parser import HTMLParser
from importlib.resources import files

import pytest

from tasklist import store, web
from tasklist.store import StorageError, Store

FORBIDDEN = "この操作は許可されていません。"


class Node:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    @property
    def text(self):
        return "".join(c if isinstance(c, str) else c.text for c in self.children)

    def all(self, tag=None, cls=None, **attrs):
        """条件に合う子孫を、画面に出る順に返す。"""
        found = []
        for c in self.children:
            if isinstance(c, str):
                continue
            if (
                tag in (None, c.tag)
                and (cls is None or cls in (c.attrs.get("class") or "").split())
                and all(c.attrs.get(k) == v for k, v in attrs.items())
            ):
                found.append(c)
            found += c.all(tag, cls, **attrs)
        return found

    def one(self, tag=None, cls=None, **attrs):
        found = self.all(tag, cls, **attrs)
        assert len(found) == 1, f"{tag} {cls} {attrs} が {len(found)} 個ある"
        return found[0]


class TreeBuilder(HTMLParser):
    VOID = {"meta", "link", "input", "br"}

    def __init__(self):
        super().__init__()
        self.root = Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        assert self.stack.pop().tag == tag, f"</{tag}> の対応が合わない"

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def parse(response):
    builder = TreeBuilder()
    builder.feed(response.text)
    builder.close()
    assert builder.stack == [builder.root], "閉じていないタグがある"
    return builder.root


def field_values(page):
    """3つの入力欄に、ブラウザが表示する値。"""
    memo = page.one("textarea", name="memo").text
    return {
        "title": page.one("input", name="title").attrs["value"],
        "due": page.one("input", name="due").attrs["value"],
        # ブラウザは <textarea> の直後の改行を1つ捨てる
        "memo": memo.removeprefix("\n"),
    }


EMPTY_FIELDS = {"title": "", "due": "", "memo": ""}


def errors(page):
    return [p.text for p in page.all("p", "error")]


COLUMNS = ["状態", "タイトル", "期限", "メモ", "完了", "編集", "削除"]


def shown_tasks(page):
    """一覧の表にあるタスクを (状態, タイトル, 期限, メモ) の並びで返す。空のマスは None。"""
    shown = []
    for row in page.all("tr", "task"):
        cells = row.all("td")
        assert len(cells) == len(COLUMNS)
        status, title, due, memo = [cell.text for cell in cells[:4]]
        shown.append((status, title, due or None, memo or None))
    return shown


@pytest.fixture
def tasks(data_dir):
    s = Store(store.data_file())
    s.prepare()
    return s


@pytest.fixture
def client(tasks):
    """本物のアプリに、エラーを起こすためのテスト用のURLを足したもの。"""
    app = web.create_app(tasks)

    def storage():
        raise StorageError(tasks.path)

    def boom():
        raise RuntimeError("くわしい内容")

    app.add_url_rule("/test/ok", "ok", lambda: "通過", methods=["GET", "POST"])
    app.add_url_rule("/test/storage", "storage", storage)
    app.add_url_rule("/test/boom", "boom", boom)
    return app.test_client()


class TestHost:
    @pytest.mark.parametrize(
        "host",
        ["127.0.0.1", "127.0.0.1:8765", "localhost", "localhost:8766", "LOCALHOST:1"],
    )
    def test_自分のPCの名前ならポートが何でも通る(self, client, host):
        r = client.get("/test/ok", headers={"Host": host})
        assert (r.status_code, r.text) == (200, "通過")

    @pytest.mark.parametrize(
        "host",
        [
            "example.com",
            "example.com:8765",
            "127.0.0.1.example.com",
            "localhost.example.com:8765",
            "example.com@localhost",
            "192.168.0.10:8765",
            "",
        ],
    )
    @pytest.mark.parametrize("path", ["/test/ok", "/static/style.css", "/nothing"])
    def test_それ以外は403(self, client, host, path):
        r = client.get(path, headers={"Host": host})
        assert r.status_code == 403
        assert FORBIDDEN in r.text


class TestOrigin:
    HOST = "127.0.0.1:8765"

    def post(self, client, **headers):
        return client.post("/test/ok", headers={"Host": self.HOST, **headers})

    def test_Originがなければ通る(self, client):
        assert self.post(client).status_code == 200

    def test_Hostと一致すれば通る(self, client):
        assert self.post(client, Origin="http://127.0.0.1:8765").status_code == 200

    @pytest.mark.parametrize(
        "origin",
        [
            "http://example.com",
            "http://127.0.0.1:9999",
            "http://localhost:8765",
            "https://127.0.0.1:8765",
            "null",
            "",
        ],
    )
    def test_一致しなければ403(self, client, origin):
        r = self.post(client, Origin=origin)
        assert r.status_code == 403
        assert FORBIDDEN in r.text


class TestErrorPage:
    def assert_page(self, r, status, message):
        assert r.status_code == status
        assert "<title>タスク管理</title>" in r.text
        assert "<h1>エラー</h1>" in r.text
        assert f'<p class="error">{message}</p>' in r.text
        assert '<a href="/">一覧へ戻る</a>' in r.text

    def test_ないURLは404(self, client):
        self.assert_page(client.get("/nothing"), 404, "ページが見つかりません。")

    def test_違うメソッドは405(self, client):
        self.assert_page(client.delete("/test/ok"), 405, "この操作はできません。")

    def test_許可されていない操作は403(self, client):
        r = client.get("/test/ok", headers={"Host": "example.com"})
        self.assert_page(r, 403, FORBIDDEN)

    def test_データを読み書きできなければ500でパスを出す(self, client, tasks):
        self.assert_page(
            client.get("/test/storage"),
            500,
            f"データを読み書きできません。（ファイル：{tasks.path}）",
        )

    def test_想定していないエラーは500で詳しい内容は画面に出さない(self, client):
        r = client.get("/test/boom")
        self.assert_page(r, 500, "エラーが発生しました。")
        assert "くわしい内容" not in r.text

    def test_想定していないエラーの詳しい内容は標準エラー出力に出る(self):
        # pytest の中では、ログの出力先が pytest に変わるため、別プロセスで確かめる
        code = """
from tasklist import store, web
s = store.Store(store.data_file())
s.prepare()
app = web.create_app(s)
def boom():
    raise RuntimeError("くわしい内容")
app.add_url_rule("/test/boom", "boom", boom)
print(app.test_client().get("/test/boom").status_code)
"""
        r = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True
        )
        assert r.stdout == "500\n"
        assert "RuntimeError: くわしい内容" in r.stderr


class TestStyle:
    def rule(self, selector):
        css = files("tasklist").joinpath("static/style.css").read_text("utf-8")
        found = re.search(rf"^{re.escape(selector)} \{{(.*?)\}}", css, re.M | re.S)
        assert found, f"{selector} の指定がない"
        return found[1]

    def test_幅960pxで中央に置く(self):
        assert "max-width: 960px;" in self.rule("body")
        assert "margin: 0 auto;" in self.rule("body")
        assert "padding: 0 16px;" in self.rule("body")

    def test_エラーは赤(self):
        assert "color: #c00;" in self.rule(".error")

    def test_完了は灰色(self):
        assert "color: #666;" in self.rule(".done")

    def test_状態は未完了が赤で完了が青(self, client, tasks):
        assert "color: #c00;" in self.rule("td.status")
        assert "color: #1a5fb4;" in self.rule(".done td.status")
        tasks.add("A", None, "")
        tasks.complete(tasks.add("B", None, ""))
        page = parse(client.get("/"))
        assert [
            (row.one("td", "status").text, "done" in row.attrs["class"].split())
            for row in page.all("tr", "task")
        ] == [("未完了", False), ("完了", True)]

    def test_画面からstyle_cssを読み込める(self, client):
        assert 'href="/static/style.css"' in client.get("/nothing").text
        r = client.get("/static/style.css")
        assert r.status_code == 200
        assert r.mimetype == "text/css"

    def test_表のマスを罫線で区切り見出しに背景色を付ける(self):
        assert "border-collapse: collapse;" in self.rule("table")
        assert "border: 1px solid #999;" in self.rule("th, td")

    def test_見出しの行は青い背景と白い文字(self):
        assert "background: #1a5fb4;" in self.rule("th")
        assert "color: #fff;" in self.rule("th")

    def test_入力欄は名前と欄を左右にそろえて幅いっぱいに広げる(self):
        assert "display: grid;" in self.rule(".task-form")
        assert "grid-template-columns: max-content 1fr;" in self.rule(".task-form")
        assert "width: 100%;" in self.rule(".task-form .wide")

    def test_追加と保存のボタンは青い背景と白い文字(self):
        assert "background: #1a5fb4;" in self.rule(".task-form button")
        assert "color: #fff;" in self.rule(".task-form button")

    def test_一覧の操作は同じボタンの形で削除だけ赤い文字(self):
        assert "border: 1px solid #999;" in self.rule("td button, td a")
        assert "color: #c00;" in self.rule("td.delete a")

    def test_入力欄を枠で囲む(self, client):
        assert "border: 1px solid #999;" in self.rule(".task-form")
        form = parse(client.get("/")).one("form", action="/tasks")
        assert form.attrs["class"] == "task-form"

    def test_長い英数字を折り返す(self):
        assert "overflow-wrap: anywhere;" in self.rule(".title, .memo")

    def test_タイトルの列は30パーセントでメモ以外のほかの列は折り返さない(self):
        assert "width: 30%;" in self.rule("td.title")
        assert "white-space: nowrap;" in self.rule(
            "th, .status, .due, .complete, .edit, .delete"
        )

    def test_メモの改行を保つ(self):
        assert "white-space: pre-wrap;" in self.rule(".memo")


NO_TASKS = "タスクはありません。"


class TestIndex:
    def test_0件ならメッセージが出る(self, client):
        r = client.get("/")
        assert r.status_code == 200
        page = parse(r)
        assert page.one("title").text == "タスク管理"
        assert page.one("h1").text == "タスク管理"
        assert NO_TASKS in page.text
        assert shown_tasks(page) == []
        assert errors(page) == []

    def test_1件以上ならメッセージは出ない(self, client, tasks):
        tasks.add("牛乳を買う", None, "")
        page = parse(client.get("/"))
        assert NO_TASKS not in page.text
        assert shown_tasks(page) == [("未完了", "牛乳を買う", None, None)]

    def test_1件以上なら列の見出しが並ぶ表になる(self, client, tasks):
        assert parse(client.get("/")).all("table") == []
        tasks.complete(tasks.add("本を返す", None, ""))
        tasks.add("牛乳を買う", "2026-12-25", "低脂肪")
        table = parse(client.get("/")).one("table")
        assert [th.text for th in table.all("th")] == COLUMNS
        buttons = []
        for row in table.all("tr", "task"):
            cells = row.all("td")
            classes = [cell.attrs["class"] for cell in cells]
            assert classes == [
                "status", "title", "due", "memo", "complete", "edit", "delete",
            ]
            buttons.append(cells[4].one("button").text)
            assert cells[5].one("a").text == "編集"
            assert cells[6].one("a").text == "削除"
        assert buttons == ["完了にする", "未完了に戻す"]

    def test_未完了が上で完了が下_完了だけ取り消し線と灰色(self, client, tasks):
        tasks.complete(tasks.add("本を返す", "2026-12-01", ""))
        tasks.add("牛乳を買う", "2026-12-25", "低脂肪")
        page = parse(client.get("/"))
        assert shown_tasks(page) == [
            ("未完了", "牛乳を買う", "2026-12-25", "低脂肪"),
            ("完了", "本を返す", "2026-12-01", None),
        ]
        todo, done = page.all(cls="task")
        assert todo.all("s") == []
        assert "done" not in todo.attrs["class"].split()
        assert done.one("s").text == "本を返す"
        assert "done" in done.attrs["class"].split()

    def test_タグを入れても文字として表示される(self, client, tasks):
        tasks.add("<b>太字</b>&amp;", None, "<script>alert(1)</script>")
        page = parse(client.get("/"))
        assert shown_tasks(page) == [
            ("未完了", "<b>太字</b>&amp;", None, "<script>alert(1)</script>")
        ]
        assert page.all("b") == []
        assert page.all("script") == []

    def test_入力欄の形(self, client):
        page = parse(client.get("/"))
        form = page.one("form", action="/tasks")
        assert form.attrs["method"] == "post"
        assert form.one("button").text == "追加"
        assert [label.text.strip() for label in form.all("label")] == [
            "タイトル",
            "期限（任意）",
            "メモ（任意）",
        ]
        assert field_values(page) == EMPTY_FIELDS
        assert "タスクの追加" not in page.text
        fields = form.all("input") + form.all("textarea")
        assert [label.attrs["for"] for label in form.all("label")] == [
            field.attrs["id"] for field in fields
        ]
        assert ["wide" in (f.attrs.get("class") or "") for f in fields] == [
            True, False, True,
        ]

        due = form.one("input", name="due").attrs
        assert (due["type"], due["max"]) == ("date", "9999-12-31")
        for field in (form.one("input", name="title"), form.one("textarea")):
            assert "required" not in field.attrs
            assert "maxlength" not in field.attrs


class TestAdd:
    def test_追加すると一覧に出て入力欄は空になる(self, client):
        r = client.post(
            "/tasks",
            data={
                "title": " 牛乳を買う\u3000",
                "due": "2026-12-25",
                "memo": "低脂肪\r\n2本",
            },
        )
        assert (r.status_code, r.headers["Location"]) == (303, "/")

        page = parse(client.get("/"))
        assert shown_tasks(page) == [
            ("未完了", "牛乳を買う", "2026-12-25", "低脂肪\n2本")
        ]
        assert field_values(page) == EMPTY_FIELDS

    @pytest.mark.parametrize(
        "data", [{"title": "牛乳", "due": "", "memo": ""}, {"title": "牛乳"}]
    )
    def test_期限とメモがなければマスは空になる(self, client, data):
        assert client.post("/tasks", data=data).status_code == 303
        assert shown_tasks(parse(client.get("/"))) == [("未完了", "牛乳", None, None)]

    def test_誤りがあれば文言を出し入力を残して追加しない(self, client, tasks):
        tasks.add("前からある", None, "")
        data = {
            "title": " \u3000 ",
            "due": "2027-02-29",
            "memo": "\n<b>&\"" + "あ" * 1000,
        }
        r = client.post("/tasks", data=data)
        assert r.status_code == 400
        page = parse(r)
        assert errors(page) == [
            "タイトルを入力してください。",
            "期限は実在する日付を入力してください。",
            "メモは1000文字以内で入力してください。",
        ]
        assert field_values(page) == data
        assert shown_tasks(page) == [("未完了", "前からある", None, None)]
        assert len(tasks.list_all()) == 1

    def test_タイトルだけが長すぎる場合も入力は残る(self, client, tasks):
        data = {"title": " " + "あ" * 101, "due": "2026-12-25", "memo": "メモ"}
        r = client.post("/tasks", data=data)
        assert r.status_code == 400
        page = parse(r)
        assert errors(page) == ["タイトルは100文字以内で入力してください。"]
        assert field_values(page) == data
        assert tasks.list_all() == []

    def test_50万文字を超えるメモでも同じ文言になる(self, client, tasks):
        data = {"title": "牛乳", "due": "", "memo": "あ" * 500_001}
        r = client.post("/tasks", data=data)
        assert r.status_code == 400
        page = parse(r)
        assert errors(page) == ["メモは1000文字以内で入力してください。"]
        assert field_values(page) == data
        assert tasks.list_all() == []


NOT_FOUND = "タスクが見つかりません。すでに削除された可能性があります。"


def press(client, page, button, task=0):
    """画面の task 番目のタスクにあるボタンを押す（フォームの送信先へ POST する）。"""
    form = page.all(cls="task")[task].one("form")
    assert form.attrs["method"] == "post"
    assert form.one("button").text == button
    return client.post(form.attrs["action"])


def assert_moved_to_index(r):
    assert (r.status_code, r.headers["Location"]) == (303, "/")


class TestComplete:
    def test_完了にするボタンと未完了に戻すボタンで状態が変わる(self, client, tasks):
        tasks.add("牛乳を買う", "2026-12-25", "低脂肪")

        r = press(client, parse(client.get("/")), "完了にする")
        assert_moved_to_index(r)
        page = parse(client.get("/"))
        assert shown_tasks(page) == [
            ("完了", "牛乳を買う", "2026-12-25", "低脂肪")
        ]

        r = press(client, page, "未完了に戻す")
        assert_moved_to_index(r)
        assert shown_tasks(parse(client.get("/"))) == [
            ("未完了", "牛乳を買う", "2026-12-25", "低脂肪")
        ]

    def test_押したタスクだけが変わる(self, client, tasks):
        tasks.add("A", None, "")
        tasks.add("B", None, "")
        press(client, parse(client.get("/")), "完了にする", task=1)
        assert [t[:2] for t in shown_tasks(parse(client.get("/")))] == [
            ("未完了", "A"),
            ("完了", "B"),
        ]

    def test_すでにその状態なら何も変えずに一覧へ移動する(self, client, tasks):
        a = tasks.add("A", None, "")
        b = tasks.add("B", None, "")
        c = tasks.add("C", None, "")
        tasks.complete(a)
        tasks.complete(b)
        before = tasks.list_all()
        assert_moved_to_index(client.post(f"/tasks/{a}/complete"))
        assert_moved_to_index(client.post(f"/tasks/{c}/reopen"))
        assert tasks.list_all() == before


class TestDelete:
    QUESTION = "次のタスクを削除しますか？削除すると元に戻せません。"

    def open_confirm(self, client, task=0):
        link = parse(client.get("/")).all(cls="task")[task]
        [url] = [a.attrs["href"] for a in link.all("a") if a.text == "削除"]
        return client.get(url)

    def test_確認画面の内容と_開いただけでは削除されないこと(self, client, tasks):
        tasks.add("<b>牛乳</b>", "2026-12-25", "低脂肪\n2本")
        r = self.open_confirm(client)
        assert r.status_code == 200
        page = parse(r)
        assert page.one("title").text == "タスク管理"
        assert page.one("h1").text == "タスクの削除"
        assert self.QUESTION in page.text
        assert page.one(cls="title").text == "<b>牛乳</b>"
        assert page.one(cls="due").text == "期限：2026-12-25"
        assert page.one(cls="memo").text == "低脂肪\n2本"
        assert page.one("form").one("button").text == "削除する"
        assert page.one("a").text == "取り消す"
        assert page.one("a").attrs["href"] == "/"
        assert len(tasks.list_all()) == 1

    def test_期限とメモがなければ確認画面にその行は出ない(self, client, tasks):
        tasks.add("牛乳", None, "")
        page = parse(self.open_confirm(client))
        assert page.one(cls="title").text == "牛乳"
        assert page.all(cls="due") == page.all(cls="memo") == []

    @pytest.mark.parametrize("completed", [False, True])
    def test_削除するを押すとそのタスクだけが消える(self, client, tasks, completed):
        a = tasks.add("消す", None, "")
        b = tasks.add("残す", None, "")
        if completed:
            tasks.complete(b)
            tasks.complete(a)  # 完了の中で一番上＝全体の1番目になる
        page = parse(self.open_confirm(client))
        assert page.one(cls="title").text == "消す"

        form = page.one("form")
        assert form.attrs["method"] == "post"
        assert_moved_to_index(client.post(form.attrs["action"]))
        assert [t.title for t in tasks.list_all()] == ["残す"]


@pytest.mark.parametrize("missing", [999, 10**30])
@pytest.mark.parametrize(
    "method, action",
    [
        ("POST", "complete"),
        ("POST", "reopen"),
        ("GET", "delete"),
        ("POST", "delete"),
    ],
)
def test_ないタスクへの操作は404で一覧に文言を出す(
    client, tasks, method, action, missing
):
    tasks.add("A", "2026-12-25", "メモ")
    tasks.complete(tasks.add("B", None, ""))
    before = tasks.list_all()

    r = client.open(f"/tasks/{missing}/{action}", method=method)

    assert r.status_code == 404
    page = parse(r)
    assert page.one("h1").text == "タスク管理"
    assert errors(page) == [NOT_FOUND]
    assert [t[1] for t in shown_tasks(page)] == ["A", "B"]
    assert field_values(page) == EMPTY_FIELDS
    assert tasks.list_all() == before


@pytest.mark.parametrize("action", ["complete", "reopen"])
def test_URLを開いただけでは状態は変わらない(client, tasks, action):
    task_id = tasks.add("A", None, "")
    if action == "reopen":
        tasks.complete(task_id)
    before = tasks.list_all()
    assert client.get(f"/tasks/{task_id}/{action}").status_code == 405
    assert tasks.list_all() == before


class TestEdit:
    def open_edit(self, client, task=0):
        node = parse(client.get("/")).all(cls="task")[task]
        [url] = [a.attrs["href"] for a in node.all("a") if a.text == "編集"]
        return client.get(url)

    def save(self, client, page, **changes):
        """編集画面の欄を changes だけ書き換えて「保存」を押す。"""
        form = page.one("form")
        assert form.attrs["method"] == "post"
        data = {**field_values(page), **changes}
        # ブラウザは、メモの改行を CRLF にして送る
        data["memo"] = data["memo"].replace("\n", "\r\n")
        return client.post(form.attrs["action"], data=data)

    def test_今の内容が欄に入っている(self, client, tasks):
        tasks.add('<b>"牛乳"</b>', "2026-12-25", "低脂肪\n2本")
        r = self.open_edit(client)
        assert r.status_code == 200
        page = parse(r)
        assert page.one("title").text == "タスク管理"
        assert page.one("h1").text == "タスクの編集"
        assert field_values(page) == {
            "title": '<b>"牛乳"</b>',
            "due": "2026-12-25",
            "memo": "低脂肪\n2本",
        }
        assert errors(page) == []
        assert page.one("form").one("button").text == "保存"
        assert page.one("a").text == "取り消す"
        assert page.one("a").attrs["href"] == "/"

    def test_入力欄の形は追加と同じ(self, client, tasks):
        tasks.add("牛乳", None, "")
        page = parse(self.open_edit(client))
        assert field_values(page) == {"title": "牛乳", "due": "", "memo": ""}
        assert [label.text.strip() for label in page.all("label")] == [
            "タイトル",
            "期限（任意）",
            "メモ（任意）",
        ]
        due = page.one("input", name="due").attrs
        assert (due["type"], due["max"]) == ("date", "9999-12-31")
        for field in (page.one("input", name="title"), page.one("textarea")):
            assert "required" not in field.attrs
            assert "maxlength" not in field.attrs

    def test_見た目は追加の入力欄と同じ(self, client, tasks):
        def shape(form):
            """入力欄の並びと、見た目に関わる属性。"""
            return [
                (n.tag, *(n.attrs.get(k) for k in ("class", "for", "id", "type", "rows")))
                for n in form.all()
                if n.tag != "a"
            ]

        tasks.add("牛乳", None, "")
        add = parse(client.get("/")).one("form", action="/tasks")
        edit = parse(self.open_edit(client)).one("form")
        assert edit.attrs["class"] == add.attrs["class"] == "task-form"
        assert shape(edit) == shape(add)

        buttons = edit.one(cls="buttons")
        assert [(n.tag, n.text) for n in buttons.all()] == [
            ("button", "保存"),
            ("a", "取り消す"),
        ]

    @pytest.mark.parametrize("memo", ["\n先頭が改行", "\n\n 2つ \n\n", "ふつう"])
    def test_何も変えずに保存すると内容は変わらない(self, client, tasks, memo):
        tasks.add("牛乳", "2026-12-25", memo)
        before = tasks.list_all()
        assert_moved_to_index(self.save(client, parse(self.open_edit(client))))
        assert tasks.list_all() == before

    def test_保存すると変えた内容が表示される(self, client, tasks):
        tasks.add("牛乳", "2026-12-25", "低脂肪")
        tasks.add("ほか", None, "")
        page = parse(self.open_edit(client))
        r = self.save(client, page, title=" 卵 ", due="2026-12-26", memo="10個\n特売")
        assert_moved_to_index(r)
        assert shown_tasks(parse(client.get("/"))) == [
            ("未完了", "卵", "2026-12-26", "10個\n特売"),
            ("未完了", "ほか", None, None),
        ]

    def test_期限とメモを後から付けることも消すこともできる(self, client, tasks):
        tasks.add("牛乳", None, "")
        self.save(client, parse(self.open_edit(client)), due="2026-12-25", memo="メモ")
        assert shown_tasks(parse(client.get("/"))) == [
            ("未完了", "牛乳", "2026-12-25", "メモ")
        ]
        self.save(client, parse(self.open_edit(client)), due="", memo="")
        assert shown_tasks(parse(client.get("/"))) == [("未完了", "牛乳", None, None)]

    def test_期限を変えると新しい期限の位置に並ぶ(self, client, tasks):
        tasks.add("A", "2026-12-01", "")
        tasks.add("B", "2026-12-10", "")
        tasks.add("C", None, "")
        self.save(client, parse(self.open_edit(client, 0)), due="2026-12-20")
        assert [t[1] for t in shown_tasks(parse(client.get("/")))] == ["B", "A", "C"]

    def test_完了したタスクは編集しても完了のまま(self, client, tasks):
        tasks.complete(tasks.add("牛乳", None, ""))
        self.save(client, parse(self.open_edit(client)), title="卵")
        assert shown_tasks(parse(client.get("/"))) == [("完了", "卵", None, None)]

    def test_誤りがあれば文言を出し入力を残して保存しない(self, client, tasks):
        task_id = tasks.add("牛乳", "2026-12-25", "低脂肪")
        before = tasks.list_all()
        data = {"title": " \u3000", "due": "2027-02-29", "memo": "\n" + "あ" * 1000}
        url = f"/tasks/{task_id}/edit"
        r = client.post(url, data=data)
        assert r.status_code == 400
        page = parse(r)
        assert page.one("h1").text == "タスクの編集"
        assert errors(page) == [
            "タイトルを入力してください。",
            "期限は実在する日付を入力してください。",
            "メモは1000文字以内で入力してください。",
        ]
        assert field_values(page) == data
        assert tasks.list_all() == before

        # 直してもう一度「保存」を押すと、同じタスクに保存される
        assert page.one("form").attrs["action"] == url
        assert_moved_to_index(self.save(client, page, title="卵", due="", memo=""))
        assert shown_tasks(parse(client.get("/"))) == [("未完了", "卵", None, None)]

    @pytest.mark.parametrize(
        "method, data",
        [
            ("GET", None),
            ("POST", {"title": "卵", "due": "", "memo": ""}),
            ("POST", {"title": "", "due": "2027-02-29", "memo": "あ" * 1001}),
        ],
        ids=["画面の表示", "正しい入力", "誤りのある入力"],
    )
    def test_ないタスクは404の文言だけを出して作らない(
        self, client, tasks, method, data
    ):
        deleted = tasks.add("消した", None, "")
        tasks.add("A", "2026-12-25", "メモ")
        tasks.delete(deleted)
        before = tasks.list_all()

        r = client.open(f"/tasks/{deleted}/edit", method=method, data=data)

        assert r.status_code == 404
        page = parse(r)
        assert page.one("h1").text == "タスク管理"
        assert errors(page) == [NOT_FOUND]
        assert tasks.list_all() == before


class TestAcceptance:
    """受け入れ確認で追加：受け入れ基準を、画面の操作で直接確かめる。"""

    def post_form(self, client, tasks, kind, data):
        if kind == "追加":
            return client.post("/tasks", data=data)
        task_id = tasks.add("前の内容", None, "")
        return client.post(f"/tasks/{task_id}/edit", data=data)

    def test_期限に今日を登録できる(self, client):
        today = date.today().isoformat()
        assert_moved_to_index(
            client.post("/tasks", data={"title": "今日まで", "due": today})
        )
        assert shown_tasks(parse(client.get("/"))) == [
            ("未完了", "今日まで", today, None)
        ]

    @pytest.mark.parametrize("kind", ["追加", "編集"])
    def test_ちょうど上限の長さなら登録できる(self, client, tasks, kind):
        data = {"title": "あ" * 100, "due": "2028-02-29", "memo": "い" * 1000}
        assert_moved_to_index(self.post_form(client, tasks, kind, data))
        assert shown_tasks(parse(client.get("/"))) == [
            ("未完了", "あ" * 100, "2028-02-29", "い" * 1000)
        ]

    @pytest.mark.parametrize("kind", ["追加", "編集"])
    @pytest.mark.parametrize(
        "name, value, message",
        [
            ("title", "あ" * 101, "タイトルは100文字以内で入力してください。"),
            ("memo", "い" * 1001, "メモは1000文字以内で入力してください。"),
        ],
        ids=["タイトル", "メモ"],
    )
    def test_上限を1文字超えると登録されない(
        self, client, tasks, kind, name, value, message
    ):
        data = {"title": "卵", "due": "", "memo": "", name: value}
        r = self.post_form(client, tasks, kind, data)
        assert r.status_code == 400
        assert errors(parse(r)) == [message]
        expected = [] if kind == "追加" else ["前の内容"]
        assert [t.title for t in tasks.list_all()] == expected

    @pytest.mark.parametrize("action", ["complete", "reopen", "delete"])
    @pytest.mark.parametrize("completed", [False, True])
    def test_別のタブで削除済みのタスクへの操作(
        self, client, tasks, action, completed
    ):
        deleted = tasks.add("消した", None, "")
        tasks.add("A", "2026-12-25", "メモ")
        tasks.complete(tasks.add("B", None, ""))
        if completed:
            tasks.complete(deleted)
        client.post(f"/tasks/{deleted}/delete")
        before = tasks.list_all()
        assert [t.title for t in before] == ["A", "B"]

        r = client.post(f"/tasks/{deleted}/{action}")

        assert r.status_code == 404
        assert errors(parse(r)) == [NOT_FOUND]
        assert tasks.list_all() == before

    @pytest.mark.parametrize("action", ["edit", "delete"])
    def test_取り消すを押すと何も変わらない(self, client, tasks, action):
        task_id = tasks.add("A", "2026-12-25", "メモ")
        tasks.complete(tasks.add("B", None, ""))
        before = tasks.list_all()
        shown = client.get("/").text

        cancel = parse(client.get(f"/tasks/{task_id}/{action}")).one("a")
        assert cancel.text == "取り消す"
        assert client.get(cancel.attrs["href"]).text == shown
        assert tasks.list_all() == before

    def test_編集しても追加した順は変わらない(self, client, tasks):
        a = tasks.add("A", "2026-12-25", "")
        tasks.add("B", "2026-12-25", "")
        tasks.add("C", "2026-12-25", "")
        for due in ("2027-01-01", "2026-12-25"):
            client.post(f"/tasks/{a}/edit", data={"title": "A2", "due": due})
        assert [t[1] for t in shown_tasks(parse(client.get("/")))] == ["A2", "B", "C"]
