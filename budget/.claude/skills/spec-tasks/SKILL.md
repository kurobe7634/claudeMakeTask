---
description: タスク分解フェーズ。承認済みの design.md を、1つずつ実装できる tasks.md に分ける
argument-hint: <機能名>
disable-model-invocation: true
---

# タスク分解フェーズ：$0

## 1. 宣言する
- 入力：`docs/specs/$0/requirements.md` と `design.md`（承認済み）
- 出力：`docs/specs/$0/tasks.md`
- 完了条件：各タスクに、機械で判定できる完了条件があり、利用者がOKを出していること

## 2. たたき台を書く
`${CLAUDE_SKILL_DIR}/template.md` を読み、その形と、コメントに書かれた書き方のルールに従って `docs/specs/$0/tasks.md` を書く。
書き終えたら、テンプレートのコメント（`<!-- -->`）はすべて消す。

## 3. 設計の穴を洗い出す
タスクを書きながら、design.md で決まっていないことが見つかったら、tasks.md の冒頭に「設計への追記が必要な点」として案と一緒にまとめる。
**自分で決めて先に進まない。**

## 4. レビューを依頼して止まる
- 設計の穴があれば、その案への判断を利用者に求める。承認されたら `/spec-amend` の手順で design.md に追記する
- 利用者のOKが出るまで、実装フェーズには進まない
