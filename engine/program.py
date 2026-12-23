"""Runs one version of a system that is a command-line program, in any language.

The program reads one JSON object (a case) per line on standard input and prints one JSON object (its result) per line
on standard output, in the same order; anything else it wants to say goes to standard error. It finds its SQLite
database under the path in one environment variable. That is the whole contract, and it is the legacy program's own
command line: a rewrite that keeps the command line working needs to know nothing about EquivGate.

project.yaml says how to build and start it (``ProgramSpec``). Those commands are ours; only the source files come from
whoever wrote the code. Both steps run in the sandbox of ``engine.sandbox_runner``:

* build: no network, and nothing can be written but the build's own folder;
* run: also no second program, and neither the code nor the built program can be changed. New code could otherwise
  bring the legacy program along and run that.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import uuid
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from control import settings
from engine import sandbox_runner as sandbox

CODE, OUT, STATE = "code", "out", "state"  # the folders of one run; only STATE can be written while the program runs
BUILD_SECONDS = 180
RUN_SECONDS = 10
MAX_BUILDS = 8
TOOL_PATH = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/local/go/bin", "/usr/bin", "/bin")


class ProgramError(RuntimeError):
    """The program does not build, stops with an error or breaks the contract."""


class ProgramNotReady(RuntimeError):
    """This computer cannot build or run it, whatever the code is."""


@dataclass(frozen=True)
class ProgramSpec:
    """How to build and start a program. In the commands ``{entry}`` is the entry file, ``{out}`` the folder for what
    the build makes, and an argument with a ``*`` stands for every source file it matches."""

    sources: tuple[str, ...]  # suffixes of the files that are code, e.g. (".cpp", ".hpp")
    run: tuple[str, ...]
    db_env: str
    build: tuple[str, ...] = ()
    params_env: str | None = None  # receives the parameters of approved rules, as a JSON object
    image: str | None = None  # the container both steps run in with the docker sandbox
    timeout_seconds: int = RUN_SECONDS

    @property
    def needs_entry(self) -> bool:
        return any("{entry}" in part for part in (*self.build, *self.run))

    def is_source(self, name: str) -> bool:
        return Path(name).suffix in self.sources

    @classmethod
    def from_config(cls, config: Mapping[str, Any], where: str) -> "ProgramSpec":
        def words(key: str, required: bool) -> tuple[str, ...]:
            value = config.get(key) or []
            if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value) or (required and not value):
                raise ValueError(f"{where}.{key} must be a list of words" + (", and it is needed" if required else ""))
            return tuple(value)

        sources = words("sources", True)
        if not all(s.startswith(".") and len(s) > 1 for s in sources):
            raise ValueError(f"{where}.sources must be file endings such as .cpp")
        db_env, params_env = config.get("db_env"), config.get("params_env")
        if not isinstance(db_env, str) or not db_env.isidentifier() or not (params_env is None or str(params_env).isidentifier()):
            raise ValueError(f"{where}.db_env must name the environment variable that holds the database's path")
        return cls(sources=sources, run=words("run", True), build=words("build", False), db_env=db_env, params_env=params_env,
                   image=config.get("image"), timeout_seconds=int(config.get("timeout_seconds") or RUN_SECONDS))


# --- the commands ---------------------------------------------------------------------------------------


def _tool(name: str) -> str:
    """Where a compiler or interpreter really is on this computer."""
    if "/" in name:
        found = name if os.access(name, os.X_OK) else None
    elif name == "node" and os.getenv("EQUIVGATE_NODE"):
        found = shutil.which(os.environ["EQUIVGATE_NODE"])
    else:
        found = shutil.which(name, path=os.pathsep.join([*_tool_dirs(), os.environ.get("PATH", ""), *TOOL_PATH]))
        if found and sys.platform == "darwin" and name in {"java", "javac"} and os.path.realpath(found).startswith("/usr/bin/"):
            home = subprocess.run(["/usr/libexec/java_home"], capture_output=True, text=True, check=False).stdout.strip()
            found = shutil.which(name, path=f"{home}/bin") if home else None  # /usr/bin/java only starts the real one
    if not found:
        raise ProgramNotReady(f"{name} is not installed on this computer, or EquivGate cannot find it "
                              "(EQUIVGATE_TOOL_DIRS can name more folders to look in)")
    return found


def _tool_dirs() -> list[str]:
    """Folders of tools the owner of this computer lets the sandbox read, also inside the home folder."""
    return [os.path.realpath(os.path.expanduser(d)) for d in (os.getenv("EQUIVGATE_TOOL_DIRS") or "").split(os.pathsep) if d]


def _filled(command: Sequence[str], files: Sequence[str], entry: str, out: str) -> list[str]:
    words: list[str] = []
    for word in command:
        if "*" in word:
            # "./" keeps a file name from being read as an option of the compiler
            matching = [f"./{f}" for f in files if Path(f).match(word.removeprefix("**/"))]
            if not matching:
                raise ProgramError(f"There is no {word} among the code")
            words += matching
        else:
            words.append(word.replace("{entry}", f"./{entry}").replace("{out}", out))
    return words


# --- the sandbox ----------------------------------------------------------------------------------------


def _profile(work: str, tool: str, building: bool) -> str:
    q, tool = sandbox._sbpl_quote, os.path.realpath(tool)
    home, root = os.path.realpath(os.path.expanduser("~")), os.path.realpath(sandbox.ROOT_DIR)
    readable = [work, *_tool_dirs()]
    install = os.path.dirname(os.path.dirname(tool))
    if install.endswith("/Contents/Home"):  # a Java installation, which macOS also keeps in the home folder
        readable.append(install)
    lines = [
        "(version 1)", "(allow default)", "(deny network*)", "(deny file-write*)",
        f'(deny file-read-data (subpath {q(home)}) (subpath {q(root)}) (subpath "/private/var/folders") '
        '(subpath "/private/tmp") (subpath "/Volumes"))',
        *(f"(allow file-read* file-read-data (subpath {q(path)}))" for path in readable),
        f"(allow file-write* (subpath {q(os.path.join(work, OUT if building else STATE))}))",
        '(allow file-write* (literal "/dev/null"))',
    ]
    if not building:
        # Programs in any language can call the system directly: none may reach another program or ask macOS to start one.
        lines += ["(deny signal)", "(allow signal (target self))", "(deny mach-lookup)", "(deny appleevent-send)", "(deny job-creation)",
                  "(deny process-fork)", "(deny process-exec*)", f"(allow process-exec* (literal {q(tool)}))",
                  f"(deny file-map-executable (subpath {q(os.path.join(work, STATE))}))"]
    return "\n".join(lines)


def _limits(cpu_seconds: int) -> None:
    import resource

    for what, value in ((resource.RLIMIT_CPU, cpu_seconds), (resource.RLIMIT_FSIZE, sandbox.MAX_OUTPUT_FILE_BYTES),
                        (resource.RLIMIT_NOFILE, sandbox.MAX_OPEN_FILES), (resource.RLIMIT_CORE, 0)):
        try:
            resource.setrlimit(what, (value, value))
        except (ValueError, OSError):
            pass


def _container(work: str, name: str, image: str, env: Mapping[str, str], building: bool) -> list[str]:
    inside = sandbox.CONTAINER_WORKDIR
    command = sandbox.docker_base(name)
    for folder, mode in ((CODE, "ro"), (OUT, "rw" if building else "ro"), *(() if building else ((STATE, "rw"),))):
        command += ["-v", f"{work}/{folder}:{inside}/{folder}:{mode}"]
    for key, value in env.items():
        command += ["--env", f"{key}={value}"]
    # An image is only ever fetched by a person: this computer must not download what a check happens to name.
    return [*command, "-w", f"{inside}/{CODE}", "--pull", "never", image]


def _start(spec: ProgramSpec, command: list[str], work: str, env: dict[str, str], seconds: int, given: str,
           building: bool, backend: str) -> tuple[int | None, str, str]:
    """Exit status (None: it took too long), output and messages. Both go to files, whose size is limited."""
    name = f"equivgate-prg-{uuid.uuid4().hex[:12]}"
    if backend == "docker":
        if not spec.image:
            raise ProgramNotReady("The project does not name the container image (image) this program needs with the docker sandbox")
        # Asked before the start: afterwards the program's own words could pass for docker's.
        found = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", spec.image], env=sandbox.docker_env(),
                               capture_output=True, text=True, check=False)
        if found.returncode != 0:
            raise ProgramNotReady(f"Docker cannot use the image {spec.image}: {found.stderr.strip()[-600:]}\n"
                                  f"If it is missing, get it with: docker pull {spec.image}")
        command = [*_container(work, name, spec.image, env, building), *command]
        cwd, env, limit = work, sandbox.docker_env(), seconds + 20
    else:
        built = command[0].startswith(work)
        command = [command[0] if built else _tool(command[0]), *command[1:]]
        if sys.platform == "darwin" and shutil.which("sandbox-exec"):
            command = ["/usr/bin/sandbox-exec", "-p", _profile(work, command[0], building), *command]
        cwd, limit = os.path.join(work, CODE), seconds
    with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as said, tempfile.TemporaryFile() as noted:
        source.write(given.encode("utf-8", errors="surrogatepass"))
        source.seek(0)
        try:
            process = subprocess.Popen(command, cwd=cwd, env=env, stdin=source, stdout=said, stderr=noted, close_fds=True,
                                       start_new_session=True, preexec_fn=None if backend == "docker" else lambda: _limits(seconds + 1))
        except OSError as exc:
            if backend != "docker" and command[0].startswith(work):
                raise ProgramError(f"The built program does not start: {exc}") from exc
            raise ProgramNotReady(f"{command[0]} does not start: {exc}") from exc
        try:
            status: int | None = process.wait(limit)
        except subprocess.TimeoutExpired:
            status = None
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)  # also what a build left running
            except (ProcessLookupError, PermissionError):
                pass
            process.wait()
            if status is None and backend == "docker":
                subprocess.run(["docker", "kill", name], capture_output=True, check=False)

        def text(file: Any) -> str:
            file.seek(0)
            return file.read().decode("utf-8", errors="replace")

        output, messages = text(said), text(noted)
    return status, output, messages


# --- building -------------------------------------------------------------------------------------------

_builds: OrderedDict[str, Path] = OrderedDict()  # what the last builds made, by what they were made from
_building = threading.Lock()


@atexit.register
def _forget_builds() -> None:
    while _builds:
        shutil.rmtree(_builds.popitem()[1], ignore_errors=True)


def _only_plain_files(folder: Path) -> None:
    """A link could lead the next step to any file on this computer."""
    for here, folders, files in os.walk(folder):
        for name in (*folders, *files):
            path = Path(here, name)
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                path.unlink()


def _build_into(work: str, spec: ProgramSpec, files: Sequence[str], entry: str, backend: str) -> None:
    """Fill the OUT folder of ``work``, from an earlier build of the same code where there is one."""
    out = Path(work, OUT)
    if not spec.build:
        return
    made_from = hashlib.sha256(json.dumps([backend, spec.image, spec.build, entry, os.getenv("EQUIVGATE_TOOL_DIRS")]).encode())
    for rel in files:
        data = Path(work, CODE, rel).read_bytes()
        made_from.update(f"\0{rel}\0{len(data)}\0".encode() + data)
    key = made_from.hexdigest()
    with _building:
        kept = _builds.get(key)
        if kept is None:
            place = f"{sandbox.CONTAINER_WORKDIR}/{OUT}" if backend == "docker" else str(out)
            os.chmod(out, 0o777 if backend == "docker" else 0o755)
            env = {"HOME": place, "TMPDIR": place, "GOCACHE": f"{place}/.cache", "GO111MODULE": "off", "LANG": "C.UTF-8"}
            if backend != "docker":
                env["PATH"] = os.pathsep.join([*_tool_dirs(), *TOOL_PATH])
            status, output, messages = _start(spec, _filled(spec.build, files, entry, place), work, env, BUILD_SECONDS, "", True, backend)
            if status != 0:
                why = f"took longer than {BUILD_SECONDS} seconds" if status is None else "failed"
                raise ProgramError(f"The code does not build: {spec.build[0]} {why}\n{_short(messages + output)}")
            _only_plain_files(out)
            shutil.rmtree(out / ".cache", ignore_errors=True)
            kept = Path(tempfile.mkdtemp(prefix="equivgate-built-"))
            shutil.copytree(out, kept, dirs_exist_ok=True)
            _builds[key] = kept
            while len(_builds) > MAX_BUILDS:
                shutil.rmtree(_builds.popitem(last=False)[1], ignore_errors=True)
        else:
            _builds.move_to_end(key)
            shutil.copytree(kept, out, dirs_exist_ok=True)


# --- running --------------------------------------------------------------------------------------------


def _short(text: str, most: int = 1500) -> str:
    """Compilers say what is wrong first, programs last."""
    text = text.strip()
    return text if len(text) <= most else f"{text[:most // 2]}\n…\n{text[-most // 2:]}"


def _results(output: str, messages: str, cases: int) -> list[Any]:
    results = []
    for number, line in enumerate((line for line in output.split("\n") if line.strip()), 1):
        try:
            results.append(json.loads(line))
        except ValueError:
            raise ProgramError(f"Line {number} of its output is not JSON: {line.strip()[:200]}\n"
                               "Standard output is for one JSON result per action; messages belong on standard error.") from None
    if len(results) != cases:
        raise ProgramError(f"It printed {len(results)} results for {cases} actions\n{_short(messages)}".strip())
    return results


def run_program(spec: ProgramSpec, code_dir: Path, files: Sequence[str], entry: str, cases: Sequence[Mapping[str, Any]],
                state_path: Path, params: Mapping[str, Any] | None = None, backend: str | None = None) -> list[Any]:
    """The program's result for each case. ``state_path`` is replaced by the database the program left."""
    chosen = (backend or settings.sandbox_backend()).lower()
    refused = sandbox.backend_problem(chosen)
    if refused:
        raise ProgramNotReady(refused)
    if chosen == "docker" and shutil.which("docker") is None:
        raise ProgramNotReady("The docker sandbox is chosen, but docker is not installed")
    work = os.path.realpath(tempfile.mkdtemp(prefix="equivgate-prg-"))
    try:
        for folder in (CODE, OUT, STATE):
            os.makedirs(os.path.join(work, folder))
        for rel in files:
            target = Path(work, CODE, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(code_dir, rel), target)
        database = os.path.join(work, STATE, sandbox.STATE_FILE)
        shutil.copyfile(state_path, database)
        os.chmod(work, 0o755)
        if chosen == "docker":  # the container's user is nobody
            os.chmod(os.path.join(work, STATE), 0o777)
            os.chmod(database, 0o666)
        _build_into(work, spec, files, entry, chosen)
        base = sandbox.CONTAINER_WORKDIR if chosen == "docker" else work
        env = {spec.db_env: f"{base}/{STATE}/{sandbox.STATE_FILE}", "HOME": f"{base}/{STATE}", "TMPDIR": f"{base}/{STATE}",
               "LANG": "C.UTF-8", "TZ": "UTC"}
        if spec.params_env:
            env[spec.params_env] = json.dumps(dict(params or {}), sort_keys=True)
        given = "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases)
        status, output, messages = _start(spec, _filled(spec.run, files, entry, f"{base}/{OUT}"), work, env,
                                          spec.timeout_seconds, given, False, chosen)
        if status is None:
            raise ProgramError(f"The program did not end within {spec.timeout_seconds} seconds")
        if status != 0:
            how = f"signal {signal.Signals(-status).name}" if status < 0 else f"exit status {status}"
            raise ProgramError(f"The program stopped with {how}\n{_short(messages) or 'It gave no message.'}")
        results = _results(output, messages, len(cases))
        problem = sandbox._bring_back_state(os.path.join(work, STATE), Path(state_path))
        if problem:
            raise ProgramError(problem)
        return results
    finally:
        shutil.rmtree(work, ignore_errors=True)


