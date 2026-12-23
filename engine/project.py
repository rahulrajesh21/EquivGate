"""Project config: which plug-ins and config a deployment verifies against.

The active project is the YAML file named by EQUIVGATE_PROJECT, or the only plugins/*/project.yaml
when exactly one plug-in is installed. It names the legacy system, the candidate contract, the state adapter, the input
sets, the comparison spec, coverage partitions, the rule registry and the generator's briefs.
Its hash (config plus every rule file) is pinned into each run, so evidence always says which
configuration it was produced under.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from engine.comparison import ComparisonSpec
from engine.plugins import (
    FixtureInputSource,
    JavaMethodSystem,
    LegacyWithParamsOracle,
    NodeFunctionSystem,
    PythonFunctionSystem,
    SandboxedPythonSystem,
    SqliteFileState,
    import_object,
)
from engine.program import ProgramSpec, ProgramSystem
from engine.rules import Rule, load_rules


ROOT_DIR = Path(__file__).resolve().parent.parent
PLUGINS_DIR = ROOT_DIR / "plugins"


class ProjectConfigError(ValueError):
    pass


@dataclass(frozen=True)
class CandidateContract:
    filename: str  # the entry module's path inside the candidate, e.g. modern_engine.py or modern/engine.py
    entrypoint: str
    signature: str
    template: Path | None
    layout: tuple[dict[str, Any], ...] = ()  # optional guidance: which legacy files become which modules
    program: ProgramSpec | None = None  # the new version is a program in another language; `entrypoint` is then empty

    @property
    def entry_module(self) -> str:
        if self.program:
            return ""
        parts = self.filename.removesuffix(".py").split("/")
        return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


@dataclass(frozen=True)
class WebApp:
    """A legacy system with no function to call: its web server and what it shows are all there is to compare."""

    code_dir: Path | None = None

    def hash_entries(self) -> list[tuple[str, Path]]:
        return []


@dataclass
class Project:
    path: Path
    config: dict[str, Any]
    rules: dict[str, Rule]
    sha256: str
    legacy: PythonFunctionSystem | JavaMethodSystem | NodeFunctionSystem | ProgramSystem | WebApp
    candidate: CandidateContract
    state: SqliteFileState
    inputs: FixtureInputSource | None  # None, like the oracle, for a web app: it has no cases
    oracle: LegacyWithParamsOracle | None
    comparison: ComparisonSpec
    baseline_path: Path
    generator: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return str(self.config["id"])

    @property
    def title(self) -> str:
        return str(self.config.get("title", self.id))

    @property
    def case_id_field(self) -> str:
        return str(self.config["case"]["id_field"])

    @property
    def case_noun(self) -> str:
        return str(self.config["case"].get("noun", "case"))

    @property
    def coverage(self) -> dict[str, Any]:
        return self.config.get("coverage") or {}

    @property
    def approver_label(self) -> str:
        return str((self.config.get("approvals") or {}).get("approver_label", "Approver"))

    @property
    def folder_only(self) -> bool:
        """Runs, with their swarm and certificates, know Python candidates and three kinds of legacy system. A program in
        any other language, and an app that is only a web app, is checked as a finished folder (control/folder_check.py)."""
        return self.candidate.program is not None or isinstance(self.legacy, (ProgramSystem, WebApp))

    @property
    def web_only(self) -> bool:
        return isinstance(self.legacy, WebApp)

    def candidate_system(self, code_path: Path) -> SandboxedPythonSystem | ProgramSystem:
        """code_path: a directory holding the candidate's modules, or the entry module alone."""
        if self.candidate.program:
            return ProgramSystem(self.candidate.program, Path(code_path), self.candidate.filename, self.case_id_field)
        return SandboxedPythonSystem(Path(code_path), self.candidate.entrypoint, entry_module=self.candidate.entry_module)

    def case_key_tables(self) -> dict[str, str]:
        """table -> column holding the case id, for tables whose rows each belong to one case."""
        return {name: spec["case_key"] for name, spec in self.state.tables.items() if spec.get("case_key")}

    def required_boundary_cases(self, rule_ids: list[str] | None = None) -> dict[str, list[Any]]:
        required: dict[str, list[Any]] = {}
        for rule in self.rules.values():
            if rule_ids is not None and rule.id not in rule_ids:
                continue
            if rule.boundary_field:
                values = required.setdefault(rule.boundary_field, [])
                values.extend(v for v in rule.boundary_values if v not in values)
        return {f: sorted(v) for f, v in required.items()}

    def rule(self, rule_id: str) -> Rule:
        if rule_id not in self.rules:
            raise KeyError(f"Unknown rule '{rule_id}'. Known rules: {sorted(self.rules)}")
        return self.rules[rule_id]

    def seed(self) -> None:
        ref = (self.config.get("state") or {}).get("seed")
        if ref:
            import_object(ref)()

    def resolve(self, relative: str | Path) -> Path:
        path = Path(relative)
        return path if path.is_absolute() else ROOT_DIR / path

    def public_summary(self) -> dict[str, Any]:
        """What any authenticated user may know about the project (no case data)."""
        return {
            "id": self.id,
            "title": self.title,
            "sha256": self.sha256,
            "case": {"id_field": self.case_id_field, "noun": self.case_noun,
                     "noun_plural": self.config["case"].get("noun_plural", f"{self.case_noun}s")},
            "candidate": {"filename": self.candidate.filename, "signature": self.candidate.signature,
                          "entry_module": self.candidate.entry_module, "layout": list(self.candidate.layout)},
            "comparison": {"fields": sorted(self.comparison.output_fields), "drift_field": self.comparison.drift_field},
            "state_tables": sorted(self.state.tables),
            "rules": [r.summary() for r in self.rules.values()],
            "approver_label": self.approver_label,
        }


