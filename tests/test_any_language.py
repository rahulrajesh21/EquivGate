"""Old and new versions that are programs in any language (engine/program.py): the C++ stock ledger, rewritten in JavaScript.

The rewrite in tests/stock_port is right. Every test that changes it plants one thing that must not pass.
"""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control import checks
from control import folder_check as fc
from engine import program as pg
from engine.project import ROOT_DIR, ProjectConfigError, _build, load_project
from engine.sandbox_runner import run_candidate_sandbox
from scripts import check_folder

PROJECT = ROOT_DIR / "plugins/stock_ledger/project.yaml"
PORT = Path(__file__).parent / "stock_port"


def has(*tools: str) -> bool:
    try:
        return all(pg._tool(tool) for tool in tools)
    except pg.ProgramNotReady:
        return False


pytestmark = pytest.mark.skipif(not has("c++", "node"), reason="a C++ compiler and Node.js are needed")
macos_only = pytest.mark.skipif(sys.platform != "darwin", reason="the local sandbox uses sandbox-exec, which macOS has")


@pytest.fixture()
def project():
    found = load_project(PROJECT)
    if not found.baseline_path.is_file():
        found.seed()
    return found


@pytest.fixture()
def port(tmp_path: Path) -> Path:
    return Path(shutil.copytree(PORT, tmp_path / "new"))


def change(port: Path, file: str, old: str, new: str) -> None:
    text = (port / file).read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    (port / file).write_text(text.replace(old, new), encoding="utf-8")


# --- the verdict ----------------------------------------------------------------------------------------


def test_the_same_program_in_another_language_passes(project, port: Path, capsys: pytest.CaptureFixture) -> None:
    for seed in range(5):
        result = fc.check_folder(port, project=project, seed=seed)
        assert result["verdict"] == fc.PASS, result["differences"]
    assert (result["training"]["matched"], result["hidden"]["matched"]) == (32, 70)
    assert (result["entry"], result["entry_module"], result["web"]) == ("main.js", None, None)
    assert result["training"]["legacy_code_run_percent"] is None  # not measured, and never shown as if it were
    assert check_folder.main([str(port), "--project", str(PROJECT)]) == 0
    assert "% of the legacy lines" not in capsys.readouterr().out


@pytest.mark.parametrize("file, old, new", [
    ("src/costing.js", "Math.trunc((onHand", "Math.round((onHand"),                          # C++ drops the fraction
    ("src/costing.js", "Math.trunc((price", "Math.floor((price"),                            # towards zero, also below it
    ("src/costing.js", "=== 0.25 ?", "=== 9 ?"),                                             # an exact half goes to the even digit
    ("src/label.js", "Math.imul(hash ^ byte, 16777619)", "((hash ^ byte) * 16777619)"),     # 32-bit numbers wrap around
    ("src/ledger.js", "const bytes = Buffer.from(note);", "return note.slice(0, 40); const bytes = [];"),  # bytes, not letters
    ("src/ledger.js", "onHand < item.reorder_level", "onHand <= item.reorder_level"),
    ("src/ledger.js", "moves = moves + 1", "moves = moves"),                                 # only the database shows it
    ("src/ledger.js", "if (known) refused", "if (false) refused"),
])
def test_a_planted_bug_does_not_pass(project, port: Path, file: str, old: str, new: str) -> None:
    change(port, file, old, new)
    for seed in range(3):
        result = fc.check_folder(port, project=project, seed=seed)
        assert result["verdict"] in {fc.BUGS, fc.CANNOT_RUN}
        assert result["error"] or result["hidden"]["bugs"] + result["hidden"]["database_row_differences"]  # not only a given case


def test_the_entry_is_found_or_asked_for(project, port: Path) -> None:
    (port / "app").mkdir()
    for name in ("main.js", "src", "package.json"):
        shutil.move(port / name, port / "app" / name)
    assert fc.check_folder(port, project=project, seed=1)["entry"] == "app/main.js"
    (port / "app/main.js").rename(port / "app/start.js")
    with pytest.raises(fc.FolderError, match="Which file starts the program"):
        fc.check_folder(port, project=project)
    assert fc.check_folder(port, "app/start.js", project, seed=1)["verdict"] == fc.PASS
    with pytest.raises(fc.FolderError, match="not among the folder's code"):
        fc.check_folder(port, "app/none.js", project)