@dataclass
class ProgramSystem:
    """A legacy or a new version of a system that is a program."""

    spec: ProgramSpec
    code_dir: Path
    entry: str
    id_field: str  # the results are in the order of the cases, so a program need not repeat which case it was
    params: dict[str, Any] = field(default_factory=dict)

    def source_files(self) -> list[Path]:
        return sorted(p for p in self.code_dir.rglob("*") if p.is_file() and not p.is_symlink()
                      and (self.spec.is_source(p.name) or p.suffix in sandbox.ASSET_SUFFIXES))

    def hash_entries(self) -> list[tuple[str, Path]]:
        return [(p.relative_to(self.code_dir).as_posix(), p) for p in self.source_files()]

    def with_params(self, extra: dict[str, Any]) -> "ProgramSystem":
        return replace(self, params={**self.params, **extra})

    def run(self, case: dict[str, Any], state: Any) -> Any:
        return self.run_batch([case], state)[0]

    def run_batch(self, cases: Sequence[dict[str, Any]], state: Any) -> list[Any]:
        from engine.plugins import SystemRunError

        try:
            results = run_program(self.spec, self.code_dir, [rel for rel, _ in self.hash_entries()], self.entry, cases,
                                  Path(state.location), self.params)
        except ProgramError as exc:
            raise SystemRunError(str(exc)) from exc
        return [{self.id_field: case[self.id_field], **result} if isinstance(result, dict) else result
                for case, result in zip(cases, results, strict=True)]

    def run_batch_with_coverage(self, cases: Sequence[dict[str, Any]], state: Any) -> tuple[list[Any], set[Any], set[Any]]:
        """No lines: which of them ran is not measured for programs."""
        return self.run_batch(cases, state), set(), set()
