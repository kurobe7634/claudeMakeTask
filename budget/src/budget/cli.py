"""起動と終了。端末への表示と終了コードを受け持つ。"""

import errno
import sys

from waitress import create_server

from budget.store import StorageError, Store, data_file
from budget.web import create_app, today_in_japan

HOST = "127.0.0.1"
PORT = 8766


def main() -> int:
    """budget コマンドの入口。終了コードを返す。"""
    if len(sys.argv) > 1:
        return _fail("引数は指定できません。", 2)
    return run()


def run(port: int = PORT) -> int:
    """port はテストのためのもので、コマンドからは指定できない。"""
    store = Store(data_file())
    try:
        backup = store.prepare()
    except StorageError as e:
        return _fail(f"データを読み書きできません。（ファイル：{e.path}）", 1)
    if backup:
        # 次の起動では出ないため、ポートのエラーで終わる場合にも伝わるように先に出す
        print(f"データを新しい形に変えました。元のデータの控え：{backup}", flush=True)

    try:
        server = create_server(
            create_app(store, today_in_japan), host=HOST, port=port
        )
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            return _fail(
                f"ポート{port}は使用中です。すでに起動していないか確認してください。", 1
            )
        return _fail(f"サーバーを起動できません。（理由：{e.strerror}）", 1)

    try:
        url = f"http://{HOST}:{server.effective_port}/"
        print(f"家計簿を起動しました：{url}", flush=True)
        print("終了するには Ctrl+C を押してください。", flush=True)
        server.run()  # Ctrl+C を受け取ると戻ってくる
    except KeyboardInterrupt:
        pass  # run() に入る直前に Ctrl+C が押された場合
    print("終了しました。", flush=True)
    return 0


def _fail(message: str, code: int) -> int:
    print(f"エラー：{message}", file=sys.stderr)
    return code