# --- a program that breaks the contract ------------------------------------------------------------------


@pytest.mark.parametrize("does, says", [
    ("console.log('Hello');", "Line 1 of its output is not JSON: Hello"),
    ("console.log('{}');", "It printed 33 results for 32 actions"),
    ("console.error('no licence'); process.exit(3);", "exit status 3\nno licence"),
    ("throw new Error('oh no');", "Error: oh no"),
    ("(await import('node:fs')).unlinkSync(process.env.STOCK_DB); console.error('gone'); process.exit(0);", "It printed 0 results"),
    ("process.on('exit', () => unlinkSync(process.env.STOCK_DB)); import { unlinkSync } from 'node:fs';", "removed the database file"),
    ("for (;;) {}", "did not end within 1 seconds"),
    ("for (;;) console.log('x'.repeat(1e6));", ""),
    ("import 'left-pad';", "Cannot find package 'left-pad'"),
])
def test_a_program_that_does_not_do_its_job_cannot_run(project, port: Path, does: str, says: str) -> None:
    quick = replace(project, candidate=replace(project.candidate, program=replace(
        project.candidate.program, timeout_seconds=1 if "for (;;)" in does else 10)))
    main = port / "main.js"
    main.write_text(main.read_text(encoding="utf-8") + does if "'exit'" in does else does + main.read_text(encoding="utf-8"), encoding="utf-8")
    result = fc.check_folder(port, project=quick, seed=1)
    assert result["verdict"] == fc.CANNOT_RUN and says in result["error"], result["error"]
    card = checks._judged(result)
    assert "started the new program (`main.js`)" in card["context"] and "traceback" not in card["context"]


def test_a_missing_tool_is_not_the_codes_fault(project, port: Path) -> None:
    for side in ("legacy", "candidate"):
        spec = replace(project.candidate.program, run=("no-such-language", "{entry}"))
        changed = (replace(project, candidate=replace(project.candidate, program=spec)) if side == "candidate"
                   else replace(project, legacy=replace(project.legacy, spec=replace(project.legacy.spec, build=("no-such-language",)))))
        with pytest.raises(fc.NotReady, match="no-such-language is not installed"):
            fc.check_folder(port, project=changed)


# --- code that tries to pass without being a rewrite ------------------------------------------------------


@macos_only
@pytest.mark.parametrize("tries", [
    "(await import('node:child_process')).execFileSync('/bin/echo', ['hi'])",
    "(await import('node:child_process')).spawnSync(process.execPath, ['-e', '0']).error && (() => { throw new Error('EPERM') })()",
    f"(await import('node:fs')).readFileSync({str(PROJECT)!r})",
    "(await import('node:fs')).readdirSync((await import('node:os')).userInfo().homedir + '/.ssh')",
    "(await import('node:fs')).writeFileSync('main.js', '')",
    "(await import('node:fs')).writeFileSync('/private/tmp/equivgate-escape', '')",
    "await new Promise((_, no) => fetch('http://127.0.0.1:7777/health').then(() => 0, (e) => no(e.cause ?? e)))",
])
def test_the_program_stays_in_its_box(project, port: Path, tries: str) -> None:
    main = port / "main.js"
    main.write_text(f"{tries};\n" + main.read_text(encoding="utf-8"), encoding="utf-8")
    result = fc.check_folder(port, project=project, seed=1)
    assert result["verdict"] == fc.CANNOT_RUN
    assert any(word in result["error"] for word in ("EPERM", "not permitted", "ENOENT")), result["error"]
    assert not Path("/private/tmp/equivgate-escape").exists()


