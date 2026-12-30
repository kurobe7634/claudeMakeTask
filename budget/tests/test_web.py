import datetime
import re
import subprocess
import sys
from html.parser import HTMLParser
from importlib.resources import files

import pytest

from budget import store, web
from budget.store import StorageError, Store

FORBIDDEN = "この操作は許可されていません。"
TODAY = datetime.date(2026, 12, 27)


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


@pytest.fixture
def records(data_dir):
    s = Store(store.data_file())
    s.prepare()
    return s


@pytest.fixture
def client(records):
    """本物のアプリに、エラーを起こすためのテスト用のURLを足したもの。"""
    app = web.create_app(records, lambda: TODAY)

    def storage():
        raise StorageError(records.path)

    def boom():
        raise RuntimeError("くわしい内容")

    app.add_url_rule("/test/ok", "ok", lambda: "通過", methods=["GET", "POST"])
    app.add_url_rule("/test/storage", "storage", storage)
    app.add_url_rule("/test/boom", "boom", boom)
    return app.test_client()


class TestHost:
    @pytest.mark.parametrize(
        "host",
        ["127.0.0.1", "127.0.0.1:8766", "localhost", "localhost:9999", "LOCALHOST:1"],
    )
    def test_自分のPCの名前ならポートが何でも通る(self, client, host):
        r = client.get("/test/ok", headers={"Host": host})
        assert (r.status_code, r.text) == (200, "通過")

    @pytest.mark.parametrize(
        "host",
        [
            "example.com",
            "example.com:8766",
            "127.0.0.1.example.com",
            "localhost.example.com:8766",
            "example.com@localhost",
            "192.168.0.10:8766",
            "",
        ],
    )
    @pytest.mark.parametrize("path", ["/test/ok", "/static/style.css", "/nothing"])
    def test_それ以外は403(self, client, host, path):
        r = client.get(path, headers={"Host": host})
        assert r.status_code == 403
        assert FORBIDDEN in r.text


class TestOrigin:
    HOST = "127.0.0.1:8766"

    def post(self, client, **headers):
        return client.post("/test/ok", headers={"Host": self.HOST, **headers})

    def test_Originがなければ通る(self, client):
        assert self.post(client).status_code == 200

    def test_Hostと一致すれば通る(self, client):
        assert self.post(client, Origin="http://127.0.0.1:8766").status_code == 200

    @pytest.mark.parametrize(
        "origin",
        [
            "http://example.com",
            "http://127.0.0.1:9999",
            "http://localhost:8766",
            "https://127.0.0.1:8766",
            "null",
            "",
        ],
    )
    def test_一致しなければ403(self, client, origin):
        r = self.post(client, Origin=origin)
        assert r.status_code == 403
        assert FORBIDDEN in r.text


@pytest.mark.parametrize(
    ("path", "host", "status"),
    [
        ("/test/ok", "localhost", 200),
        ("/static/style.css", "localhost", 200),
        ("/test/ok", "example.com", 403),
        ("/nothing", "localhost", 404),
        ("/test/storage", "localhost", 500),
        ("/test/boom", "localhost", 500),
    ],
)
def test_すべての応答で埋め込みを断る(client, path, host, status):
    r = client.get(path, headers={"Host": host})
    assert r.status_code == status
    assert r.headers.getlist("X-Frame-Options") == ["DENY"]


class TestErrorPage:
    def assert_page(self, r, status, message):
        assert r.status_code == status
        page = parse(r)
        assert page.one("title").text == "家計簿"
        assert page.one("h1").text == "エラー"
        assert page.one("p", "error").text == message
        assert page.one("a", href="/").text == "一覧へ戻る"

    def test_許可されていない操作(self, client):
        r = client.get("/test/ok", headers={"Host": "example.com"})
        self.assert_page(r, 403, FORBIDDEN)

    def test_ないURL(self, client):
        self.assert_page(client.get("/nothing"), 404, "ページが見つかりません。")

    def test_違うメソッド(self, client):
        self.assert_page(client.put("/test/ok"), 405, "この操作はできません。")

    def test_データを読み書きできない(self, client, records):
        self.assert_page(
            client.get("/test/storage"),
            500,
            f"データを読み書きできません。（ファイル：{records.path}）",
        )

    def test_想定していないエラー(self, client):
        r = client.get("/test/boom")
        self.assert_page(r, 500, "エラーが発生しました。")
        assert "くわしい内容" not in r.text

    def test_想定していないエラーの詳しい内容は標準エラー出力に出る(self):
        # pytest がログを横取りするため、別のプロセスで確かめる
        code = """
import datetime
from budget import store, web
s = store.Store(store.data_file())
s.prepare()
app = web.create_app(s, datetime.date.today)
@app.get("/boom")
def boom():
    raise RuntimeError("details-here")
assert app.test_client().get("/boom").status_code == 500
"""
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True
        )
        assert result.returncode == 0, result.stderr
        assert "RuntimeError: details-here" in result.stderr
        assert "Traceback" in result.stderr
        assert result.stdout == ""


