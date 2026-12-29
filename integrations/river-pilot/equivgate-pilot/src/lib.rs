//! EquivGate extension module for River Pilot (Apache-2.0; see NOTICE).
//!
//! A thread carrying the `equivgate` flag, and every thread it spawns (the flag is inherited), runs as a
//! migration agent for one EquivGate run:
//!
//! * the lead thread decides how the work is split: `equivgate_inventory` shows it every legacy module (size,
//!   functions, imports), `equivgate_split` sends its packages to EquivGate, which only checks that every module
//!   has exactly one owner, and writes one folder per package for the children it spawns;
//! * it gets EquivGate's tools (see `Tool`). They read the run's `.equivgate.json` themselves, so the token never
//!   enters the model's context. Only the lead can split and submit, and a reviewer thread cannot write;
//! * its session is read-only (River Pilot then offers no shell and no edit tools: `allowed_builtin_tools` alone
//!   does not remove the harness's own `bash`, see ALLOWED_HOST_TOOLS) and keeps only the host tools a migration
//!   team needs (warps, plans, reminders, alerts, briefs); it writes code with `equivgate_write_file`, which
//!   writes only below its working folder and never EquivGate's briefs, legacy code or token file;
//! * it is isolated (no memory, no web search, no global guidance) and can read or message only other
//!   `equivgate` threads, so a migration team cannot see the user's other work and other threads cannot steer it.
//!
//! EquivGate stays the only judge: these tools call its API; nothing here decides equivalence.

pub mod captain;
pub mod checks;
pub mod mapper;

use std::{
    collections::{BTreeSet, HashSet},
    path::{Path, PathBuf},
    sync::Arc,
};

use anyhow::{Context, Result, bail};
use river_pilot_core::{
    app::Core,
    flavor::AppFlavor,
    model::{Role, Thread},
    modules::{ExtensionModule, SessionProfile, ToolContext, ToolPlugin},
    store::Store,
    workflow,
};
use river_pilot_harness::{Class, Spec, tools::BoxFuture};
use river_pilot_installer::InstallerFlavor;
use serde_json::{Value, json};

pub const FLAG: &str = "equivgate";
pub const CONFIG_NAME: &str = ".equivgate.json";

/// What each kind of thread is told. These are host instructions, not a skill: River Pilot shows a read-only thread
/// only the skills inside its own working folder (`confine_skills`), so a built-in skill never reaches one.
const LEAD: &str = include_str!("../instructions/LEAD.md");
const CHILD: &str = include_str!("../instructions/CHILD.md");
const REVIEWER: &str = include_str!("../instructions/REVIEWER.md");

/// River Pilot host tools an EquivGate thread keeps: running its team (`warp`, `read_thread`), showing the split
/// and its progress as a plan, asking and alerting the user, sleeping until an approval, and the final report.
///
/// `SessionProfile::allowed_builtin_tools` filters only these host tools; the harness's own tools (`bash`,
/// `search`, `read_file`, `write_file`, `edit_file`, `view_image`, `skill_use`, `compact`) are still offered
/// whatever it says (River Pilot 0ddf0a4, `Host::allow_builtin` ignores the profile). `read_only` is what takes
/// the shell and the edit tools away, leaving `search`, `read_file`, `view_image`, `skill_use` and `compact`.
pub const ALLOWED_HOST_TOOLS: &[&str] = &[
    "warp",
    "read_thread",
    "create_plan",
    "update_plan",
    "scratchpad",
    "notify_user",
    "ask_question",
    "sleep_thread",
    "create_brief",
];

/// Where the lead's packages live, below its working folder: `packages/<package id>/`.
const PACKAGES: &str = "packages";
const LEGACY: &str = "_legacy";
const BRIEF: &str = "BRIEF.md";
/// How long the lead sleeps before it looks again whether an approval was given.
const APPROVAL_RECHECK_MINUTES: i64 = 10;

/// Its own product: config, data, sockets, keychain items and service names apart from River Pilot's, so it
/// runs beside an installed River Pilot. It is not River Pilot and does not use River AI's name or marks.
pub const FLAVOR: AppFlavor = AppFlavor {
    installer: InstallerFlavor {
        flavor_id: "equivgate",
        product_name: "EquivGate Pilot",
        bundle_id: "dev.equivgate.pilot",
        slug: "equivgate-pilot",
        macos_app_name: "EquivGate Pilot.app",
        executable_name: "equivgate-pilot",
        daemon_name: "equivgate-pilot-daemon",
        installer_name: "equivgate-pilot-installer",
        daemon_launch_agent: "dev.equivgate.pilot.daemon",
        installer_launch_agent: "dev.equivgate.pilot.installer",
        systemd_daemon_unit: "equivgate-pilot-daemon.service",
        systemd_heal_service: "equivgate-pilot-installer-heal.service",
        systemd_heal_timer: "equivgate-pilot-installer-heal.timer",
        systemd_desktop_heal_service: "equivgate-pilot-desktop-heal.service",
        systemd_desktop_heal_timer: "equivgate-pilot-desktop-heal.timer",
        url_scheme: "equivgate-pilot",
        repository: "equivgate/equivgate-pilot",
        tag_prefix: "equivgate-pilot",
        linux_installer_x86_64: "equivgate-pilot-installer-linux-x86_64",
        linux_installer_aarch64: "equivgate-pilot-installer-linux-aarch64",
        updater_public_key: None,
        fallback_remote_daemon: None,
    },
    dev_bundle_id: "dev.equivgate.pilot.dev",
    dev_slug: "equivgate-pilot-dev",
    keychain_service: "dev.equivgate.pilot.provider-key",
    page_scheme: "equivgate-pilot-page",
    dev_port: 1431,
    browser_data_store_id: *b"equivgate-pilot\0",
    badge: Some("EquivGate"),
};

