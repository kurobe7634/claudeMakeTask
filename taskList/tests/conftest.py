import os

import pytest

# 下の data_dir より先に動く処理があっても、本物のデータに触れないようにする。
# /dev/null の下にはフォルダを作れないため、使おうとすると StorageError になる
os.environ["TASKLIST_DATA_DIR"] = "/dev/null/data_dir-is-not-ready"


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    """すべてのテストで、データの置き場所を一時フォルダに差し替える。

    環境変数なので、テストから起動した別プロセスにも引き継がれる。
    """
    path = tmp_path / "data"
    monkeypatch.setenv("TASKLIST_DATA_DIR", str(path))
    return path