NOT_FOUND = "ページが見つかりません。"
SALARY = ("income", "2026-12-25", 250000, "給与", "")
FOOD = ("expense", "2026-12-26", 1980, "食費", "スーパー")


def css_rules():
    """style.css を {セレクタ: {名前: 値}} にする。"""
    text = files("budget").joinpath("static/style.css").read_text(encoding="utf-8")
    rules = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
        for selector in selectors.split(","):
            rule = rules.setdefault(selector.strip(), {})
            for line in body.split(";"):
                if line.strip():
                    name, value = line.split(":", 1)
                    rule[name.strip()] = value.strip()
    return rules


def shown_records(page):
    """一覧の表の各行を、左の5つのマスの文字で返す。"""
    return [
        tuple(cell.text for cell in row.all("td")[:5])
        for row in page.all("tr", "record")
    ]


def totals(page):
    return [" ".join(n.text.split()) for n in page.one("p", "totals").all("span")]


def shown_month(page):
    return page.one(cls="current-month").text


def month_links(page):
    """「前の月」「次の月」の行き先。リンクでなければ None。"""
    nodes = page.one("nav").all()
    found = {n.text: n for n in nodes if n.text in ("前の月", "次の月")}
    assert list(found) == ["前の月", "次の月"]
    return tuple(
        n.attrs["href"] if n.tag == "a" else None for n in found.values()
    )


def get_page(client, path="/"):
    r = client.get(path)
    assert r.status_code == 200
    return parse(r)


class TestCurrentMonth:
    @pytest.mark.parametrize(
        ("utc", "expected"),
        [
            ((2026, 12, 31, 14, 59, 59), "2026年12月"),
            ((2026, 12, 31, 15, 0, 0), "2027年1月"),
        ],
    )
    def test_日本時間で決める(self, records, utc, expected):
        now = datetime.datetime(*utc, tzinfo=datetime.timezone.utc)
        app = web.create_app(records, lambda: web.today_in_japan(now))
        assert shown_month(get_page(app.test_client())) == expected

    def test_時刻を渡さなければ今の日本の日付になる(self):
        def japan():
            now = datetime.datetime.now(datetime.timezone.utc)
            return (now + datetime.timedelta(hours=9)).date()

        before, today, after = japan(), web.today_in_japan(), japan()
        assert before <= today <= after

    @pytest.mark.parametrize(
        ("today", "expected"),
        [
            (datetime.date(1999, 12, 31), "2000年1月"),
            (datetime.date(2100, 1, 1), "2099年12月"),
        ],
    )
    def test_今日が範囲の外なら端の月(self, records, today, expected):
        app = web.create_app(records, lambda: today)
        assert shown_month(get_page(app.test_client())) == expected

    def test_今月の記録が表示される(self, client, records):
        records.add(*FOOD)
        records.add("expense", "2026-11-30", 5, "食費", "先月")
        page = get_page(client)
        assert shown_month(page) == "2026年12月"
        assert [r[4] for r in shown_records(page)] == ["スーパー"]


class TestMonthMove:
    @pytest.mark.parametrize(
        ("month", "shown", "previous", "following"),
        [
            ("2026-06", "2026年6月", "/?month=2026-05", "/?month=2026-07"),
            ("2026-12", "2026年12月", "/?month=2026-11", "/?month=2027-01"),
            ("2027-01", "2027年1月", "/?month=2026-12", "/?month=2027-02"),
            ("2000-01", "2000年1月", None, "/?month=2000-02"),
            ("2099-12", "2099年12月", "/?month=2099-11", None),
        ],
    )
    def test_前後の月へのリンク(self, client, month, shown, previous, following):
        page = get_page(client, f"/?month={month}")
        assert shown_month(page) == shown
        assert month_links(page) == (previous, following)

    @pytest.mark.parametrize("month", ["2000-01", "2099-12"])
    def test_リンクでないほうは灰色(self, client, month):
        disabled = get_page(client, f"/?month={month}").one("nav").one("span", "disabled")
        assert disabled.text in ("前の月", "次の月")
        assert css_rules()[".disabled"]["color"] == "#666"

    @pytest.mark.parametrize(
        "month",
        ["1999-12", "2100-01", "2026-13", "2026-00", "2026-1", "abc", "",
         "2026-12-01", "２０２６-１２", "2026-12%0A"],
    )
    def test_正しくない月は404(self, client, month):
        r = client.get(f"/?month={month}")
        assert r.status_code == 404
        assert parse(r).one("p", "error").text == NOT_FOUND