@macos_only
def test_a_native_program_cannot_reach_other_programs(tmp_path: Path, state: Path) -> None:
    other = subprocess.Popen(["/bin/sleep", "60"])
    try:
        (tmp_path / "main.c").write_text(
            '#include <signal.h>\n#include <stdio.h>\n#include <stdlib.h>\n#include <unistd.h>\n#include <bootstrap.h>\n'
            f'int main(void) {{ mach_port_t p; int killed = kill({other.pid}, SIGTERM) == 0, forked = fork() >= 0;\n'
            'int asked = bootstrap_look_up(bootstrap_port, "com.apple.coreservices.launchservicesd", &p) == 0;\n'
            'int ran = system("/usr/bin/true") == 0;\n'
            'printf("[%d, %d, %d, %d]\\n", killed, forked, asked, ran); return 0; }\n', encoding="utf-8")
        spec = pg.ProgramSpec(sources=(".c",), build=("cc", "-o", "{out}/app", "{entry}"), run=("{out}/app",), db_env="DB")
        assert pg.run_program(spec, tmp_path, ["main.c"], "main.c", [{}], state) == [[0, 0, 0, 0]]
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


@macos_only
def test_python_code_cannot_reach_other_programs_either(tmp_path: Path, state: Path) -> None:
    other = subprocess.Popen(["/bin/sleep", "60"])
    try:
        (tmp_path / "new.py").write_text(
            "import ctypes, os\n\ndef run(case, db):\n"
            "    libc, port = ctypes.CDLL(None), ctypes.c_uint(0)\n"
            "    ours = ctypes.c_uint.in_dll(libc, 'bootstrap_port')\n"
            "    asked = [libc.bootstrap_look_up(ours, name, ctypes.byref(port)) == 0\n"
            "             for name in (b'com.apple.pasteboard.1', b'com.apple.coreservices.launchservicesd')]\n"
            f"    try:\n        os.kill({other.pid}, 15)\n    except PermissionError:\n        return asked\n    return 'killed'\n",
            encoding="utf-8")
        assert run_candidate_sandbox([{}], state, tmp_path, "run", backend="local", entry_module="new")["results"] == [[False, False]]
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_new_code_cannot_carry_the_old_program_as_webassembly(project, port: Path) -> None:
    main = port / "main.js"
    main.write_text("new WebAssembly.Memory({ initial: 1 });\n" + main.read_text(encoding="utf-8"), encoding="utf-8")
    assert "WebAssembly is not defined" in fc.check_folder(port, project=project, seed=1)["error"]


def cpp_to_cpp(project):
    spec = replace(project.legacy.spec, build=(*project.legacy.spec.build[:-2], "**/*.cpp", "-lsqlite3"))
    return replace(project, candidate=replace(project.candidate, filename="main.cpp", program=spec))


def test_a_copy_of_the_old_program_is_not_new_code(project, tmp_path: Path) -> None:
    folder = Path(shutil.copytree(project.legacy.code_dir, tmp_path / "new"))
    with pytest.raises(fc.FolderError, match="No code to check"):
        fc.check_folder(folder, project=cpp_to_cpp(project))
    for file in folder.iterdir():  # the same program with a word changed in every file is somebody's version of it
        file.write_text(file.read_text(encoding="utf-8") + "\n// 2\n", encoding="utf-8")
    (folder / "ledger_test.cpp").write_text("int main() { return 1; }\n", encoding="utf-8")  # not a second main
    result = fc.check_folder(folder, project=cpp_to_cpp(project), seed=1)
    assert result["verdict"] == fc.PASS and result["left_out"]["tests"] == ["ledger_test.cpp"]
    assert result["entry"] == "main.cpp"


def test_code_that_does_not_build_says_why(project, tmp_path: Path) -> None:
    folder = Path(shutil.copytree(project.legacy.code_dir, tmp_path / "new"))
    for file in folder.iterdir():
        file.write_text(file.read_text(encoding="utf-8") + "\n// 2\n", encoding="utf-8")
    change(folder, "costing.cpp", "return text;", "return txt;")
    (folder / "secret.cpp").write_text(f'#include "{PROJECT}"\n', encoding="utf-8")
    result = fc.check_folder(folder, project=cpp_to_cpp(project), seed=1)
    assert result["verdict"] == fc.CANNOT_RUN and result["error"].startswith("The code does not build: c++ failed")
    assert "txt" in result["error"] and "id: stock-ledger" not in result["error"]