def _require(config: dict[str, Any], dotted: str) -> Any:
    node: Any = config
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ProjectConfigError(f"Project config is missing '{dotted}'")
        node = node[part]
    return node


def _program(config: dict[str, Any], where: str) -> ProgramSpec:
    try:
        return ProgramSpec.from_config(config, where)
    except ValueError as exc:
        raise ProjectConfigError(str(exc)) from exc


def _project_hash(config: dict[str, Any], rules: dict[str, Rule]) -> str:
    material = {"config": config, "rules": {rid: r.sha256 for rid, r in sorted(rules.items())}}
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode()).hexdigest()


def _build_web_app(path: Path, config: dict[str, Any]) -> Project:
    for key in ("id", "web.server", "state.baseline", "state.tables"):
        _require(config, key)
    config.setdefault("case", {"id_field": "id"})
    return Project(
        path=path, config=config, rules={}, sha256=_project_hash(config, {}),
        legacy=WebApp((ROOT_DIR / config["web"]["server"]).parent),
        candidate=CandidateContract(filename="", entrypoint="", signature="a web server in Python", template=None),
        state=SqliteFileState(config["state"]["tables"]),
        inputs=None, oracle=None, comparison=ComparisonSpec.from_config({"outputs": {"fields": {}}}),
        baseline_path=ROOT_DIR / config["state"]["baseline"],
    )