pub struct EquivGateModule;

impl ExtensionModule for EquivGateModule {
    fn id(&self) -> &'static str {
        "equivgate"
    }

    fn label(&self) -> &'static str {
        "EquivGate"
    }

    fn flavor(&self) -> Option<AppFlavor> {
        Some(FLAVOR)
    }

    fn supported_thread_flags(&self) -> Vec<&'static str> {
        vec![FLAG]
    }

    fn validate_thread_flag(
        &self,
        _core: &Core,
        thread: Option<&Thread>,
        flag: &str,
        enabled: bool,
    ) -> Result<bool> {
        if flag != FLAG {
            return Ok(false);
        }
        // Set when a thread is created (or inherited by a child). Taking it off a running thread would hand an
        // agent that has read EquivGate's briefs the shell back, so it stays until the thread is retired.
        if !enabled && thread.is_some_and(|t| t.flags.contains(FLAG)) {
            bail!("The equivgate flag cannot be removed from a thread; retire the thread instead");
        }
        Ok(true)
    }

    fn inherited_thread_flags(&self, parent: &Thread) -> BTreeSet<String> {
        parent.flags.iter().filter(|f| f.as_str() == FLAG).cloned().collect()
    }

    fn session_profile(&self, _core: &Core, thread: &Thread) -> Option<SessionProfile> {
        if !thread.flags.contains(FLAG) {
            return None;
        }
        Some(SessionProfile {
            host_instructions: Some(Caller::of(thread).instructions().to_owned()),
            read_only: true,
            isolated: true,
            allowed_builtin_tools: Some(ALLOWED_HOST_TOOLS.iter().map(|s| (*s).to_owned()).collect()),
            extra_tools: tools(),
        })
    }

    fn allow_thread_read(&self, store: &Store, caller: &str, target: &str) -> Result<()> {
        same_side(store, caller, target, "read")
    }

    fn readable_threads(&self, store: &Store, caller: &str) -> Result<Option<HashSet<String>>> {
        if !flagged(store, caller) {
            return Ok(None);
        }
        Ok(Some(
            store
                .threads()?
                .into_iter()
                .filter(|t| t.flags.contains(FLAG))
                .map(|t| t.id)
                .collect(),
        ))
    }

    fn allow_warp_send(&self, store: &Store, sender: &str, target: &Thread) -> Result<()> {
        if flagged(store, sender) != target.flags.contains(FLAG) {
            bail!("EquivGate migration threads and other threads cannot message each other");
        }
        Ok(())
    }
}

fn flagged(store: &Store, id: &str) -> bool {
    store.thread(id).is_ok_and(|t| t.flags.contains(FLAG))
}

fn same_side(store: &Store, caller: &str, target: &str, what: &str) -> Result<()> {
    if flagged(store, caller) != flagged(store, target) {
        bail!("EquivGate migration threads and other threads cannot {what} each other");
    }
    Ok(())
}

pub fn tools() -> Vec<Arc<dyn ToolPlugin>> {
    TOOLS.iter().map(|t| Arc::new(*t) as Arc<dyn ToolPlugin>).collect()
}

// --- the EquivGate tools ----------------------------------------------------------------------------------

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tool {
    WriteFile,
    Inventory,
    Split,
    Delegate,
    CheckModule,
    CheckPackage,
    CheckCandidate,
    Submit,
    Progress,
}

const TOOLS: &[Tool] = &[
    Tool::WriteFile,
    Tool::Inventory,
    Tool::Split,
    Tool::Delegate,
    Tool::CheckModule,
    Tool::CheckPackage,
    Tool::CheckCandidate,
    Tool::Submit,
    Tool::Progress,
];

/// Who is calling: the thread that runs the migration, one it spawned to port a package, or a reviewer.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Caller {
    Lead,
    Child,
    Reviewer,
}