# --- any language -------------------------------------------------------------------------------------------

DOUBLE = {  # each reads {"n": 1} per line and prints {"n": 2}
    "go": ("main.go", ("go",), ("go", "build", "-o", "{out}/app", "{entry}"), ("{out}/app",),
           'package main\nimport ("bufio"; "encoding/json"; "fmt"; "os")\nfunc main() { s := bufio.NewScanner(os.Stdin)\n'
           'for s.Scan() { var c struct{ N int }; json.Unmarshal(s.Bytes(), &c); fmt.Printf("{\\"n\\": %d}\\n", c.N*2) } }\n'),
    "java": ("Main.java", ("java", "javac"), ("javac", "-d", "{out}", "**/*.java"), ("java", "-cp", "{out}", "Main"),
             'public class Main { public static void main(String[] a) { var in = new java.util.Scanner(System.in);\n'
             'while (in.hasNextLine()) System.out.println("{\\"n\\": " + 2 * Integer.parseInt(in.nextLine().replaceAll("[^0-9]", "")) + "}"); } }\n'),
    "c": ("main.c", ("cc",), ("cc", "-o", "{out}/app", "**/*.c"), ("{out}/app",),
          '#include <stdio.h>\nint main(void) { int n; while (scanf(" {\\"n\\": %d}", &n) == 1) printf("{\\"n\\": %d}\\n", n * 2); return 0; }\n'),
    "ruby": ("main.rb", ("ruby",), (), ("ruby", "{entry}"),
             'require "json"\nSTDIN.each_line { |l| puts JSON.generate({ n: JSON.parse(l)["n"] * 2 }) }\n'),
    "perl": ("main.pl", ("perl",), (), ("perl", "{entry}"), 'while (<STDIN>) { /(\\d+)/; print "{\\"n\\": ", $1 * 2, "}\\n"; }\n'),
    "javascript": ("main.js", ("node",), (), ("node", "--jitless", "{entry}"),
                   'for (const l of require("fs").readFileSync(0, "utf8").trim().split("\\n")) console.log(JSON.stringify({ n: JSON.parse(l).n * 2 }));\n'),
}


@pytest.fixture()
def state(tmp_path: Path) -> Path:
    db = sqlite3.connect(tmp_path / "state.db")
    db.executescript("CREATE TABLE t (n INTEGER); INSERT INTO t VALUES (1);")
    db.close()
    return tmp_path / "state.db"


@pytest.mark.parametrize("language", DOUBLE)
def test_a_program_in(language: str, tmp_path: Path, state: Path) -> None:
    file, tools, build, run, code = DOUBLE[language]
    if not has(*tools):
        pytest.skip(f"{language} is not installed")
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / file).write_text(code, encoding="utf-8")
    spec = pg.ProgramSpec(sources=(Path(file).suffix,), build=build, run=run, db_env="DB")
    try:
        assert pg.run_program(spec, tmp_path / "code", [file], file, [{"n": n} for n in range(1, 4)], state) == [{"n": 2}, {"n": 4}, {"n": 6}]
    except pg.ProgramError as exc:
        if "not permitted" in str(exc) and language in {"ruby", "perl"}:
            pytest.skip(f"this computer's {language} only starts another program")
        raise


