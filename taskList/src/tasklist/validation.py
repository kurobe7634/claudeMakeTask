"""入力の決まり。入力を整え、誤りを調べる。画面や保存には触れない。"""

import re
from dataclasses import dataclass
from datetime import date

TITLE_MAX = 100
MEMO_MAX = 1000

TITLE_EMPTY = "タイトルを入力してください。"
TITLE_LONG = f"タイトルは{TITLE_MAX}文字以内で入力してください。"
DUE_INVALID = "期限は実在する日付を入力してください。"
MEMO_LONG = f"メモは{MEMO_MAX}文字以内で入力してください。"


@dataclass(frozen=True)
class TaskInput:
    """整えた後の入力。誤りがある場合、その項目の値は保存に使えない。"""

    title: str
    due: str | None
    memo: str


def validate(title: str, due: str, memo: str) -> tuple[TaskInput, list[str]]:
    """整えた入力と、誤りの文言のリスト（なければ空）を返す。"""
    values = TaskInput(
        title=title.strip(),
        due=due or None,
        memo=_clean_memo(memo),
    )

    errors = []
    if not values.title:
        errors.append(TITLE_EMPTY)
    elif len(values.title) > TITLE_MAX:
        errors.append(TITLE_LONG)
    if values.due is not None and not _is_real_date(values.due):
        errors.append(DUE_INVALID)
    if len(values.memo) > MEMO_MAX:
        errors.append(MEMO_LONG)
    return values, errors


def _clean_memo(memo: str) -> str:
    memo = memo.replace("\r\n", "\n").replace("\r", "\n")
    return memo if memo.strip() else ""


def _is_real_date(text: str) -> bool:
    # fromisoformat は 20270228 なども受け付けるため、先に形を確かめる
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True