impl Caller {
    fn of(thread: &Thread) -> Self {
        // A child the lead has accepted has no parent any more, but still sits in its package's folder.
        let in_package = Path::new(&thread.cwd).parent().is_some_and(|p| p.ends_with(PACKAGES));
        match &thread.role {
            Some(Role::Reviewer { .. }) => Self::Reviewer,
            None if thread.parent.is_some() || in_package => Self::Child,
            None => Self::Lead,
        }
    }

    fn instructions(self) -> &'static str {
        match self {
            Self::Lead => LEAD,
            Self::Child => CHILD,
            Self::Reviewer => REVIEWER,
        }
    }
}

impl ToolPlugin for Tool {
    fn spec(&self) -> Spec {
        let none = || json!({"type": "object", "properties": {}});
        let (name, description, parameters, class) = match self {
            Tool::WriteFile => (
                "equivgate_write_file",
                "Write a whole text file below your working folder (folders are created). It cannot write BRIEF.md, \
                 anything under _legacy/, or hidden files: those are EquivGate's. Reviewers cannot write.",
                json!({"type": "object", "required": ["path", "content"], "properties": {
                    "path": {"type": "string", "description": "Relative to your working folder."},
                    "content": {"type": "string"}}}),
                Class::Edit,
            ),
            Tool::Inventory => (
                "equivgate_inventory",
                "Every legacy module of this run, to plan the split from: id, legacy file, line count, functions, the \
                 modules it imports, and the modern file it must become. Also the loop (loop1, or loop2 after a rule \
                 approval), the approved rules and the split EquivGate already accepted, if any. Writes the legacy \
                 code to _legacy/ in your working folder so you can read it.",
                none(),
                Class::Edit,
            ),
            Tool::Split => (
                "equivgate_split",
                "Lead only. Set how you split the work: packages of modules, one child thread each. EquivGate checks \
                 that every module is in exactly one package and records the split with your reasons. Then writes \
                 packages/<id>/BRIEF.md and packages/<id>/_legacy/ for each package. Call it again with other \
                 packages to revise the split (until loop 1 is submitted), or without packages to rewrite the \
                 folders of the accepted split, which loop 2 needs.",
                json!({"type": "object", "properties": {"packages": {"type": "array", "items": {
                    "type": "object", "required": ["id", "modules", "reason"], "properties": {
                        "id": {"type": "string", "description": "Short name, also the folder name: letters, digits, - and _."},
                        "title": {"type": "string"},
                        "modules": {"type": "array", "items": {"type": "string"}, "description": "Module ids from equivgate_inventory."},
                        "reason": {"type": "string", "description": "Why these modules belong to one agent."},
                        "extra_files": {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "string"}},
                            "description": "Module id -> further modern .py files, to break a large module up. The module's own file stays and keeps the legacy interface."}}}}}}),
                Class::Edit,
            ),
            Tool::Delegate => (
                "equivgate_delegate",
                "Lead only. Start one child thread per package, all at once, each in its package's folder with its \
                 instructions, in this run's warp (created if needed). With `review`, start a reviewer for each \
                 package instead: it compares the code with the legacy code, reports, and retires. Returns the thread \
                 ids. Results arrive as peer events; warp with op wait waits for them.",
                json!({"type": "object", "required": ["packages"], "properties": {
                    "packages": {"type": "array", "items": {"type": "string"}, "description": "Package ids from equivgate_split."},
                    "note": {"type": "string", "description": "Added to each thread's first message: what it should know beyond its brief, or for a review the untested legacy lines."},
                    "effort": {"type": "string", "description": "Reasoning effort; omit for this thread's."},
                    "review": {"type": "boolean"}}}),
                Class::Record,
            ),
            Tool::CheckModule => (
                "equivgate_check_module",
                "Check one module's files with EquivGate's verifier (static check, recorded legacy calls, replay). \
                 Returns ok and, when it fails, a critique: function, legacy behaviour, observed divergence, required \
                 fix and evidence; also untested_legacy_lines, which no training case ran. This is the only verdict \
                 that counts.",
                json!({"type": "object", "required": ["module"], "properties": {"module": {"type": "string", "description": "Module id."}}}),
                Class::Read,
            ),
            Tool::CheckPackage => (
                "equivgate_check_package",
                "equivgate_check_module for every module of one package. ok is true only when all of them pass.",
                json!({"type": "object", "required": ["package"], "properties": {"package": {"type": "string", "description": "Package id."}}}),
                Class::Read,
            ),
            Tool::CheckCandidate => (
                "equivgate_check_candidate",
                "Lead only. Replay the whole program (every package's files) on EquivGate's training cases. Not \
                 recorded. Cases under awaiting_rules need a person's approval and are expected; migration_bugs and \
                 db_row_diffs are real.",
                none(),
                Class::Read,
            ),
            Tool::Submit => (
                "equivgate_submit",
                "Lead only. Submit every package's files as the final candidate for this loop. Once per loop; it \
                 cannot be undone. EquivGate then replays it on training and hidden holdout cases.",
                none(),
                Class::External,
            ),
            Tool::Progress => (
                "equivgate_progress",
                "The run's state: GENERATING or VERIFYING with waiting_for_code (your turn), AWAITING_APPROVAL (a person \
                 must approve a rule), CERTIFIED or FAILED (with the error). Also `now`, and `check_again_at` while a \
                 person's approval is awaited. Holdout details are never shown.",
                none(),
                Class::Read,
            ),
        };
        Spec { name: name.into(), description: description.into(), parameters, class }
    }

    fn execute<'a>(&'a self, ctx: ToolContext<'a>, arguments: Value) -> BoxFuture<'a, Result<Value>> {
        let thread = ctx.core.state.store.lock().thread(ctx.thread_id);
        let tool = *self;
        Box::pin(async move {
            let thread = thread?;
            let cwd = PathBuf::from(&thread.cwd);
            let client = Client::find(&cwd)?;
            if tool == Tool::Delegate {
                return delegate(ctx, &thread, &client, &cwd, &arguments).await;
            }
            run(tool, Caller::of(&thread), &client, &cwd, &arguments).await
        })
    }
}

