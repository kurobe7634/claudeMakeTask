import pytest

from budget import validation

KIND = "区分を選んでください。"
DATE_EMPTY = "日付を入力してください。"
DATE_INVALID = "日付は実在する日付を入力してください。"
DATE_RANGE = "日付は2000-01-01から2099-12-31までで入力してください。"
AMOUNT_EMPTY = "金額を入力してください。"
AMOUNT_DIGITS = "金額は半角数字だけで入力してください。"
AMOUNT_RANGE = "金額は1円から99,999,999円までで入力してください。"
CATEGORY_EMPTY = "カテゴリを選んでください。"
CATEGORY_MISMATCH = "カテゴリは区分に合うものを選んでください。"
MEMO_NEWLINE = "メモに改行は入れられません。"
MEMO_LENGTH = "メモは100文字以内で入力してください。"

EXPENSE = [
    "食費", "日用品", "住居費", "水道光熱費", "通信費",
    "交通費", "医療費", "交際費", "娯楽費", "その他",
]
INCOME = ["給与", "賞与", "その他"]


def check(**changes):
    """正しい入力の一部だけを変えて調べる。"""
    values = {
        "kind": "expense",
        "date": "2026-12-27",
        "amount": "1980",
        "category": "食費",
        "memo": "",
    }
    return validation.validate(**(values | changes))


def errors(**changes):
    return check(**changes).errors


class TestKindAndCategory:
    def test_選択肢は要件の順に並ぶ(self):
        assert list(validation.CATEGORIES["expense"]) == EXPENSE
        assert list(validation.CATEGORIES["income"]) == INCOME

    @pytest.mark.parametrize(
        ("kind", "category"),
        [("expense", c) for c in EXPENSE] + [("income", c) for c in INCOME],
    )
    def test_区分に合うカテゴリは誤りなし(self, kind, category):
        result = check(kind=kind, category=category)
        assert result.errors == []
        assert (result.kind, result.category) == (kind, category)

    @pytest.mark.parametrize("kind", ["", "other", "支出", "EXPENSE", " expense"])
    def test_区分が空か知らない値(self, kind):
        assert errors(kind=kind) == [KIND]

    def test_カテゴリが空(self):
        assert errors(category="") == [CATEGORY_EMPTY]

    @pytest.mark.parametrize(
        ("kind", "category"),
        [("expense", "給与"), ("income", "食費"), ("expense", "知らない"),
         ("expense", " 食費")],
    )
    def test_区分に合わないカテゴリ(self, kind, category):
        assert errors(kind=kind, category=category) == [CATEGORY_MISMATCH]

    def test_区分に誤りがあればカテゴリは空かどうかだけを確かめる(self):
        assert errors(kind="", category="給与") == [KIND]
        assert errors(kind="", category="知らない") == [KIND]
        assert errors(kind="", category="") == [KIND, CATEGORY_EMPTY]


class TestDate:
    @pytest.mark.parametrize(
        "date", ["2000-01-01", "2099-12-31", "2028-02-29", "2050-06-15"]
    )
    def test_正しい日付(self, date):
        result = check(date=date)
        assert result.errors == []
        assert result.date == date

    def test_空(self):
        assert errors(date="") == [DATE_EMPTY]

    @pytest.mark.parametrize("date", ["1999-12-31", "2100-01-01"])
    def test_範囲の外(self, date):
        assert errors(date=date) == [DATE_RANGE]

    @pytest.mark.parametrize(
        "date",
        ["2026-02-30", "2027-02-29", "0000-01-01", "20261227", "2026-1-5",
         "２０２６-１２-２７", "2026/12/27", "2026-W52-7", " 2026-12-27",
         "2026-12-27\n", "abc"],
    )
    def test_実在しない日付や違う形(self, date):
        assert errors(date=date) == [DATE_INVALID]


class TestAmount:
    @pytest.mark.parametrize(
        ("amount", "expected"),
        [("1", 1), ("99999999", 99_999_999), ("0100", 100),
         ("0" * 5000 + "1", 1)],
    )
    def test_正しい金額(self, amount, expected):
        result = check(amount=amount)
        assert result.errors == []
        assert result.amount == expected

    def test_空(self):
        assert errors(amount="") == [AMOUNT_EMPTY]

    @pytest.mark.parametrize("amount", ["0", "000", "100000000", "9" * 5000])
    def test_範囲の外(self, amount):
        assert errors(amount=amount) == [AMOUNT_RANGE]

    @pytest.mark.parametrize(
        "amount",
        ["-5", "+5", "1.5", "1,000", "１００", "abc", " 100", "100 ", "　100",
         " ", "100\n", "1_000", "²"],
    )
    def test_半角数字以外を含む(self, amount):
        assert errors(amount=amount) == [AMOUNT_DIGITS]


class TestMemo:
    @pytest.mark.parametrize("memo", ["", "あ" * 100, "a" * 100])
    def test_空と100文字(self, memo):
        result = check(memo=memo)
        assert result.errors == []
        assert result.memo == memo

    @pytest.mark.parametrize("memo", ["あ" * 101, "a" * 101])
    def test_101文字(self, memo):
        assert errors(memo=memo) == [MEMO_LENGTH]

    def test_前後の空白は取り除き途中の空白は残す(self):
        result = check(memo=" 　スーパー 　で購入　 ")
        assert result.errors == []
        assert result.memo == "スーパー 　で購入"

    def test_空白を除いて100文字なら誤りなし(self):
        result = check(memo=" 　" + "あ" * 100 + "　 ")
        assert result.errors == []
        assert result.memo == "あ" * 100

    def test_空白だけなら空になる(self):
        result = check(memo=" 　 ")
        assert result.errors == []
        assert result.memo == ""

    @pytest.mark.parametrize(
        "memo", ["a\nb", "a\rb", "a\r\nb", "a\n", "a\r", "\na", "\n"]
    )
    def test_改行を含む(self, memo):
        assert errors(memo=memo) == [MEMO_NEWLINE]

    def test_改行と長さの両方に誤りがあれば改行の文言だけ(self):
        assert errors(memo="あ" * 101 + "\n") == [MEMO_NEWLINE]


def test_すべての項目に誤りがあれば決まった順に1つずつ返る():
    assert errors(kind="", date="", amount="", category="", memo="\n") == [
        KIND, DATE_EMPTY, AMOUNT_EMPTY, CATEGORY_EMPTY, MEMO_NEWLINE,
    ]


class TestOpeningBalance:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [("0", 0), ("1", 1), ("999999999", 999_999_999), ("0100", 100), ("000", 0),
         ("0" * 5000 + "1", 1)],
    )
    def test_正しい金額(self, text, expected):
        assert validation.validate_opening_balance(text) == (expected, [])

    def test_空(self):
        _, errors = validation.validate_opening_balance("")
        assert errors == ["最初の金額を入力してください。"]

    @pytest.mark.parametrize("text", ["1000000000", "9" * 5000])
    def test_範囲の外(self, text):
        _, errors = validation.validate_opening_balance(text)
        assert errors == ["最初の金額は0円から999,999,999円までで入力してください。"]

    @pytest.mark.parametrize(
        "text",
        ["-5", "+5", "1.5", "1,000", "１００", "abc", " 100", "100 ", "　100",
         " ", "100\n", "1_000", "²"],
    )
    def test_半角数字以外を含む(self, text):
        _, errors = validation.validate_opening_balance(text)
        assert errors == ["最初の金額は半角数字だけで入力してください。"]
