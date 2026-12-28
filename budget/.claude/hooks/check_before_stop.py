"""Stop hook：Claude が返答を終える直前に、機械で判定できるチェックを行う。

チェックすること
1. テストが全件通っていること
   テストのコマンドと、成功とみなす終了コードは .claude/spec-config.json に書く。
   例：{"test_command": ".venv/bin/python -m pytest", "ok_exit_codes": [0, 5]}
   コマンドの実行ファイルがまだない段階（環境を作る前）は確かめない。
2. 仕様書（docs/specs/**/*.md）にテンプレートのコメント <!-- が残っていないこと

問題があれば、内容を標準エラー出力に書いて終了コード2で終わる。
→ Claude Code は Claude を止めずに、その内容を Claude に伝えて作業を続けさせる。

ただし、すでに一度このフックで続けさせた後（stop_hook_active が true）は止めない。
直さずに止まるべき場面（例：実装の誤りを見つけて利用者に相談する）もあるため、
2回目は止まることを許し、報告は CLAUDE.md のルールに任せる。
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

CONFIG = Path(".claude") / "spec-config.json"


def load_config(project: Path) -> tuple[dict | None, str | None]:
    path = project / CONFIG
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        command = config["test_command"]
        codes = config["ok_exit_codes"]
    except FileNotFoundError:
        return None, f"{CONFIG} がありません。テストのコマンドを確かめられません。"
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        return None, f"{CONFIG} が読めません（{e}）。test_command と ok_exit_codes を書いてください。"
    if not isinstance(command, str) or not command.strip():
        return None, f"{CONFIG} の test_command が空です。"
    if not isinstance(codes, list) or not all(isinstance(c, int) for c in codes):
        return None, f"{CONFIG} の ok_exit_codes は整数のリストにしてください（例：[0]）。"
    return {"test_command": command, "ok_exit_codes": set(codes)}, None


def executable_exists(project: Path, command: str) -> bool:
    first = shlex.split(command)[0]
    if "/" in first:
        return (project / first).exists() or Path(first).exists()
    return shutil.which(first) is not None


def check_tests(project: Path) -> str | None:
    config, error = load_config(project)
    if error:
        return error
    command = config["test_command"]
    if not executable_exists(project, command):
        return None  # 環境がまだない段階では確かめない
    result = subprocess.run(
        command, shell=True, cwd=project, capture_output=True, text=True,
    )
    if result.returncode in config["ok_exit_codes"]:
        return None
    output = (result.stdout + result.stderr).strip()
    tail = "\n".join(output.splitlines()[-15:])
    return f"テストが通っていません（`{command}` の終了コード {result.returncode}）。\n{tail}"


def check_template_comments(project: Path) -> str | None:
    leftovers = []
    for path in sorted((project / "docs" / "specs").glob("**/*.md")):
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "<!--" in line:
                leftovers.append(f"  {path.relative_to(project)}:{no}")
    if not leftovers:
        return None
    return "仕様書にテンプレートのコメントが残っています。\n" + "\n".join(leftovers)


def main() -> int:
    hook_input = json.load(sys.stdin)
    if hook_input.get("stop_hook_active"):
        return 0

    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or hook_input.get("cwd") or ".")
    problems = [p for p in (check_tests(project), check_template_comments(project)) if p]
    if not problems:
        return 0

    print("\n\n".join(problems), file=sys.stderr)
    print(
        "\n直してから終えてください。"
        "意図して直さずに止まる場合（利用者への相談が必要な場合など）は、"
        "このチェック結果を利用者にそのまま報告してから止まってください。",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
