---
description: 新しい機能の入口。docs/specs/<機能名>/ を作り、要件フェーズまで進めて承認待ちで止まる
argument-hint: <機能名> <アイデア>
disable-model-invocation: true
allowed-tools: Read Edit Write Bash(date *) Bash(ls *) Bash(mkdir *)
---

# 新しい機能の追加：$0

今日の日付：!`date +%Y-%m-%d`
機能名の後の引数（アイデア）：$ARGUMENTS（先頭の語は機能名なので除いて読む）

**このコマンドが進めるのは要件フェーズまで。** 続きは `/spec-next $0` で進める。

## 1. 始めてよいか確かめる
- 機能名がなければ、機能名（`docs/specs/` のフォルダ名になる。英小文字とハイフンを勧める）を質問して止まる
- `docs/specs/$0/` がすでにあれば、「この機能はすでにあります。続きは `/spec-next $0` で進めてください」と伝えて止まる
- アイデアがなければ、作りたいものを質問して止まる

## 2. フォルダを作る
`docs/specs/$0/` を作る。

## 3. 要件フェーズを実行する
`.claude/skills/spec-req/SKILL.md` を読み、本文の手順にそのまま従う。読むときは次のように置き換える。
- `$0` → 機能名（$0）
- `$ARGUMENTS` → アイデア
- `${CLAUDE_SKILL_DIR}` → `.claude/skills/spec-req`
- `` !`コマンド` `` → そのコマンドを自分で実行し、結果を読む

## 4. 止まる
spec-req の手順どおりレビューを依頼したうえで、最後に「OKなら `/spec-next $0 承認` で設計フェーズへ進みます」と伝えて止まる。
