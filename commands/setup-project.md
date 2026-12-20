---
description: 初回セットアップ。スペック駆動開発の仕組み（CLAUDE.md・.claude/）を雛形から今のフォルダに用意する
disable-model-invocation: true
allowed-tools: Read Edit Bash(ls *) Bash(cp *) Bash(mkdir *) Bash(grep *) Bash(python3 --version)
---

# 初回プロジェクトセットアップ

雛形：`~/.claude/templates/spec-driven/`
今のフォルダ：!`pwd`
今のフォルダの中身：!`ls -A`

**このコマンドは仕組みを用意するだけ。** 機能の要件づくりは始めない。

## 1. 始めてよいか確かめる
- 雛形のフォルダがなければ、そう伝えて止まる
- 今のフォルダに `CLAUDE.md` か `.claude/` がすでにあれば、「すでにセットアップ済みのようです。上書きしません」と伝えて止まる
- `python3 --version` を実行する。python3 がなければ、「hook（返答前のチェック）は python3 で動くため、入れてください」と伝える（セットアップは続ける）

## 2. 質問する
次の4つを、一度に質問する。言語の答えに合わせたおすすめの例を示す（例：Python なら、インストール `pip install -e .`、テスト `.venv/bin/python -m pytest`、成功とみなす終了コード `[0, 5]`（5はテストが0件のとき））。
1. プロジェクトの概要（1〜2行。例：自分ひとりで使うタスク管理CLI）
2. 言語
3. インストールのコマンド
4. テストのコマンドと、成功とみなす終了コード

答えが曖昧なものは、確かめてから進む。

## 3. 雛形をコピーする
`cp -r ~/.claude/templates/spec-driven/. ./` でコピーし、`mkdir -p docs/specs` で仕様書の置き場所を作る。

## 4. 差し込み口を埋める
`grep -rn "{{" CLAUDE.md .claude` で差し込み口を探し、Edit で答えに置き換える。
| 差し込み口 | 入れるもの |
|---|---|
| `{{PROJECT_SUMMARY}}` | プロジェクトの概要 |
| `{{LANGUAGE}}` | 言語 |
| `{{INSTALL_COMMAND}}` | インストールのコマンド |
| `{{TEST_COMMAND}}` | テストのコマンド |
| `{{TEST_OK_EXIT_CODES}}` | 成功とみなす終了コード（JSON のリスト。例：`[0, 5]`） |

## 5. 確かめる
- `grep -rn "{{" CLAUDE.md .claude` が何も出さないこと
- `.claude/spec-config.json` が JSON として読めること（Read で確かめる）

## 6. 報告して止まる
次の形で報告する。

```
初回セットアップが完了しました。

作成したもの:
✅ CLAUDE.md
✅ .claude/settings.json・hooks/（返答前のチェック）・spec-config.json（テストのコマンド）
✅ .claude/skills/（spec-req・spec-design・spec-tasks・spec-impl・spec-accept・spec-amend・spec-next）
✅ .claude/commands/（add-feature・review-docs）
✅ .claude/agents/spec-reviewer.md
✅ docs/specs/

次にすること:
- 新しいコマンドを読み込むため、Claude Code を起動し直す
- 機能の追加: /add-feature <機能名> <アイデア>
- 続きを進める: /spec-next <機能名> [承認|OK]
- 仕様書のレビュー: /review-docs <仕様書のパス>
- CLAUDE.md の「テストは本物のデータに触れない」「コードの約束」は、最初の機能の設計で決めて追記する
```