pub async fn run(tool: Tool, caller: Caller, client: &Client, cwd: &Path, arguments: &Value) -> Result<Value> {
    let text = |key: &str| arguments.get(key).and_then(Value::as_str).with_context(|| format!("{key} is required"));
    if matches!(tool, Tool::Split | Tool::CheckCandidate | Tool::Submit) && caller != Caller::Lead {
        bail!("Only the lead thread does this; port or review your own package");
    }
    match tool {
        Tool::Delegate => bail!("equivgate_delegate needs a running thread"),
        Tool::WriteFile => {
            if caller == Caller::Reviewer {
                bail!("A reviewer does not change code; report what you found instead");
            }
            let (rel, content) = (text("path")?, text("content")?);
            let path = inside(cwd, rel)?;
            // Compared without case: on macOS and Windows brief.md is the same file as BRIEF.md.
            let reserved = Path::new(rel).components().any(|c| {
                let part = c.as_os_str().to_string_lossy();
                part.starts_with('.') && part != "." || part.eq_ignore_ascii_case(LEGACY) || part.eq_ignore_ascii_case(BRIEF)
            });
            if reserved {
                bail!("{rel} is EquivGate's; write only the files you own");
            }
            if content.len() > 512 * 1024 {
                bail!("{rel} is over 512 KB");
            }
            write(&path, content)?;
            Ok(json!({"written": rel, "bytes": content.len()}))
        }
        Tool::Inventory => {
            let plan = client.call("GET", "tasks", None).await?;
            let mut modules = Vec::new();
            for m in list(&plan["tasks"]) {
                if caller == Caller::Lead {
                    write_legacy(cwd, m)?;
                }
                modules.push(json!({
                    "id": m["id"], "legacy_files": m["legacy_files"], "legacy_lines": m["legacy_lines"],
                    "functions": m["functions"], "imports": m["imports"], "owned_files": m["owned_files"],
                    "is_entry": m["is_entry"]}));
            }
            Ok(json!({"run_id": plan["run_id"], "loop": plan["loop"], "language": plan["language"], "entry": plan["entry"],
                      "approved_rules": plan["approved_rules"], "rule_note": plan["rule_note"],
                      "modules": modules, "split": plan["split"]}))
        }
        Tool::Split => {
            if let Some(packages) = arguments.get("packages").filter(|p| !p.is_null()) {
                client.call("POST", "split", Some(json!({"packages": packages}))).await?;
            }
            let plan = client.call("GET", "tasks", None).await?;
            let mut out = Vec::new();
            for package in packages(&plan)? {
                let id = package["id"].as_str().context("package without id")?;
                let dir = inside(&cwd.join(PACKAGES), id)?;
                let mut files = Vec::new();
                let mut briefs = vec![format!(
                    "# Package {id}: {}\n\nWhy these modules are together: {}\n\nPort every module below. Your working \
                     folder is this package's folder.",
                    package["title"].as_str().unwrap_or(id),
                    package["reason"].as_str().filter(|r| !r.is_empty()).unwrap_or("(not given)"),
                )];
                for module in modules_of(&plan, package)? {
                    write_legacy(&dir, module)?;
                    briefs.push(module["brief"].as_str().unwrap_or_default().to_owned());
                    files.extend(list(&module["owned_files"]).cloned());
                }
                write(&dir.join(BRIEF), &briefs.join("\n\n---\n\n"))?;
                out.push(json!({"id": id, "modules": package["modules"], "legacy_lines": package["legacy_lines"],
                                "cwd": dir, "files": files}));
            }
            Ok(json!({"loop": plan["loop"], "rule_note": plan["rule_note"], "packages": out}))
        }
        Tool::CheckModule => {
            let id = text("module")?;
            let plan = client.call("GET", "tasks", None).await?;
            let package = packages(&plan)?
                .into_iter()
                .find(|p| list(&p["modules"]).any(|m| m == id))
                .with_context(|| format!("unknown module {id}"))?;
            check(client, module(&plan, id)?, &package_dir(cwd, package)?).await
        }
        Tool::CheckPackage => {
            let id = text("package")?;
            let plan = client.call("GET", "tasks", None).await?;
            let package = packages(&plan)?
                .into_iter()
                .find(|p| p["id"] == id)
                .with_context(|| format!("unknown package {id}"))?;
            let dir = package_dir(cwd, package)?;
            let mut results = Vec::new();
            for m in modules_of(&plan, package)? {
                // One unwritten module must not hide what is known about the others.
                results.push(match check(client, m, &dir).await {
                    Ok(result) => result,
                    Err(error) => json!({"task": m["id"], "ok": false, "error": format!("{error:#}")}),
                });
            }
            Ok(json!({"package": id, "ok": results.iter().all(|r| r["ok"] == true), "modules": results}))
        }
        Tool::CheckCandidate | Tool::Submit => {
            let plan = client.call("GET", "tasks", None).await?;
            let mut files = serde_json::Map::new();
            for package in packages(&plan)? {
                let dir = package_dir(cwd, package)?;
                for m in modules_of(&plan, package)? {
                    files.extend(owned(m, &dir)?);
                }
            }
            let path = if tool == Tool::Submit { "candidates" } else { "check-candidate" };
            client.call("POST", path, Some(json!({"files": files}))).await
        }
        Tool::Progress => {
            let mut progress = client.call("GET", "progress", None).await?;
            let now = chrono::Local::now();
            progress["now"] = json!(now.to_rfc3339());
            if progress["state"] == "AWAITING_APPROVAL" {
                let next = now + chrono::Duration::minutes(APPROVAL_RECHECK_MINUTES);
                progress["check_again_at"] = json!(next.to_rfc3339());
            }
            Ok(progress)
        }
    }
}