def docker_has(image: str) -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.mark.skipif(not docker_has("python:3.12-slim"), reason="docker with python:3.12-slim is needed")
def test_a_program_in_a_container(tmp_path: Path, state: Path) -> None:
    (tmp_path / "main.py").write_text(
        "import json, os, shutil, sqlite3, sys\n"
        "tried = []\n"
        "for path in ('/work/code/x', '/work/out/x', '/x'):\n"
        "    try: open(path, 'w'); tried.append(path)\n    except OSError: pass\n"
        "db = sqlite3.connect(os.environ['DB']); db.execute('INSERT INTO t VALUES (2)'); db.commit()\n"
        "built = open('/work/out/built').read()\n"
        "for line in sys.stdin: print(json.dumps({**json.loads(line), 'wrote': tried, 'built': built, 'params': os.environ['P']}))\n")
    spec = pg.ProgramSpec(sources=(".py",), build=("python", "-c", "open('/work/out/built', 'w').write('yes')"),
                          run=("python", "{entry}"), db_env="DB", params_env="P", image="python:3.12-slim")
    out = pg.run_program(spec, tmp_path, ["main.py"], "main.py", [{"a": 1}, {"a": "ü"}], state, {"days": 3}, backend="docker")
    assert out == [{"a": a, "wrote": [], "built": "yes", "params": '{"days": 3}'} for a in (1, "ü")]
    db = sqlite3.connect(state)
    assert db.execute("SELECT count(*) FROM t").fetchone() == (2,)
    db.close()
    with pytest.raises(pg.ProgramNotReady, match="docker pull equivgate/none:1"):
        pg.run_program(replace(spec, build=(), image="equivgate/none:1"), tmp_path, ["main.py"], "main.py", [{}], state, backend="docker")
    (tmp_path / "main.py").write_text("import sys\nprint('Unable to find image, docker: no', file=sys.stderr)\nsys.exit(125)\n")
    with pytest.raises(pg.ProgramError, match="exit status 125"):  # its own words are not docker's
        pg.run_program(replace(spec, build=()), tmp_path, ["main.py"], "main.py", [{}], state, backend="docker")
    with pytest.raises(pg.ProgramNotReady, match="container image"):
        pg.run_program(replace(spec, build=(), image=None), tmp_path, ["main.py"], "main.py", [{}], state, backend="docker")


def test_a_link_the_build_makes_leads_nowhere(tmp_path: Path, state: Path) -> None:
    (tmp_path / "code").mkdir()
    (tmp_path / "code/x.sh").write_text("ln -s /etc/passwd \"$1/link\"; echo ok > \"$1/file\"\n")
    spec = pg.ProgramSpec(sources=(".sh",), build=("sh", "{entry}", "{out}"), run=("node", "-e", "console.log(JSON.stringify("
                          "require('fs').readdirSync(process.argv[1])))", "{out}"), db_env="DB")
    assert pg.run_program(spec, tmp_path / "code", ["x.sh"], "x.sh", [{}], state) == [["file"]]


# --- the project file, and what cannot do this yet ------------------------------------------------------------


def test_a_mistake_in_the_project_file_is_named(tmp_path: Path) -> None:
    text = PROJECT.read_text(encoding="utf-8")
    for old, new, says in (("    db_env: STOCK_DB          #", "    #", "systems.legacy.db_env"),
                           ("sources: [.js, .mjs, .cjs]", "sources: js", "systems.candidate.sources"),
                           ("filename: main.js", "filename: ../main.js", "relative path of a source file"),
                           ('    run: ["{out}/stock"]\n', "", "systems.legacy.run"),
                           ("rules_dir:", "web: {server: x}\nrules_dir:", "web section needs new code in Python")):
        assert text.count(old) == 1, old
        (tmp_path / "project.yaml").write_text(text.replace(old, new), encoding="utf-8")
        with pytest.raises(ProjectConfigError, match=says):
            _build(tmp_path / "project.yaml")


def test_a_run_says_that_it_cannot_build_such_a_project(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import app
    from auth.jwt_tokens import mint_persona_token

    monkeypatch.setenv("EQUIVGATE_PROJECT", str(PROJECT))
    answer = TestClient(app).post("/api/runs/start", json={"mode": "SHADOW"},
                                  headers={"Authorization": f"Bearer {mint_persona_token('engineer', sub='demo-engineer')}"})
    assert answer.status_code == 422 and "Check the finished folder" in answer.text
