"""入力を整え、誤りを調べる。画面や保存には触れない。"""

import datetime
import re
from dataclasses import dataclass

# 区分ごとのカテゴリ。画面に表示する順に並べる
CATEGORIES = {
    "expense": (
        "食費", "日用品", "住居費", "水道光熱費", "通信費",
        "交通費", "医療費", "交際費", "娯楽費", "その他",
    ),
    "income": ("給与", "賞与", "その他"),
}

MIN_DATE = datetime.date(2000, 1, 1)
MAX_DATE = datetime.date(2099, 12, 31)
MAX_AMOUNT = 99_999_999
MAX_OPENING_BALANCE = 999_999_999
MAX_MEMO_LENGTH = 100


@dataclass(frozen=True)
class Checked:
    """調べた結果。errors が空のときだけ、ほかの値を保存に使える。"""

    kind: str
    date: str
    amount: int
    category: str
    memo: str
    errors: list[str]


def validate(kind: str, date: str, amount: str, category: str, memo: str) -> Checked:
    """5項目を調べる。誤りの文言は、1項目に1つまで、項目の順に入れる。"""
    clean_amount, amount_error = _check_yen(amount, "金額", 1, MAX_AMOUNT)
    clean_memo = memo.strip()
    found = (
        None if kind in CATEGORIES else "区分を選んでください。",
        _date_error(date),
        amount_error,
        _category_error(kind, category),
        _memo_error(memo, clean_memo),
    )
    return Checked(
        kind=kind,
        date=date,
        amount=clean_amount,
        category=category,
        memo=clean_memo,
        errors=[error for error in found if error],
    )


def validate_opening_balance(text: str) -> tuple[int, list[str]]:
    """最初の金額を調べ、(整えた金額, 誤りの文言のリスト) を返す。"""
    amount, error = _check_yen(text, "最初の金額", 0, MAX_OPENING_BALANCE)
    return amount, [error] if error else []


def _date_error(text: str) -> str | None:
    if not text:
        return "日付を入力してください。"
    invalid = "日付は実在する日付を入力してください。"
    # fromisoformat は 20261227 や 2026-W52-7 も受け付けるため、先に形を確かめる
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        return invalid
    try:
        value = datetime.date.fromisoformat(text)
    except ValueError:
        return invalid
    if not MIN_DATE <= value <= MAX_DATE:
        return f"日付は{MIN_DATE}から{MAX_DATE}までで入力してください。"
    return None


def _check_yen(
    text: str, name: str, minimum: int, maximum: int
) -> tuple[int, str | None]:
    """円の金額を調べる。name は、文言に出す項目の名前。"""
    if not text:
        return 0, f"{name}を入力してください。"
    if not re.fullmatch(r"[0-9]+", text):
        return 0, f"{name}は半角数字だけで入力してください。"
    digits = text.lstrip("0") or "0"
    # とても長い数字は int() がエラーにするため、先に桁数を確かめる
    if len(digits) > len(str(maximum)) or not minimum <= int(digits) <= maximum:
        return 0, f"{name}は{minimum:,}円から{maximum:,}円までで入力してください。"
    return int(digits), None


def _category_error(kind: str, category: str) -> str | None:
    if not category:
        return "カテゴリを選んでください。"
    # 区分が正しくなければ、合うかどうかを判定できない
    if kind in CATEGORIES and category not in CATEGORIES[kind]:
        return "カテゴリは区分に合うものを選んでください。"
    return None


def _memo_error(original: str, clean: str) -> str | None:
    # 末尾だけの改行もエラーにするため、空白を取り除く前の値で確かめる
    if "\n" in original or "\r" in original:
        return "メモに改行は入れられません。"
    if len(clean) > MAX_MEMO_LENGTH:
        return f"メモは{MAX_MEMO_LENGTH}文字以内で入力してください。"
    return None