/// Starts the lead's children (or reviewers) through River Pilot's own warp operation, as the lead's `warp` tool
/// would, so they inherit the flag, report back as peer events and are accepted with `finish`.
async fn delegate(ctx: ToolContext<'_>, lead: &Thread, client: &Client, cwd: &Path, arguments: &Value) -> Result<Value> {
    // Two calls at once must not create the warp twice or start two writers in one folder.
    static ONE_AT_A_TIME: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
    let _guard = ONE_AT_A_TIME.lock().await;
    if Caller::of(lead) != Caller::Lead {
        bail!("Only the lead thread delegates; port or review your own package");
    }
    let plan = client.call("GET", "tasks", None).await?;
    let review = arguments.get("review").and_then(Value::as_bool).unwrap_or(false);
    let known = packages(&plan)?;
    let mut spawns = Vec::new();
    for id in list(&arguments["packages"]) {
        let package = known.iter().find(|p| p["id"] == *id).with_context(|| format!("unknown package {id}"))?;
        let dir = inside(&cwd.join(PACKAGES), id.as_str().unwrap_or_default())?;
        if !dir.join(BRIEF).is_file() {
            bail!("{} has no brief; call equivgate_split first", dir.display());
        }
        if !review && let Some(busy) = owner_of(&ctx.core.state.store.lock(), lead, &dir)? {
            bail!("Package {id} already has child {busy}; write to it with warp op send, or finish it first");
        }
        spawns.push(spawn_request(lead, package, &dir, plan["loop"] == "loop2", review, arguments));
    }
    if spawns.is_empty() {
        bail!("packages is empty");
    }
    let warp = |input: Value| workflow::execute_in_turn(ctx.core, ctx.thread_id, "warp", input, ctx.input_id);
    if ctx.core.state.store.lock().thread(ctx.thread_id)?.warp.is_none() {
        let name = format!("equivgate-{}", client.run_id);
        warp(json!({"op": "create", "name": name})).await?;
        warp(json!({"op": "assign", "warp": name})).await?;
    }
    let mut started = Vec::new();
    for spawn in spawns {
        // Say what did start: the lead must not lose track of a running child because a later one failed.
        started.push(match warp(spawn.clone()).await {
            Ok(result) => json!({"title": spawn["title"], "started": result}),
            Err(error) => json!({"title": spawn["title"], "error": format!("{error:#}")}),
        });
    }
    Ok(json!({"threads": started}))
}

/// The lead's unfinished child in `dir`, if there is one.
fn owner_of(store: &Store, lead: &Thread, dir: &Path) -> Result<Option<String>> {
    Ok(store
        .threads()?
        .into_iter()
        .find(|t| t.role.is_none() && t.parent.as_deref() == Some(&lead.id) && Path::new(&t.cwd) == dir)
        .map(|t| t.id))
}

