"""What ordinary code does besides computing its results must not change the verdict, and what only looks right must not
pass: printing, data files, SQLite's side files, a lost or changed database, other programs, true instead of 1.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import pytest

from control import folder_check as fc
from engine.comparison import parse_comparator
from engine.project import load_project
from engine.sandbox_runner import run_candidate_sandbox
from tests.test_folder_check import SEED, port  # noqa: F401  (a fixture)

macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="the local sandbox uses sandbox-exec, which macOS has")


def run(tmp_path: Path, code: str, cases: int = 1, **more_files: str) -> tuple[dict, list[int]]:
    """The sandbox's answer for ``f(case, db_path)``, and the rows of the database it brought back."""
    folder, state = tmp_path / "code", tmp_path / "state.db"
    folder.mkdir()
    for name, text in {"main.py": code, **{k.replace("__", "."): v for k, v in more_files.items()}}.items():
        (folder / name).write_text(text, encoding="utf-8")
    db = sqlite3.connect(state)
    db.executescript("CREATE TABLE t (n INTEGER); INSERT INTO t VALUES (1);")
    db.close()
    out = run_candidate_sandbox([{}] * cases, state, folder, "f", backend="local", entry_module="main")
    db = sqlite3.connect(state)
    try:
        return out, [n for (n,) in db.execute("SELECT n FROM t ORDER BY n")]
    finally:
        db.close()


def test_what_the_code_prints_is_not_mixed_with_its_results(tmp_path: Path) -> None:
    out, _ = run(tmp_path, "import os\nprint('loaded')\ndef f(c, p):\n    print('[1, 2]')\n    os.write(1, b'raw')\n    return {'n': 1}\n")
    assert out["ok"] and out["results"] == [{"n": 1}]


def test_the_code_can_read_its_own_data_files(tmp_path: Path) -> None:
    code = "import json\nfrom pathlib import Path\ndef f(c, p):\n" \
           "    return [json.loads(Path(where).read_text())['n'] for where in (Path(__file__).parent / 'limits.json', 'limits.json')]\n"
    out, _ = run(tmp_path, code, limits__json='{"n": 3}')
    assert out.get("results") == [[3, 3]], out


def test_rows_that_sqlite_still_keeps_beside_the_database_count(tmp_path: Path) -> None:
    code = ("import atexit, os, sqlite3, sys\n"
            "atexit.register(lambda: (sys.stdout.flush(), os._exit(0)))  # ends without closing the database\n"
            "def f(c, p):\n    global db\n    db = sqlite3.connect(p)\n    db.execute('PRAGMA journal_mode=WAL')\n"
            "    db.execute('INSERT INTO t VALUES (2)')\n    db.commit()\n    return {}\n")
    assert run(tmp_path, code)[1] == [1, 2]


def test_rows_that_were_never_committed_do_not_count(tmp_path: Path) -> None:
    code = ("import atexit, os, sqlite3, sys\n"
            "atexit.register(lambda: (sys.stdout.flush(), os._exit(0)))\n"
            "def f(c, p):\n    global db\n    db = sqlite3.connect(p)\n    db.execute('PRAGMA cache_size=1')\n"
            "    db.executemany('INSERT INTO t VALUES (?)', [(n,) for n in range(2, 20000)])\n    return {}\n")
    assert run(tmp_path, code)[1] == [1]


@pytest.mark.parametrize("ending", ["os.unlink(p)", "os.unlink(p); os.symlink(SECRET, p)", "os.unlink(p); os.mkfifo(p)"])
def test_a_database_that_is_gone_or_replaced_is_the_codes_fault(tmp_path: Path, ending: str) -> None:
    secret = tmp_path / "secret.db"
    db = sqlite3.connect(secret)
    db.executescript("CREATE TABLE t (n INTEGER); INSERT INTO t VALUES (42);")
    db.close()
    out, rows = run(tmp_path, f"import os\nSECRET = {str(secret)!r}\ndef f(c, p):\n    {ending}\n    return {{}}\n")
    assert not out["ok"] and "database file" in out["error"] and rows == [1]


def test_leaving_the_program_is_a_failure_with_a_reason(tmp_path: Path) -> None:
    out, _ = run(tmp_path, "import sys\ndef f(c, p):\n    sys.exit(0)\n")
    assert not out["ok"] and "SystemExit" in out["error"]


@macos_only
def test_the_code_cannot_run_another_program(tmp_path: Path) -> None:
    """Otherwise it could carry the legacy program inside itself, run that, and pass without having been rewritten."""
    out, _ = run(tmp_path, "import os\ndef f(c, p):\n    os.execv('/bin/echo', ['echo', '[{\"n\": 1}]'])\n")
    assert not out["ok"] and "not permitted" in out["error"]


def test_true_is_not_one_and_large_numbers_are_equal() -> None:
    exact, cents = parse_comparator("exact"), parse_comparator("decimal(places=2)")
    assert exact(1, 1.0) and exact([1, {"a": None}], (1, {"a": None})) and exact(True, True)
    assert not exact(1, True) and not exact({"a": [0]}, {"a": [False]}) and not exact({"a": None}, {})
    assert cents(1e30, 1e30) and cents("0.10", 0.1) and not cents(1e30, 2e30)


def test_a_changed_table_is_judged_as_the_codes_fault(port: Path) -> None:  # noqa: F811
    (port / "drops.py").write_text(
        "import sqlite3\nfrom run import decide as real\n\ndef decide(claim, db_path):\n    out = real(claim, db_path)\n"
        "    if claim['claim_id'] == LAST:\n        db = sqlite3.connect(db_path)\n        db.execute('DROP TABLE claim_ledger')\n"
        "        db.close()\n    return out\n"
        f"\nLAST = {load_project().inputs.cases('train')[-1]['claim_id']!r}\n", encoding="utf-8")
    result = fc.check_folder(port, "drops.py:decide", seed=SEED)
    assert result["verdict"] == fc.CANNOT_RUN and "no such table: claim_ledger" in result["error"]


def test_odd_files_in_the_folder_do_not_stop_the_check(port: Path) -> None:  # noqa: F811
    os.mkfifo(port / "pipe.py")  # reading it would wait for ever
    run_py = port / "run.py"
    run_py.write_bytes(b"\xef\xbb\xbf" + run_py.read_bytes())  # how some editors begin a file
    (port / "package-lock.json").write_text(" " * 600_000, encoding="utf-8")
    files, left_out = fc.read_folder(port, load_project())
    assert not files["run.py"].startswith("\ufeff") and {"pipe.py", "package-lock.json"} <= set(left_out["not_importable"])
    assert fc.find_entry(files, load_project(), "run.py:decide") == ("run.py", "decide")

    (port / "web").mkdir()
    (port / "web/bundle.js").write_text(" " * 600_000, encoding="utf-8")  # left out, the page would look broken
    with pytest.raises(fc.FolderError, match="web/bundle.js is larger than 512 KB"):
        fc.read_folder(port, load_project())
