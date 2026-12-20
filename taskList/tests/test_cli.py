import errno
import re
import signal
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

import pytest

from tasklist import store

COMMAND = Path(sys.executable).parent / "tasklist"

# 本物のポート（8765）を使わないように、ポートを渡して起動する
RUN = "import sys; from tasklist.cli import run; sys.exit(run(port=int(sys.argv[1])))"


def start(port=0):
    return subprocess.Popen(
        [sys.executable, "-X", "utf8", "-c", RUN, str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    )


def run_to_end(port=0):
    with start(port) as process:
        try:
            out, err = process.communicate(timeout=20)
        finally:
            process.kill()
    return process.returncode, out, err


@contextmanager
def running():
    """空いているポートで起動し、(プロセス, URL) を渡す。"""
    with start() as process:
        try:
            first = process.stdout.readline()
            found = re.fullmatch(
                r"タスク管理を起動しました：(http://127\.0\.0\.1:([1-9][0-9]*)/)\n", first
            )
            assert found, (first, process.stderr.read())
            second = process.stdout.readline()
            assert second == "終了するには Ctrl+C を押してください。\n"
            yield process, found[1]
        finally:
            process.kill()


def stop(process):
    """Ctrl+C と同じ信号を送り、残りの出力を返す。"""
    process.send_signal(signal.SIGINT)
    return process.communicate(timeout=20)


def get(url):
    with urlopen(url, timeout=10) as r:
        return r.read().decode()


def post(url, **data):
    with urlopen(url, data=urlencode(data).encode(), timeout=10) as r:
        return r.read().decode()


def break_data():
    path = store.data_file()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"broken" * 1000)
    return path


class TestRunning:
    def test_起動の案内を出して画面を開けCtrlCで終わる(self):
        with running() as (process, url):
            assert "<h1>タスク管理</h1>" in get(url)
            out, err = stop(process)
        assert out == "終了しました。\n"
        assert err == ""
        assert process.returncode == 0

    def test_127_0_0_1以外のアドレスでは接続できない(self):
        # すべてのアドレスで待ち受けていれば、127.0.0.2 でも接続できてしまう
        with running() as (_, url):
            port = int(url.rstrip("/").rsplit(":", 1)[1])
            socket.create_connection(("127.0.0.1", port), timeout=5).close()
            with pytest.raises(ConnectionRefusedError):
                socket.create_connection(("127.0.0.2", port), timeout=5)

    def test_起動し直しても内容と完了の状態が残っている(self):
        with running() as (process, url):
            post(url + "tasks", title="牛乳を買う", due="2026-12-25", memo="低脂肪")
            post(url + "tasks", title="本を返す")
            before = post(url + "tasks/2/complete")
            stop(process)
            with pytest.raises(URLError):
                get(url)
        assert "牛乳を買う" in before and "2026-12-25" in before
        assert "低脂肪" in before and '<s>本を返す</s>' in before

        with running() as (_, url):
            assert get(url) == before


class TestArguments:
    @pytest.mark.parametrize("argument", ["x", "--help", ""])
    def test_引数を付けるとエラーでデータファイルは作らない(self, argument):
        r = subprocess.run(
            [COMMAND, argument], capture_output=True, encoding="utf-8", timeout=20
        )
        assert r.returncode == 2
        assert r.stderr == "エラー：引数は指定できません。\n"
        assert r.stdout == ""
        assert not store.data_file().parent.exists()

    def test_データが壊れていても引数の誤りを先に伝える(self):
        break_data()
        r = subprocess.run(
            [COMMAND, "x"], capture_output=True, encoding="utf-8", timeout=20
        )
        assert (r.returncode, r.stderr) == (2, "エラー：引数は指定できません。\n")


class TestPort:
    def test_使用中ならポート番号を伝えて終わる(self):
        with running() as (_, url):
            port = int(url.rstrip("/").rsplit(":", 1)[1])
            result = run_to_end(port)
        assert result == (
            1,
            "",
            f"エラー：ポート{port}は使用中です。"
            "すでに起動していないか確認してください。\n",
        )

    @pytest.mark.parametrize(
        "error, message",
        [
            (
                OSError(errno.EADDRINUSE, "Address already in use"),
                "エラー：ポート8765は使用中です。"
                "すでに起動していないか確認してください。\n",
            ),
            (
                PermissionError(errno.EACCES, "Permission denied"),
                "エラー：サーバーを起動できません。（理由：Permission denied）\n",
            ),
        ],
        ids=["使用中", "ほかの理由"],
    )
    def test_コマンドは127_0_0_1の8765を使う(
        self, monkeypatch, capsys, error, message
    ):
        from tasklist import cli

        used = {}

        def fail(app, **options):
            used.update(options)
            raise error

        monkeypatch.setattr(cli, "create_server", fail)
        monkeypatch.setattr(sys, "argv", ["tasklist"])
        assert cli.main() == 1
        assert used == {"host": "127.0.0.1", "port": 8765}
        assert capsys.readouterr() == ("", message)


class TestBrokenData:
    def test_文言を出して終わり中身は変わらない(self):
        path = break_data()
        before = path.read_bytes()
        assert run_to_end() == (
            1,
            "",
            f"エラー：データを読み書きできません。（ファイル：{path}）\n",
        )
        assert path.read_bytes() == before

    def test_ポートが使用中でもデータのエラーを先に伝える(self):
        with socket.create_server(("127.0.0.1", 0)) as used:
            path = break_data()
            code, _, err = run_to_end(used.getsockname()[1])
        assert code == 1
        assert err == f"エラー：データを読み書きできません。（ファイル：{path}）\n"