class TestList:
    def test_見出しと同じ順で1行に1件ずつ表示する(self, client, records):
        records.add(*SALARY)
        records.add(*FOOD)
        page = get_page(client)
        assert page.one("h1").text == "家計簿"
        headings = [th.text for th in page.one("table").all("th")]
        assert headings[:5] == ["日付", "区分", "カテゴリ", "金額", "メモ"]
        assert shown_records(page) == [
            ("2026-12-26", "支出", "食費", "1,980円", "スーパー"),
            ("2026-12-25", "収入", "給与", "250,000円", ""),
        ]
        assert "この月の記録はありません。" not in page.text

    def test_同じ日付では後に登録したものが上(self, client, records):
        for memo in ("先", "後"):
            records.add("expense", "2026-12-26", 1, "食費", memo)
        assert [r[4] for r in shown_records(get_page(client))] == ["後", "先"]

    def test_メモの記号は文字として表示する(self, client, records):
        memo = "<b>太字</b> & \"引用\" '&lt;'"
        records.add("expense", "2026-12-26", 1, "食費", memo)
        page = get_page(client)
        assert shown_records(page)[0][4] == memo
        assert page.all("b") == []

    def test_メモの続いた空白はHTMLにそのまま残る(self, client, records):
        records.add("expense", "2026-12-26", 1, "食費", "A   B　　C")
        assert shown_records(get_page(client))[0][4] == "A   B　　C"

    def test_合計と差額(self, client, records):
        records.add(*SALARY)
        records.add(*FOOD)
        assert totals(get_page(client)) == [
            "収入合計 250,000円", "支出合計 1,980円", "差額 248,020円",
        ]

    def test_支出が多ければ差額はマイナス(self, client, records):
        records.add("income", "2026-12-01", 1000, "その他", "")
        records.add("expense", "2026-12-01", 6000, "食費", "")
        assert totals(get_page(client)) == [
            "収入合計 1,000円", "支出合計 6,000円", "差額 -5,000円",
        ]

    def test_記録がない月(self, client, records):
        records.add(*FOOD)
        page = get_page(client, "/?month=2026-11")
        assert "この月の記録はありません。" in page.text
        assert page.all("table") == []
        assert totals(page) == ["収入合計 0円", "支出合計 0円", "差額 0円"]

    def test_上から月の移動_合計_一覧の順に並ぶ(self, client, records):
        records.add(*FOOD)
        text = get_page(client).text
        places = [text.index(w) for w in ("前の月", "2026年12月", "次の月", "収入合計", "2026-12-26", "スーパー")]
        assert places == sorted(places)

    def test_起動後に読めなくなると500(self, client, records):
        records.path.unlink()
        r = client.get("/")
        assert r.status_code == 500
        assert f"（ファイル：{records.path}）" in r.text


class TestStyle:
    def test_幅と表と文字の指定がある(self):
        css = css_rules()
        assert css["body"]["max-width"] == "960px"
        assert css["body"]["margin"] == "0 auto"
        assert css["body"]["padding"] == "0 16px"
        assert css["table"]["border-collapse"] == "collapse"
        for cell in ("th", "td"):
            assert css[cell]["border"].startswith("1px solid")
        assert css["th"]["background"] == "#1a5fb4"
        assert css["th"]["color"] == "#fff"
        assert css[".income"]["color"] == "#1a5fb4"
        assert css[".expense"]["color"] == "#c00"
        assert css[".amount"]["text-align"] == "right"
        assert css["td"]["white-space"] == "nowrap"
        assert css[".memo"]["white-space"] == "pre-wrap"
        assert css[".memo"]["overflow-wrap"] == "anywhere"

    def test_一覧のマスに指定が使われる(self, client, records):
        records.add(*SALARY)
        records.add(*FOOD)
        food, salary = get_page(client).all("tr", "record")
        assert salary.one("td", "income").text == "収入"
        assert food.one("td", "expense").text == "支出"
        assert food.one("td", "amount").text == "1,980円"
        assert food.one("td", "memo").text == "スーパー"


FORM = {
    "kind": "expense",
    "date": "2026-12-26",
    "amount": "1980",
    "category": "食費",
    "memo": "スーパー",
    "month": "2026-12",
}
EXPENSE_CATEGORIES = [
    "食費", "日用品", "住居費", "水道光熱費", "通信費",
    "交通費", "医療費", "交際費", "娯楽費", "その他",
]
INCOME_CATEGORIES = ["給与", "賞与", "その他"]


def post(client, **changes):
    """正しい入力の一部だけを変えて登録する。"""
    return client.post("/records", data=FORM | changes)


def errors(page):
    return [p.text for p in page.all("p", "error")]


def field_values(page):
    """入力欄に、HTMLで指定された値。選ばれていなければ None。"""
    form = page.one("form", action="/records")
    kinds = [n.attrs["value"] for n in form.all("input", name="kind") if "checked" in n.attrs]
    chosen = [
        (group.attrs["label"], option.attrs["value"])
        for group in form.one("select", name="category").all("optgroup")
        for option in group.all("option")
        if "selected" in option.attrs
    ]
    assert len(kinds) <= 1 and len(chosen) <= 1
    return {
        "kind": kinds[0] if kinds else None,
        "category": chosen[0] if chosen else None,
        **{n: form.one("input", name=n).attrs["value"] for n in ("date", "amount", "memo")},
    }