fn spawn_request(lead: &Thread, package: &Value, dir: &Path, loop2: bool, review: bool, arguments: &Value) -> Value {
    let id = package["id"].as_str().unwrap_or_default();
    let mut prompt = match (review, loop2) {
        (true, _) => format!("Review package {id}: compare its new Python files with the legacy code."),
        (false, false) => format!("Port package {id}. Start with BRIEF.md."),
        (false, true) => format!(
            "A rule change was approved for package {id}. Its files are already there and passed before: read BRIEF.md \
             again and change only what the approved rule changes."
        ),
    };
    if let Some(note) = arguments.get("note").and_then(Value::as_str).filter(|n| !n.trim().is_empty()) {
        prompt.push_str("\n\nFrom the lead:\n");
        prompt.push_str(note);
    }
    // River Pilot refuses titles over 40 characters; a package id has at most 32.
    let title = format!("{} {id}", if review { "Review" } else { "Port" });
    let mut spawn = json!({"op": "spawn", "title": title, "prompt": prompt, "cwd": dir, "model": lead.model});
    if review {
        spawn["role"] = json!("reviewer");
    }
    if let Some(effort) = arguments.get("effort").and_then(Value::as_str).filter(|e| !e.is_empty()) {
        spawn["effort"] = json!(effort);
    }
    spawn
}

fn list(value: &Value) -> impl Iterator<Item = &Value> {
    value.as_array().into_iter().flatten()
}

fn packages(plan: &Value) -> Result<Vec<&Value>> {
    let packages: Vec<&Value> = list(&plan["split"]["packages"]).collect();
    if packages.is_empty() {
        bail!("The work is not split yet: the lead calls equivgate_split first");
    }
    Ok(packages)
}

fn module<'a>(plan: &'a Value, id: &str) -> Result<&'a Value> {
    list(&plan["tasks"]).find(|t| t["id"] == id).with_context(|| format!("unknown module {id}"))
}

fn modules_of<'a>(plan: &'a Value, package: &Value) -> Result<Vec<&'a Value>> {
    list(&package["modules"]).map(|id| module(plan, id.as_str().unwrap_or_default())).collect()
}

/// A package's folder: `packages/<id>` for the lead, the working folder itself for that package's child.
fn package_dir(cwd: &Path, package: &Value) -> Result<PathBuf> {
    let id = package["id"].as_str().context("package without id")?;
    let below = inside(&cwd.join(PACKAGES), id)?;
    if below.is_dir() {
        return Ok(below);
    }
    if cwd.ends_with(Path::new(PACKAGES).join(id)) {
        return Ok(cwd.to_owned());
    }
    bail!("Package {id} is not in this thread's working folder")
}

async fn check(client: &Client, module: &Value, dir: &Path) -> Result<Value> {
    client.call("POST", "check-module", Some(json!({"task": module["id"], "files": owned(module, dir)?}))).await
}

fn write_legacy(dir: &Path, module: &Value) -> Result<()> {
    for (rel, source) in module["legacy_sources"].as_object().into_iter().flatten() {
        write(&inside(&dir.join(LEGACY), rel)?, source.as_str().unwrap_or_default())?;
    }
    Ok(())
}

/// `rel` inside `root`: no absolute paths and no `..`.
pub fn inside(root: &Path, rel: &str) -> Result<PathBuf> {
    let path = Path::new(rel);
    if path.is_absolute() || path.components().any(|c| matches!(c, std::path::Component::ParentDir)) {
        bail!("path must stay inside the working folder: {rel}");
    }
    Ok(root.join(path))
}

fn write(path: &Path, text: &str) -> Result<()> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::write(path, text).with_context(|| format!("writing {}", path.display()))
}

/// A module's files as written so far; an error names the ones still missing.
fn owned(module: &Value, dir: &Path) -> Result<serde_json::Map<String, Value>> {
    let mut files = serde_json::Map::new();
    let mut missing = Vec::new();
    for rel in list(&module["owned_files"]) {
        let rel = rel.as_str().context("owned file is not a string")?;
        let path = inside(dir, rel)?;
        if path.is_file() {
            files.insert(rel.to_owned(), Value::String(std::fs::read_to_string(&path)?));
        } else {
            missing.push(rel);
        }
    }
    if !missing.is_empty() {
        bail!("{} is not written yet: {}", module["id"].as_str().unwrap_or("module"), missing.join(", "));
    }
    Ok(files)
}

// --- talking to EquivGate --------------------------------------------------------------------------------

pub struct Client {
    url: String,
    run_id: String,
    token: String,
    http: reqwest::Client,
}

impl Client {
    /// The run's settings from the first `.equivgate.json` in `cwd` or a parent.
    pub fn find(cwd: &Path) -> Result<Self> {
        let path = cwd
            .ancestors()
            .map(|dir| dir.join(CONFIG_NAME))
            .find(|p| p.is_file())
            .with_context(|| format!("no {CONFIG_NAME} in {} or its parents", cwd.display()))?;
        let data: Value = serde_json::from_str(&std::fs::read_to_string(&path)?)?;
        let field = |k: &str| -> Result<String> {
            Ok(data[k].as_str().with_context(|| format!("{CONFIG_NAME} has no {k}"))?.to_owned())
        };
        Ok(Self {
            url: field("url")?.trim_end_matches('/').to_owned(),
            run_id: field("run_id")?,
            token: field("token")?,
            http: reqwest::Client::builder().timeout(std::time::Duration::from_secs(900)).build()?,
        })
    }

