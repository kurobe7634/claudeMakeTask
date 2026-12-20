import pytest

from tasklist.validation import validate

TITLE_EMPTY = "タイトルを入力してください。"
TITLE_LONG = "タイトルは100文字以内で入力してください。"
DUE_INVALID = "期限は実在する日付を入力してください。"
MEMO_LONG = "メモは1000文字以内で入力してください。"


def check(title="牛乳を買う", due="", memo=""):
    return validate(title, due, memo)


class TestTitle:
    @pytest.mark.parametrize("title", ["", "   ", "\u3000\u3000"])
    def test_空と空白だけはエラー(self, title):
        _, errors = check(title=title)
        assert errors == [TITLE_EMPTY]

    def test_前後の空白は取り除かれ途中の空白は残る(self):
        values, errors = check(title=" \u3000牛乳 と\u3000卵\u3000 ")
        assert errors == []
        assert values.title == "牛乳 と\u3000卵"

    def test_100文字は誤りなし(self):
        values, errors = check(title="あ" * 100)
        assert errors == []
        assert values.title == "あ" * 100

    def test_101文字はエラー(self):
        _, errors = check(title="あ" * 101)
        assert errors == [TITLE_LONG]

    def test_前後の空白を除いて100文字なら誤りなし(self):
        values, errors = check(title=" " + "あ" * 100 + "\u3000")
        assert errors == []
        assert values.title == "あ" * 100


class TestDue:
    def test_空は期限なし(self):
        values, errors = check(due="")
        assert errors == []
        assert values.due is None

    @pytest.mark.parametrize("due", ["2028-02-29", "2000-01-01"])
    def test_実在する日付は過去でも誤りなし(self, due):
        values, errors = check(due=due)
        assert errors == []
        assert values.due == due

    @pytest.mark.parametrize(
        "due",
        [
            "2027-02-29",
            "20270228",
            "2027-2-8",
            "２０２７-０２-２８",
            "2027-02-28\n",  # 完了条件にない：末尾の改行を見逃す書き方を防ぐ
        ],
    )
    def test_実在しない日付と違う形はエラー(self, due):
        _, errors = check(due=due)
        assert errors == [DUE_INVALID]


class TestMemo:
    def test_1000文字は誤りなし(self):
        values, errors = check(memo="あ" * 1000)
        assert errors == []
        assert values.memo == "あ" * 1000

    def test_1001文字はエラー(self):
        _, errors = check(memo="あ" * 1001)
        assert errors == [MEMO_LONG]

    def test_CRLFの改行はLFになり1文字と数える(self):
        values, errors = check(memo="あ" * 998 + "\r\n" + "い")
        assert errors == []
        assert values.memo == "あ" * 998 + "\n" + "い"
        assert len(values.memo) == 1000

        _, errors = check(memo="あ" * 999 + "\r\n" + "い")
        assert errors == [MEMO_LONG]

    @pytest.mark.parametrize("memo", [" ", "\u3000", "\r\n", " \r\n\u3000\n"])
    def test_空白と改行だけなら空になる(self, memo):
        values, errors = check(memo=memo)
        assert errors == []
        assert values.memo == ""

    def test_前後の空白と改行は残る(self):
        values, errors = check(memo="\n 低脂肪 \n")
        assert errors == []
        assert values.memo == "\n 低脂肪 \n"


def test_誤りが3つあるとタイトル_期限_メモの順に返る():
    _, errors = check(title="", due="2027-02-29", memo="あ" * 1001)
    assert errors == [TITLE_EMPTY, DUE_INVALID, MEMO_LONG]