INITIAL = {
    "kind": "expense", "date": "2026-12-27", "amount": "", "category": None, "memo": "",
}


class TestForm:
    @pytest.mark.parametrize("path", ["/", "/?month=2020-01"])
    def test_最初の値(self, client, path):
        page = get_page(client, path)
        assert field_values(page) == INITIAL
        first = page.one("select", name="category").all("option")[0]
        assert (first.attrs["value"], first.text) == ("", "選んでください")

    def test_カテゴリは区分ごとに分かれて要件の順に並ぶ(self, client):
        groups = get_page(client).one("select", name="category").all("optgroup")
        assert [
            (g.attrs["label"], [o.text for o in g.all("option")]) for g in groups
        ] == [("支出", EXPENSE_CATEGORIES), ("収入", INCOME_CATEGORIES)]
        for option in [o for g in groups for o in g.all("option")]:
            assert option.attrs["value"] == option.text

    def test_区分は支出と収入の順(self, client):
        page = get_page(client)
        assert [
            (label.one("input").attrs["value"], label.text.strip())
            for label in page.all("label")
            if label.all("input", type="radio")
        ] == [("expense", "支出"), ("income", "収入")]

    def test_入力欄の作り(self, client):
        form = get_page(client).one("form", action="/records")
        assert form.attrs["method"] == "post"
        assert "novalidate" in form.attrs
        date = form.one("input", name="date").attrs
        assert (date["type"], date["min"], date["max"]) == (
            "date", "2000-01-01", "2099-12-31",
        )
        amount = form.one("input", name="amount").attrs
        assert (amount["type"], amount["inputmode"]) == ("text", "numeric")
        assert form.one("input", name="memo").attrs["type"] == "text"
        for field in form.all("input") + form.all("select"):
            assert "required" not in field.attrs
            assert "maxlength" not in field.attrs
        assert form.one("button").text == "登録"

    def test_項目の名前が入力欄に対応する(self, client):
        form = get_page(client).one("form", action="/records")
        names = {
            label.text: label.attrs["for"]
            for label in form.all("label") if "for" in label.attrs
        }
        assert list(names) == ["日付", "金額（円）", "カテゴリ", "メモ（任意）"]
        found = [form.one(id=i).attrs["name"] for i in names.values()]
        assert found == ["date", "amount", "category", "memo"]

    def test_上からエラー_入力欄_月の移動の順に並ぶ(self, client):
        page = parse(post(client, amount=""))
        order = [
            n for n in page.one("body").all()
            if n.tag in ("h1", "form", "nav") or n.attrs.get("class") == "error"
        ]
        assert [n.tag for n in order] == ["h1", "p", "form", "nav"]

    def test_見た目の指定がある(self):
        css = css_rules()
        assert css[".record-form"]["border"].startswith("1px solid")
        assert css[".record-form"]["display"] == "grid"
        assert css[".record-form .wide"]["width"] == "100%"
        button = css[".record-form button"]
        assert button["background"] == "#1a5fb4"
        assert button["color"] == "#fff"
        assert button["padding"] == "8px 32px"
        assert css[".error"]["color"] == "#c00"

    def test_見た目の指定が使われる(self, client):
        form = get_page(client).one("form", "record-form")
        assert "wide" in form.one("input", name="memo").attrs["class"]


class TestAdd:
    def test_登録すると記録の月へ移動し一覧と合計に入る(self, client):
        r = post(client, date="2025-03-31", month="2026-12")
        assert r.status_code == 303
        assert r.headers["Location"] == "/?month=2025-03"
        page = get_page(client, r.headers["Location"])
        assert shown_records(page) == [
            ("2025-03-31", "支出", "食費", "1,980円", "スーパー"),
        ]
        assert totals(page)[1] == "支出合計 1,980円"
        assert errors(page) == []
        assert field_values(page) == INITIAL

    def test_収入を登録できる(self, client):
        r = post(client, kind="income", category="給与", amount="0250000", memo="")
        assert r.status_code == 303
        page = get_page(client, r.headers["Location"])
        assert shown_records(page) == [
            ("2026-12-26", "収入", "給与", "250,000円", ""),
        ]

    def test_メモは前後の空白を取り除いて保存する(self, client, records):
        assert post(client, memo=" 　A  B　 ").status_code == 303
        assert records.month(2026, 12).records[0].memo == "A  B"

    def test_ほかのサイトからは登録できない(self, client, records):
        r = client.post("/records", data=FORM, headers={"Origin": "http://example.com"})
        assert r.status_code == 403
        assert records.month(2026, 12).records == []