    pub async fn call(&self, method: &str, path: &str, body: Option<Value>) -> Result<Value> {
        let url = format!("{}/api/runs/{}/{}", self.url, self.run_id, path);
        let request = match method {
            "GET" => self.http.get(&url),
            _ => self.http.post(&url).json(&body.unwrap_or(Value::Null)),
        };
        let response = request.bearer_auth(&self.token).send().await.context("EquivGate is not reachable")?;
        let status = response.status();
        let value: Value = response.json().await.unwrap_or(Value::Null);
        if !status.is_success() {
            let detail = value.get("detail").cloned().unwrap_or(value);
            bail!("EquivGate refused ({status}): {detail}");
        }
        Ok(value)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_flavor_is_isolated_from_river_pilot() {
        FLAVOR.assert_isolated_from(&AppFlavor::OSS).unwrap();
    }

    #[test]
    fn paths_stay_inside_the_working_folder() {
        let root = Path::new("/work");
        assert_eq!(inside(root, "tasks/T1").unwrap(), PathBuf::from("/work/tasks/T1"));
        assert!(inside(root, "../etc").is_err());
        assert!(inside(root, "/etc/passwd").is_err());
        assert!(inside(root, "a/../../b").is_err());
    }

    #[test]
    fn tools_have_distinct_names_and_no_shell_is_kept() {
        let names: HashSet<String> = tools().iter().map(|t| t.spec().name).collect();
        assert_eq!(names.len(), TOOLS.len());
        assert!(!ALLOWED_HOST_TOOLS.iter().any(|t| ["bash", "write_file", "edit_file"].contains(t)));
        for (text, tools) in [(LEAD, &["split", "delegate", "submit"][..]), (CHILD, &["write_file", "check_package"][..])] {
            assert!(tools.iter().all(|t| names.contains(&format!("equivgate_{t}")) && text.contains(&format!("equivgate_{t}"))));
        }
    }

    #[tokio::test]
    async fn the_write_tool_keeps_off_equivgates_files() {
        let dir = std::env::temp_dir().join(format!("eg-pilot-write-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let client = Client { url: String::new(), run_id: String::new(), token: String::new(), http: reqwest::Client::new() };
        let write = |path: &str| {
            let args = json!({"path": path, "content": "x = 1\n"});
            let (client, dir) = (&client, &dir);
            async move { run(Tool::WriteFile, Caller::Child, client, dir, &args).await }
        };
        assert!(write("modern/claims.py").await.is_ok());
        assert_eq!(std::fs::read_to_string(dir.join("modern/claims.py")).unwrap(), "x = 1\n");
        for path in ["BRIEF.md", "brief.md", "packages/a/BRIEF.md", "_legacy/a.cbl", "packages/a/_LEGACY/a.cbl", ".equivgate.json", "a/.git/config", "../out.py", "/etc/x"] {
            assert!(write(path).await.is_err(), "{path} was written");
        }
        let args = json!({"path": "modern/claims.py", "content": "x = 2\n"});
        assert!(run(Tool::WriteFile, Caller::Reviewer, &client, &dir, &args).await.is_err());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn the_flag_is_inherited_and_the_token_file_is_found_from_a_subfolder() {
        let dir = std::env::temp_dir().join(format!("eg-pilot-test-{}", std::process::id()));
        std::fs::create_dir_all(dir.join("tasks/T1")).unwrap();
        std::fs::write(dir.join(CONFIG_NAME), r#"{"url":"http://127.0.0.1:1/","run_id":"run-x","token":"t"}"#).unwrap();
        let client = Client::find(&dir.join("tasks/T1")).unwrap();
        assert_eq!((client.url.as_str(), client.run_id.as_str()), ("http://127.0.0.1:1", "run-x"));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    /// Answers every request like EquivGate would for a two-package split, and passes on what it was sent.
    async fn equivgate() -> (String, tokio::sync::mpsc::UnboundedReceiver<(String, Value)>) {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let (tx, rx) = tokio::sync::mpsc::unbounded_channel();
        tokio::spawn(async move {
            while let Ok((mut socket, _)) = listener.accept().await {
                let mut data = Vec::new();
                let (path, body) = loop {
                    let mut buf = [0u8; 4096];
                    let n = socket.read(&mut buf).await.unwrap();
                    data.extend_from_slice(&buf[..n]);
                    let text = String::from_utf8_lossy(&data).into_owned();
                    let Some((head, body)) = text.split_once("\r\n\r\n") else { continue };
                    let length = head
                        .lines()
                        .find_map(|l| l.to_lowercase().strip_prefix("content-length:").map(|v| v.trim().parse::<usize>().unwrap()))
                        .unwrap_or(0);
                    if body.len() >= length {
                        break (head.split(' ').nth(1).unwrap().rsplit('/').next().unwrap().to_owned(), body.to_owned());
                    }
                };
                let body: Value = serde_json::from_str(&body).unwrap_or(Value::Null);
                let task = |id: &str| json!({"id": id, "owned_files": [format!("m/{id}.py")], "brief": format!("brief {id}"),
                                             "legacy_sources": {format!("{id}.py"): "old"}});
                let reply = match path.as_str() {
                    "tasks" => json!({"loop": "loop1", "tasks": [task("T1"), task("T2")], "split": {"packages": [
                        {"id": "a", "title": "A", "reason": "small", "modules": ["T1"]},
                        {"id": "b", "title": "B", "reason": "big", "modules": ["T2"]}]}}),
                    "check-module" => json!({"task": body["task"], "ok": true}),
                    "progress" => json!({"state": "AWAITING_APPROVAL"}),
                    _ => json!({}),
                };
                tx.send((path, body)).unwrap();
                let reply = reply.to_string();
                let head = format!("HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n", reply.len());
                socket.write_all((head + &reply).as_bytes()).await.unwrap();
            }
        });
        (url, rx)
    }

    #[tokio::test]
    async fn the_lead_splits_the_children_check_their_own_package_and_only_the_lead_submits() {
        let (url, mut seen) = equivgate().await;
        let root = std::env::temp_dir().join(format!("eg-pilot-split-{}", std::process::id()));
        std::fs::create_dir_all(&root).unwrap();
        let client = Client { url, run_id: "r".into(), token: "t".into(), http: reqwest::Client::new() };
        let packages = json!([{"id": "a", "modules": ["T1"], "reason": "small"}, {"id": "b", "modules": ["T2"], "reason": "big"}]);
        run(Tool::Split, Caller::Lead, &client, &root, &json!({"packages": packages})).await.unwrap();
        assert_eq!(seen.recv().await.unwrap(), ("split".to_owned(), json!({"packages": packages})));
        let child = root.join("packages/a");
        let brief = std::fs::read_to_string(child.join("BRIEF.md")).unwrap();
        assert!(brief.contains("small") && brief.contains("brief T1") && !brief.contains("brief T2"));
        assert!(child.join("_legacy/T1.py").is_file() && !child.join("_legacy/T2.py").exists());

        // Not written yet, then written by the child and seen by both the child and the lead.
        let none = json!({});
        let package = json!({"package": "a"});
        let early = run(Tool::CheckPackage, Caller::Child, &client, &child, &package).await.unwrap();
        assert_eq!(early["ok"], false);
        run(Tool::WriteFile, Caller::Child, &client, &child, &json!({"path": "m/T1.py", "content": "new"})).await.unwrap();
        for (caller, cwd) in [(Caller::Child, &child), (Caller::Lead, &root)] {
            assert_eq!(run(Tool::CheckPackage, caller, &client, cwd, &package).await.unwrap()["ok"], true);
        }
        assert!(run(Tool::CheckPackage, Caller::Child, &client, &child, &json!({"package": "b"})).await.is_err());

        let missing = run(Tool::Submit, Caller::Lead, &client, &root, &none).await.unwrap_err().to_string();
        assert!(missing.contains("m/T2.py"), "{missing}");
        std::fs::create_dir_all(root.join("packages/b/m")).unwrap();
        std::fs::write(root.join("packages/b/m/T2.py"), "two").unwrap();
        for caller in [Caller::Child, Caller::Reviewer] {
            for tool in [Tool::Split, Tool::Submit, Tool::CheckCandidate] {
                assert!(run(tool, caller, &client, &root, &none).await.is_err());
            }
        }
        run(Tool::Submit, Caller::Lead, &client, &root, &none).await.unwrap();
        seen.close();
        let mut submitted = Vec::new();
        while let Some((path, body)) = seen.recv().await {
            if path == "candidates" {
                submitted.push(body);
            }
        }
        assert_eq!(submitted, [json!({"files": {"m/T1.py": "new", "m/T2.py": "two"}})]);
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[tokio::test]
    async fn waiting_for_an_approval_says_when_to_look_again() {
        let (url, _seen) = equivgate().await;
        let client = Client { url, run_id: "r".into(), token: "t".into(), http: reqwest::Client::new() };
        let progress = run(Tool::Progress, Caller::Lead, &client, Path::new("/"), &json!({})).await.unwrap();
        let at = |key: &str| chrono::DateTime::parse_from_rfc3339(progress[key].as_str().unwrap()).unwrap();
        assert_eq!((at("check_again_at") - at("now")).num_minutes(), APPROVAL_RECHECK_MINUTES);
    }
}