def _build(path: Path) -> Project:
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if ((config.get("systems") or {}).get("legacy") or {}).get("type") == "web_app":
        return _build_web_app(path, config)
    for key in ("id", "case.id_field", "systems.legacy", "systems.candidate.filename",
                "state.baseline", "state.tables", "inputs.train",
                "inputs.holdout_generator", "comparison.outputs.fields", "rules_dir"):
        _require(config, key)
    legacy_type = config["systems"]["legacy"].get("type", "python_function")
    if legacy_type not in {"python_function", "java_method", "node_function", "program"}:
        raise ProjectConfigError(
            f"Adapter type '{legacy_type}' is not available in this build "
            f"(expected python_function, java_method, node_function, or program)"
        )
    for sys_type, expected in ((config["systems"]["candidate"].get("type", "sandboxed_python"), ("sandboxed_python", "program")),
                               (config["state"].get("type", "sqlite_file"), ("sqlite_file",))):
        if sys_type not in expected:
            raise ProjectConfigError(f"Adapter type '{sys_type}' is not available in this build (expected {' or '.join(expected)})")
    new_program = config["systems"]["candidate"].get("type") == "program"
    if new_program and config.get("web"):
        raise ProjectConfigError("The web section needs new code in Python: other servers cannot be compared yet")
    if not new_program:
        _require(config, "systems.candidate.entrypoint")

    def resolve(p: str | None) -> Path | None:
        return (ROOT_DIR / p) if p else None

    legacy_cfg = config["systems"]["legacy"]
    legacy: PythonFunctionSystem | JavaMethodSystem | NodeFunctionSystem | ProgramSystem
    if legacy_type == "program":
        for key in ("systems.legacy.code_dir", "systems.legacy.filename"):
            _require(config, key)
        legacy = ProgramSystem(_program(legacy_cfg, "systems.legacy"), ROOT_DIR / legacy_cfg["code_dir"],
                               str(legacy_cfg["filename"]), str(config["case"]["id_field"]),
                               dict(legacy_cfg.get("params") or {}))
    elif legacy_type == "java_method":
        for key in ("systems.legacy.main_class", "systems.legacy.method", "systems.legacy.code_dir"):
            _require(config, key)
        code_dir = resolve(legacy_cfg.get("code_dir"))
        if code_dir is None:
            raise ProjectConfigError("Project config is missing 'systems.legacy.code_dir'")
        legacy = JavaMethodSystem(
            main_class=legacy_cfg["main_class"],
            method=legacy_cfg["method"],
            code_dir=code_dir,
            params=dict(legacy_cfg.get("params") or {}),
        )
    elif legacy_type == "node_function":
        for key in ("systems.legacy.module", "systems.legacy.function", "systems.legacy.code_dir"):
            _require(config, key)
        code_dir = resolve(legacy_cfg.get("code_dir"))
        if code_dir is None:
            raise ProjectConfigError("Project config is missing 'systems.legacy.code_dir'")
        legacy = NodeFunctionSystem(
            module=legacy_cfg["module"],
            function=legacy_cfg["function"],
            code_dir=code_dir,
            params=dict(legacy_cfg.get("params") or {}),
        )
    else:
        for key in ("systems.legacy.module", "systems.legacy.function"):
            _require(config, key)
        legacy = PythonFunctionSystem(
            module=legacy_cfg["module"], function=legacy_cfg["function"], params=dict(legacy_cfg.get("params") or {}),
            code_dir=resolve(legacy_cfg.get("code_dir")),
        )
    cand = config["systems"]["candidate"]
    filename = str(cand["filename"])
    parts = filename.split("/")
    program = _program(cand, "systems.candidate") if new_program else None
    if program:
        if filename.startswith("/") or ".." in parts or not program.is_source(filename):
            raise ProjectConfigError(f"systems.candidate.filename '{filename}' must be a relative path of a source file")
    elif (not filename.endswith(".py") or filename.startswith("/")
            or not all(p.isidentifier() for p in [*parts[:-1], parts[-1].removesuffix(".py")])):
        raise ProjectConfigError(
            f"systems.candidate.filename '{filename}' must be a relative .py path of importable names"
        )
    layout = cand.get("layout") or []
    if not isinstance(layout, list) or not all(isinstance(item, dict) for item in layout):
        raise ProjectConfigError("systems.candidate.layout must be a list of mappings")
    rules = load_rules(ROOT_DIR / config["rules_dir"])
    return Project(
        path=path,
        config=config,
        rules=rules,
        sha256=_project_hash(config, rules),
        legacy=legacy,
        candidate=CandidateContract(
            filename=filename, entrypoint="" if program else cand["entrypoint"],
            signature=str(cand.get("signature") or ("a program that reads one JSON action per line and prints one JSON result per line"
                                                    if program else f"{cand['entrypoint']}(case, state_path)")),
            program=program,
            template=resolve(cand.get("template")),
            layout=tuple(dict(item) for item in layout),
        ),
        state=SqliteFileState(config["state"]["tables"]),
        inputs=FixtureInputSource(ROOT_DIR / config["inputs"]["train"], config["inputs"]["holdout_generator"]),
        oracle=LegacyWithParamsOracle(legacy),
        comparison=ComparisonSpec.from_config(config["comparison"]),
        baseline_path=ROOT_DIR / config["state"]["baseline"],
        generator=dict(config.get("generator") or {}),
    )


_CACHE: dict[Path, tuple[float, Project]] = {}
_LOCK = threading.Lock()


def project_path() -> Path:
    configured = os.getenv("EQUIVGATE_PROJECT")
    if configured:
        path = Path(configured)
        return (path if path.is_absolute() else ROOT_DIR / path).resolve()
    installed = sorted(PLUGINS_DIR.glob("*/project.yaml"))
    if len(installed) == 1:
        return installed[0].resolve()
    raise ProjectConfigError(
        "Set EQUIVGATE_PROJECT to the project config to verify against. Installed: "
        + (", ".join(str(p.relative_to(ROOT_DIR)) for p in installed) or "none")
    )


def load_project(path: str | Path | None = None) -> Project:
    """The active project (reloaded when its config file changes)."""
    resolved = Path(path).resolve() if path else project_path()
    mtime = resolved.stat().st_mtime
    with _LOCK:
        cached = _CACHE.get(resolved)
        if cached and cached[0] == mtime:
            return cached[1]
        project = _build(resolved)
        _CACHE[resolved] = (mtime, project)
        return project