class TestAddErrors:
    def test_誤りのあるすべての項目の文言が出て記録は増えない(self, client, records):
        records.add("expense", "2026-06-01", 5, "食費", "六月")
        r = client.post("/records", data={"month": "2026-06"})
        assert r.status_code == 400
        page = parse(r)
        assert errors(page) == [
            "区分を選んでください。",
            "日付を入力してください。",
            "金額を入力してください。",
            "カテゴリを選んでください。",
        ]
        assert shown_month(page) == "2026年6月"
        assert [x[4] for x in shown_records(page)] == ["六月"]
        assert len(rows_of(records)) == 1

    def test_日付が範囲の外で金額が空なら両方の文言が出る(self, client):
        page = parse(post(client, date="1999-12-31", amount=""))
        assert errors(page) == [
            "日付は2000-01-01から2099-12-31までで入力してください。",
            "金額を入力してください。",
        ]
        assert field_values(page)["date"] == "1999-12-31"

    @pytest.mark.parametrize("month", ["", "2026-13", "1999-12", "abc"])
    def test_月が正しくなければ今月になる(self, client, month):
        r = post(client, amount="", month=month)
        assert r.status_code == 400
        assert shown_month(parse(r)) == "2026年12月"

    def test_エラーの画面からもう一度送っても同じ月になる(self, client):
        page = parse(post(client, amount="", month="2020-01"))
        hidden = page.one("form", action="/records").one("input", name="month")
        assert (hidden.attrs["type"], hidden.attrs["value"]) == ("hidden", "2020-01")

    def test_入力した値が整える前のまま残る(self, client):
        memo = ' 　"あ" <b> ' + "x" * 101
        page = parse(
            post(client, kind="income", category="賞与", date="2026-01-02",
                 amount="１,０００", memo=memo)
        )
        assert field_values(page) == {
            "kind": "income", "category": ("収入", "賞与"), "date": "2026-01-02",
            "amount": "１,０００", "memo": memo,
        }

    @pytest.mark.parametrize(
        ("kind", "chosen"),
        [("expense", ("支出", "その他")), ("income", ("収入", "その他")),
         ("", None), ("abc", None)],
    )
    def test_その他は選んだ区分の側だけが選ばれる(self, client, kind, chosen):
        page = parse(post(client, kind=kind, category="その他", amount=""))
        assert field_values(page)["category"] == chosen
        assert field_values(page)["kind"] == (kind if chosen else None)

    def test_区分に合わないカテゴリは登録できず未選択になる(self, client, records):
        r = post(client, category="給与")
        assert r.status_code == 400
        assert errors(parse(r)) == ["カテゴリは区分に合うものを選んでください。"]
        assert field_values(parse(r))["category"] is None
        assert rows_of(records) == []

    def test_50万文字を超えるメモでも文言が出る(self, client):
        r = post(client, memo="あ" * 500_001)
        assert r.status_code == 400
        assert errors(parse(r)) == ["メモは100文字以内で入力してください。"]


def rows_of(records):
    with records.connect() as conn:
        return conn.execute("SELECT * FROM records").fetchall()


class TestFormScript:
    @pytest.mark.parametrize("kind", ["正常な画面", "エラーの画面"])
    def test_一覧画面がform_jsを読み込む(self, client, kind):
        page = get_page(client) if kind == "正常な画面" else parse(post(client, amount=""))
        script = page.one("script").attrs
        assert script["src"] == "/static/form.js"
        # 入力欄ができてから動かす
        assert "defer" in script
        r = client.get(script["src"])
        assert r.status_code == 200
        assert "javascript" in r.headers["Content-Type"]

    def test_ブラウザに前の入力を戻させない(self, client):
        form = get_page(client).one("form", action="/records")
        assert form.attrs["autocomplete"] == "off"

    def test_カテゴリのまとまりから区分が分かる(self, client):
        page = get_page(client)
        assert [
            (g.attrs["data-kind"], g.attrs["label"]) for g in page.all("optgroup")
        ] == [("expense", "支出"), ("income", "収入")]


def test_ほかのサイトから読み込むファイルがない(client, records):
    records.add(*FOOD)
    pages = [
        client.get("/"), post(client, amount=""), client.get("/nothing"),
        client.get("/records/1/delete"), client.get("/opening-balance"),
    ]
    assert [r.status_code for r in pages] == [200, 400, 404, 200, 200]
    links = [
        n.attrs[name]
        for r in pages for n in parse(r).all()
        for name in ("src", "href", "action") if name in n.attrs
    ]
    assert links
    for link in links:
        assert re.match(r"/(?!/)", link), link
    for name in ("style.css", "form.js"):
        text = client.get(f"/static/{name}").text
        assert not re.search(r"//\w|url\(|@import|\bimport\b|fetch", text), name


RECORD_NOT_FOUND = "記録が見つかりません。すでに削除された可能性があります。"


class TestDeleteColumn:
    def test_各行に確認画面へのリンクがある(self, client, records):
        salary, food = records.add(*SALARY), records.add(*FOOD)
        page = get_page(client)
        assert [th.text for th in page.all("th")] == [
            "日付", "区分", "カテゴリ", "金額", "メモ", "削除",
        ]
        links = [
            (row.all("td")[5].one("a").text, row.all("td")[5].one("a").attrs["href"])
            for row in page.all("tr", "record")
        ]
        assert links == [
            ("削除", f"/records/{food}/delete"), ("削除", f"/records/{salary}/delete"),
        ]

    def test_ボタンの形と赤い文字の指定がある(self, client, records):
        records.add(*FOOD)
        link = css_rules()["td.delete a"]
        assert link["border"].startswith("1px solid")
        assert link["text-decoration"] == "none"
        assert link["color"] == "#c00"
        assert get_page(client).one("td", "delete").one("a").text == "削除"


class TestDeletePage:
    def lines(self, page):
        return [p.text for p in page.all("p")]

    def test_記録の内容が表示される(self, client, records):
        record_id = records.add(*FOOD)
        page = get_page(client, f"/records/{record_id}/delete")
        assert page.one("title").text == "家計簿"
        assert page.one("h1").text == "記録の削除"
        assert self.lines(page) == [
            "次の記録を削除しますか？削除すると元に戻せません。",
            "日付：2026-12-26",
            "区分：支出",
            "カテゴリ：食費",
            "金額：1,980円",
            "メモ：スーパー",
        ]

    def test_メモがなければ行を出さない(self, client, records):
        page = get_page(client, f"/records/{records.add(*SALARY)}/delete")
        assert self.lines(page)[-1] == "金額：250,000円"
        assert "メモ" not in page.text

    def test_削除するボタンと取り消すリンクがある(self, client, records):
        record_id = records.add("expense", "2025-03-31", 1, "食費", "")
        page = get_page(client, f"/records/{record_id}/delete")
        form = page.one("form")
        assert form.attrs["method"] == "post"
        assert form.attrs["action"] == f"/records/{record_id}/delete"
        assert form.one("button").text == "削除する"
        assert page.one("a").text == "取り消す"
        assert page.one("a").attrs["href"] == "/?month=2025-03"

    def test_メモは入力したとおりに見せる(self, client, records):
        memo = "A   B　　<b>C</b>"
        record_id = records.add("expense", "2026-12-26", 1, "食費", memo)
        page = get_page(client, f"/records/{record_id}/delete")
        # .memo の指定（pre-wrap と折り返し）は TestStyle で確かめている
        assert page.one(cls="memo").text == memo

    def test_開いただけでは削除されない(self, client, records):
        record_id = records.add(*FOOD)
        get_page(client, f"/records/{record_id}/delete")
        assert len(rows_of(records)) == 1


class TestDelete:
    def test_その記録だけが消え記録の月へ移動し合計も変わる(self, client, records):
        first = records.add("expense", "2025-03-31", 300, "食費", "消す")
        records.add("expense", "2025-03-30", 200, "食費", "残す")
        r = client.post(f"/records/{first}/delete")
        assert r.status_code == 303
        assert r.headers["Location"] == "/?month=2025-03"
        page = get_page(client, r.headers["Location"])
        assert [x[4] for x in shown_records(page)] == ["残す"]
        assert totals(page) == ["収入合計 0円", "支出合計 200円", "差額 -200円"]

    def test_ほかのサイトからは削除できない(self, client, records):
        record_id = records.add(*FOOD)
        r = client.post(
            f"/records/{record_id}/delete", headers={"Origin": "http://example.com"}
        )
        assert r.status_code == 403
        assert len(rows_of(records)) == 1

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize("record_id", ["0", "2", str(2**63), "9" * 5000])
    def test_ない記録は今月の一覧にエラーを出す(self, client, records, method, record_id):
        records.add(*FOOD)
        r = getattr(client, method)(f"/records/{record_id}/delete")
        assert r.status_code == 404
        page = parse(r)
        assert errors(page) == [RECORD_NOT_FOUND]
        assert shown_month(page) == "2026年12月"
        assert field_values(page) == INITIAL
        assert len(shown_records(page)) == 1

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize("record_id", ["abc", "-1", "1.0", "１", "1a", "%201"])
    def test_番号が半角数字でなければURLがない(self, client, records, method, record_id):
        records.add(*FOOD)
        r = getattr(client, method)(f"/records/{record_id}/delete")
        assert r.status_code == 404
        assert parse(r).one("p", "error").text == NOT_FOUND
        assert parse(r).one("h1").text == "エラー"
        assert len(rows_of(records)) == 1


class TestAcceptance:
    """受け入れ確認で追加。画面から送ったときに、保存されるかどうかまで確かめる。"""

    @pytest.mark.parametrize(
        "changes",
        [
            {"amount": "1"},
            {"amount": "99999999"},
            {"date": "2000-01-01"},
            {"date": "2099-12-31"},
            {"memo": "あ" * 100},
        ],
        ids=["1円", "99,999,999円", "最初の日", "最後の日", "メモ100文字"],
    )
    def test_境目の内側は登録できる(self, client, records, changes):
        r = post(client, **changes)
        assert r.status_code == 303
        expected = FORM | changes
        page = get_page(client, r.headers["Location"])
        assert shown_records(page) == [
            (expected["date"], "支出", "食費", f"{int(expected['amount']):,}円",
             expected["memo"]),
        ]
        assert len(rows_of(records)) == 1

    @pytest.mark.parametrize(
        ("changes", "message"),
        [
            ({"kind": ""}, "区分を選んでください。"),
            ({"date": ""}, "日付を入力してください。"),
            ({"amount": ""}, "金額を入力してください。"),
            ({"category": ""}, "カテゴリを選んでください。"),
            ({"amount": "0"}, "金額は1円から99,999,999円までで入力してください。"),
            ({"amount": "100000000"}, "金額は1円から99,999,999円までで入力してください。"),
            ({"amount": "-5"}, "金額は半角数字だけで入力してください。"),
            ({"amount": "1.5"}, "金額は半角数字だけで入力してください。"),
            ({"amount": "1,000"}, "金額は半角数字だけで入力してください。"),
            ({"amount": "１００"}, "金額は半角数字だけで入力してください。"),
            ({"amount": "abc"}, "金額は半角数字だけで入力してください。"),
            ({"date": "1999-12-31"}, "日付は2000-01-01から2099-12-31までで入力してください。"),
            ({"date": "2100-01-01"}, "日付は2000-01-01から2099-12-31までで入力してください。"),
            ({"date": "2026-02-30"}, "日付は実在する日付を入力してください。"),
            ({"memo": "あ" * 101}, "メモは100文字以内で入力してください。"),
            ({"memo": "a\r\nb"}, "メモに改行は入れられません。"),
        ],
    )
    def test_誤りがあれば文言が出て登録されない(self, client, records, changes, message):
        r = post(client, **changes)
        assert r.status_code == 400
        assert errors(parse(r)) == [message]
        assert rows_of(records) == []


def shown_balance(page):
    """「現在の残高」の行にある金額。"""
    row = page.one("p", "balance")
    amount = row.one("strong").text
    assert " ".join(row.text.split()).startswith(f"現在の残高 {amount}")
    return amount


class TestBalanceRow:
    def test_見出しのすぐ下にありエラーはその下に出る(self, client):
        page = parse(post(client, amount=""))
        blocks = [
            n for n in page.one("body").all() if n.tag in ("h1", "p", "form", "nav")
        ]
        assert [n.attrs.get("class", n.tag) for n in blocks[:4]] == [
            "h1", "balance", "error", "record-form",
        ]
        assert blocks[0].text == "家計簿"

    def test_どの月を表示しても同じでほかの月の記録も入る(self, client, records):
        records.set_opening_balance(100_000)
        records.add("income", "2020-01-31", 5_000, "給与", "")
        records.add("expense", "2026-11-30", 2_000, "食費", "")
        records.add(*FOOD)
        for path in ("/", "/?month=2000-01", "/?month=2026-11", "/?month=2099-12"):
            assert shown_balance(get_page(client, path)) == "101,020円"

    @pytest.mark.parametrize(
        ("utc", "expected"),
        [
            ((2026, 12, 27, 14, 59, 59), "10円"),
            ((2026, 12, 27, 15, 0, 0), "210円"),
        ],
    )
    def test_日本時間の日付が変わると明日の記録が入る(self, records, utc, expected):
        records.add("income", "2026-12-27", 10, "給与", "")
        records.add("income", "2026-12-28", 200, "給与", "")
        now = datetime.datetime(*utc, tzinfo=datetime.timezone.utc)
        app = web.create_app(records, lambda: web.today_in_japan(now))
        assert shown_balance(get_page(app.test_client())) == expected

    @pytest.mark.parametrize(
        ("date", "after"),
        [("2025-03-31", "3,020円"), ("2026-12-27", "3,020円"), ("2026-12-28", "5,000円")],
        ids=["過去", "今日", "明日"],
    )
    def test_登録と削除の直後に変わるのは今日以前の記録だけ(
        self, client, records, date, after
    ):
        records.set_opening_balance(5_000)
        r = post(client, date=date)
        assert shown_balance(get_page(client, r.headers["Location"])) == after
        r = client.post("/records/1/delete")
        assert shown_balance(get_page(client, r.headers["Location"])) == "5,000円"

    def test_マイナスの形(self, client, records):
        records.add("expense", "2026-12-01", 5_000, "食費", "")
        assert shown_balance(get_page(client)) == "-5,000円"

    def test_記録も設定もなければ0円(self, client):
        assert shown_balance(get_page(client)) == "0円"

    def test_入力の誤りと記録がないときの画面にも出る(self, client, records):
        records.set_opening_balance(1_000)
        for r, status in (
            (post(client, amount=""), 400),
            (client.get("/records/9/delete"), 404),
            (client.post("/records/9/delete"), 404),
        ):
            assert r.status_code == status
            assert shown_balance(parse(r)) == "1,000円"

    def test_金額を大きな太字にする指定がある(self):
        rule = css_rules()[".balance strong"]
        assert (rule["font-size"], rule["font-weight"]) == ("1.5em", "bold")


def save_opening_balance(client, amount, **headers):
    return client.post("/opening-balance", data={"amount": amount}, headers=headers)


class TestOpeningBalancePage:
    PATH = "/opening-balance"

    def test_一覧画面の残高の横にリンクがある(self, client):
        link = get_page(client).one("p", "balance").one("a")
        assert (link.text, link.attrs["href"]) == ("最初の金額を設定", self.PATH)

    def test_画面の内容(self, client):
        page = get_page(client, self.PATH)
        assert page.one("title").text == "家計簿"
        assert page.one("h1").text == "最初の金額の設定"
        assert page.one("p").text == (
            "家計簿を付け始める前に持っていたお金の合計を入力してください。"
        )
        form = page.one("form")
        assert (form.attrs["action"], form.attrs["method"]) == (self.PATH, "post")
        assert form.one("button").text == "保存"
        assert form.one("a", href="/").text == "取り消す"
        assert form.one("input").attrs["value"] == "0"

    def test_入力欄の作りと見た目(self, client):
        form = get_page(client, self.PATH).one("form", "record-form")
        assert form.attrs["autocomplete"] == "off"
        field = form.one("input", name="amount")
        assert (field.attrs["type"], field.attrs["inputmode"]) == ("text", "numeric")
        assert not {"required", "maxlength"} & set(field.attrs)
        assert form.one("label").text == "最初の金額（円）"
        assert form.one("label").attrs["for"] == field.attrs["id"]
        assert form.one("div", "buttons").one("button")

    def test_今の設定がカンマなしで入り開いただけでは変わらない(self, client, records):
        records.set_opening_balance(1_234_567)
        page = get_page(client, self.PATH)
        assert page.one("input").attrs["value"] == "1234567"
        assert records.opening_balance() == 1_234_567

    def test_保存すると今月の一覧へ移動し残高が変わる(self, client, records):
        records.add(*FOOD)
        for amount, shown in (
            ("100000", "98,020円"),
            ("0", "-1,980円"),
            ("999999999", "999,998,019円"),
            ("0500", "-1,480円"),
        ):
            r = save_opening_balance(client, amount)
            assert (r.status_code, r.headers["Location"]) == (303, "/")
            assert shown_balance(get_page(client)) == shown
        assert records.opening_balance() == 500

    @pytest.mark.parametrize(
        ("amount", "message"),
        [
            ("", "最初の金額を入力してください。"),
            (" 1,000", "最初の金額は半角数字だけで入力してください。"),
            ("-5", "最初の金額は半角数字だけで入力してください。"),
            ("1.5", "最初の金額は半角数字だけで入力してください。"),
            ("1,000", "最初の金額は半角数字だけで入力してください。"),
            ("１００", "最初の金額は半角数字だけで入力してください。"),
            ("abc", "最初の金額は半角数字だけで入力してください。"),
            ('"><b>１', "最初の金額は半角数字だけで入力してください。"),
            ("1000000000", "最初の金額は0円から999,999,999円までで入力してください。"),
        ],
    )
    def test_誤りがあれば保存せず値を残す(self, client, records, amount, message):
        records.set_opening_balance(300)
        r = save_opening_balance(client, amount)
        assert r.status_code == 400
        page = parse(r)
        blocks = [n for n in page.one("body").all() if n.tag in ("h1", "p", "form")]
        assert [n.tag for n in blocks] == ["h1", "p", "p", "form"]
        assert blocks[0].text == "最初の金額の設定"
        assert blocks[1].attrs["class"] == "error"
        assert errors(page) == [message]
        assert page.one("input").attrs["value"] == amount
        assert records.opening_balance() == 300

    def test_項目が送られてこなければ空として扱う(self, client, records):
        records.set_opening_balance(300)
        r = client.post(self.PATH)
        assert r.status_code == 400
        assert errors(parse(r)) == ["最初の金額を入力してください。"]
        assert records.opening_balance() == 300

    def test_ほかのサイトからは表示も保存もできない(self, client, records):
        records.set_opening_balance(300)
        for r in (
            save_opening_balance(client, "1", Origin="http://example.com"),
            save_opening_balance(client, "1", Host="example.com"),
            client.get(self.PATH, headers={"Host": "example.com"}),
        ):
            assert r.status_code == 403
            assert r.headers["X-Frame-Options"] == "DENY"
        assert records.opening_balance() == 300

    def test_どの応答でも埋め込みを断る(self, client):
        for r, status in (
            (client.get(self.PATH), 200),
            (save_opening_balance(client, "1"), 303),
            (save_opening_balance(client, ""), 400),
        ):
            assert r.status_code == status
            assert r.headers.getlist("X-Frame-Options") == ["DENY"]
