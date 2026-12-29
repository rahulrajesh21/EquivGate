//! The agent that says which new function does the job of an old one (Apache-2.0; see NOTICE).
//!
//! A thread with the `equivgate-mapper` flag works on one mapping job of EquivGate (control/mappings.py) and can do two
//! things: open a file that EquivGate chose for that job, and send the mapping. Nobody has to trust it:
//!
//! * River Pilot offers it nothing else. An empty `allowed_builtin_tools` takes the host tools away, and with core.patch
//!   also the harness's own (`search`, `read_file`, ...), which a read-only session otherwise keeps;
//! * neither tool touches the disk. EquivGate answers both, looks files up in a list and never by path, and checks,
//!   locks and tests the mapping. The result is not in any answer to this thread;
//! * the job's token is read from the thread's folder for each call and never enters the model's context;
//! * other agents cannot write to the thread or read it, so whoever wrote the new code cannot talk to it.
//!
//! When the agent's turn has ended, the thread gets a badge with what EquivGate found, for the user. This module asks for
//! the result with the user's own token; the job's token cannot read it. The result is kept in River Pilot's data folder,
//! where the window's report (desktop/MappingReport.tsx) finds it also after EquivGate forgot the job. A function that
//! differs also goes to the captain of the team that wrote it (captain.rs), but never to this agent.

use std::{
    collections::{BTreeSet, HashMap, HashSet},
    path::{Path, PathBuf},
    sync::{Arc, LazyLock, Mutex, PoisonError},
    time::Duration,
};

use anyhow::{Context, Result, bail, ensure};
use river_pilot_core::{
    app::Core,
    model::Thread,
    modules::{ExtensionModule, SessionProfile, ToolContext, ToolPlugin},
    store::Store,
};
use river_pilot_harness::{Class, Spec, tools::BoxFuture};
use serde_json::{Value, json};

use crate::checks::{CHECK_ENDS_WITHIN, Gate, idle, set_one_of};

pub const FLAG: &str = "equivgate-mapper";
/// In the thread's folder, written by whoever starts the thread (scripts/map_functions.py): url, mapping_id and token.
pub const CONFIG_NAME: &str = ".equivgate-mapping.json";
/// The badges. They say "functions", because this is a hint and not the verdict on the app that checks.rs shows.
pub const TESTING: &str = "equivgate-functions-testing";
pub const MATCH: &str = "equivgate-functions-match";
pub const DIFFER: &str = "equivgate-functions-differ";
pub const UNTESTED: &str = "equivgate-functions-untested";
pub const BADGES: [&str; 4] = [TESTING, MATCH, DIFFER, UNTESTED];
const RESULTS: &str = "equivgate-mappings";
const INSTRUCTIONS: &str = include_str!("../instructions/MAPPER.md");

/// The job of each thread at work. Its file may be gone by the time the turn has ended.
static JOBS: LazyLock<Mutex<HashMap<String, String>>> = LazyLock::new(Mutex::default);

pub struct Mapper;

impl ExtensionModule for Mapper {
    fn id(&self) -> &'static str {
        "equivgate-mapper"
    }

    fn label(&self) -> &'static str {
        "EquivGate mapper"
    }

    fn version(&self) -> &'static str {
        env!("CARGO_PKG_VERSION")
    }

    fn supported_thread_flags(&self) -> Vec<&'static str> {
        [FLAG].into_iter().chain(BADGES).collect()
    }

    /// Set when a thread is created. Taking it off would give an agent that may have read a trick in the code a shell,
    /// and putting it on a thread that already worked would give the task to one that knows other things.
    fn validate_thread_flag(&self, _core: &Core, thread: Option<&Thread>, flag: &str, enabled: bool) -> Result<bool> {
        if BADGES.contains(&flag) {
            bail!("{flag} is what EquivGate found; nobody can set it");
        }
        if flag != FLAG {
            return Ok(false);
        }
        if thread.is_some_and(|thread| thread.flags.contains(FLAG) != enabled) {
            bail!("The {FLAG} flag is set when a thread is created and stays");
        }
        Ok(true)
    }

    fn inherited_thread_flags(&self, parent: &Thread) -> BTreeSet<String> {
        parent.flags.iter().filter(|flag| *flag == FLAG).cloned().collect()
    }

    fn is_thread_isolated(&self, thread: &Thread) -> bool {
        thread.flags.contains(FLAG)
    }

    /// A test that the last shutdown cut off has no result here.
    fn on_core_start(&self, core: &Core) {
        let threads = core.state.store.lock().threads().unwrap_or_default();
        for thread in threads.iter().filter(|t| t.host == core.state.host && t.flags.contains(TESTING)) {
            show(core, &thread.id, UNTESTED);
        }
    }

    fn on_thread_purged(&self, root: &Path, thread_id: &str) -> Result<()> {
        match std::fs::remove_file(result_file(root, thread_id)?) {
            Err(error) if error.kind() != std::io::ErrorKind::NotFound => Err(error.into()),
            _ => Ok(()),
        }
    }

    /// The agent is done: its turn has ended, so nothing that is shown from here on can reach it.
    fn on_event(&self, core: &Core, name: &str, payload: &Value) {
        if name != "river-pilot-event" {
            return;
        }
        let Some(thread) = turn_ended(payload) else { return };
        let job = JOBS.lock().unwrap_or_else(PoisonError::into_inner).remove(thread);
        if let Some(job) = job {
            let (core, thread) = (core.clone(), thread.to_owned());
            core.clone().runtime().spawn(async move { badge(&core, &thread, &job).await });
        }
        crate::captain::turn_ended(core, thread);
    }

    fn session_profile(&self, _core: &Core, thread: &Thread) -> Option<SessionProfile> {
        thread.flags.contains(FLAG).then(profile)
    }

    fn allow_thread_read(&self, store: &Store, caller: &str, target: &str) -> Result<()> {
        if caller != target && (flagged(store, caller) || flagged(store, target)) {
            bail!("EquivGate's mapper thread and other threads cannot read each other");
        }
        Ok(())
    }

    fn readable_threads(&self, store: &Store, caller: &str) -> Result<Option<HashSet<String>>> {
        Ok(flagged(store, caller).then(|| HashSet::from([caller.to_owned()])))
    }

    fn allow_warp_send(&self, store: &Store, sender: &str, target: &Thread) -> Result<()> {
        if flagged(store, sender) || target.flags.contains(FLAG) {
            bail!("EquivGate's mapper thread and other threads cannot message each other");
        }
        Ok(())
    }
}

/// The thread whose turn this event says is over.
fn turn_ended(event: &Value) -> Option<&str> {
    let thread = &event["thread"];
    let over = event["kind"] == "thread" && thread["activeTurn"] != true && thread["status"] != "running";
    thread["id"].as_str().filter(|_| over)
}

fn show(core: &Core, thread: &str, badge: &str) {
    if let Err(error) = set_one_of(core, thread, &BADGES, Some(badge)) {
        eprintln!("equivgate: could not update thread {thread}: {error:#}");
    }
}

/// The first test of a mapping: its result goes to the captain of the team, and then to the badge and the report.
async fn badge(core: &Core, thread: &str, job: &str) {
    if idle(core, thread).await.is_some() {
        let mut found = result_of(core, thread, job).await;
        crate::captain::first_result(core, thread, job, &mut found);
        publish(core, thread, &found);
    }
}

/// Waits for the test to end, which the badge shows. A test without a result has an `error`.
pub(crate) async fn result_of(core: &Core, thread: &str, job: &str) -> Value {
    let found = async {
        let gate = Gate::connect("engineer", Duration::from_secs(30)).await?;
        let started = tokio::time::Instant::now();
        let mut shown = false;
        loop {
            let found = gate.call("GET", &format!("/api/mappings/{job}"), None).await?;
            if badge_for(&found).is_some() {
                return Ok(found);
            }
            if started.elapsed() > CHECK_ENDS_WITHIN {
                bail!("the test did not end");
            }
            if !shown && exists(core, thread) {
                show(core, thread, TESTING);
            }
            shown = true;
            tokio::time::sleep(Duration::from_millis(500)).await;
        }
    };
    found.await.unwrap_or_else(|error: anyhow::Error| {
        eprintln!("equivgate: no result for thread {thread}: {error:#}");
        json!({"error": format!("{error:#}")})
    })
}

/// The report first: it is read as soon as the badge changes. The user may have deleted the thread in the meantime.
pub(crate) fn publish(core: &Core, thread: &str, found: &Value) {
    if !exists(core, thread) {
        return;
    }
    if let Err(error) = keep(&core.state.root, thread, found) {
        eprintln!("equivgate: the result of thread {thread} was not kept: {error:#}");
    }
    show(core, thread, badge_for(found).unwrap_or(UNTESTED));
}

fn exists(core: &Core, thread: &str) -> bool {
    core.state.store.lock().thread(thread).is_ok_and(|thread| !thread.deleted)
}

fn result_file(root: &Path, thread: &str) -> Result<PathBuf> {
    ensure!(!thread.is_empty() && thread.chars().all(|c| c.is_ascii_alphanumeric() || c == '-'), "not a thread: {thread:?}");
    Ok(root.join(RESULTS).join(format!("{thread}.json")))
}

fn keep(root: &Path, thread: &str, found: &Value) -> Result<()> {
    let file = result_file(root, thread)?;
    std::fs::create_dir_all(root.join(RESULTS))?;
    let new = file.with_extension("new");
    std::fs::write(&new, serde_json::to_vec(found)?)?;
    Ok(std::fs::rename(new, file)?)
}

/// What was found with the mapping of this thread, or null when nothing was kept.
pub fn kept(root: &Path, thread: &str) -> Result<Value> {
    match std::fs::read(result_file(root, thread)?) {
        Ok(text) => Ok(serde_json::from_slice(&text)?),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(Value::Null),
        Err(error) => Err(error.into()),
    }
}

/// Nothing while EquivGate still tests. A word that this build does not know is no result.
pub(crate) fn badge_for(job: &Value) -> Option<&'static str> {
    match (job["status"].as_str(), job["outcome"].as_str()) {
        (Some("CHECKING"), _) => None,
        (Some("DONE"), Some("same")) => Some(MATCH),
        (Some("DONE"), Some("different")) => Some(DIFFER),
        _ => Some(UNTESTED),
    }
}

fn flagged(store: &Store, id: &str) -> bool {
    store.thread(id).is_ok_and(|thread| thread.flags.contains(FLAG))
}

fn profile() -> SessionProfile {
    SessionProfile {
        host_instructions: Some(INSTRUCTIONS.to_owned()),
        read_only: true,
        isolated: true,
        allowed_builtin_tools: Some(Vec::new()),
        extra_tools: vec![Arc::new(Tool::OpenFile), Arc::new(Tool::WriteMapping)],
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Tool {
    OpenFile,
    WriteMapping,
}

impl ToolPlugin for Tool {
    fn spec(&self) -> Spec {
        let (name, description, parameters, class) = match self {
            Tool::OpenFile => (
                "open_file",
                "Open one of the files named in your task. A long file comes in parts: `more_from` in the answer is the \
                 `start` of the next one.",
                json!({"type": "object", "required": ["code", "path"], "additionalProperties": false, "properties": {
                    "code": {"type": "string", "enum": ["old", "new"], "description": "The old app or the new one."},
                    "path": {"type": "string", "description": "As written in your task."},
                    "start": {"type": "integer", "minimum": 0}}}),
                Class::Read,
            ),
            Tool::WriteMapping => (
                "write_mapping",
                "Send the whole list, with one mapping for each old function of your task. It is refused with the reasons \
                 when something does not fit, and locked when it is accepted.",
                json!({"type": "object", "required": ["mappings"], "additionalProperties": false, "properties": {
                    "mappings": {"type": "array", "items": {"type": "object", "required": ["legacy", "modern"], "properties": {
                        "legacy": {"type": "string"},
                        "modern": {"type": ["string", "null"]},
                        "inputs": {"type": "object"},
                        "output": {"type": ["object", "string"]},
                        "not_compared": {"type": "array", "items": {"type": "string"}},
                        "reason": {"type": "string"}}}}}}),
                Class::Record,
            ),
        };
        Spec { name: name.into(), description: description.into(), parameters, class }
    }

    fn execute<'a>(&'a self, ctx: ToolContext<'a>, arguments: Value) -> BoxFuture<'a, Result<Value>> {
        let thread = ctx.core.state.store.lock().thread(ctx.thread_id);
        let tool = *self;
        Box::pin(async move {
            let thread = thread?;
            if !thread.flags.contains(FLAG) {
                bail!("Only EquivGate's mapper thread has this tool");
            }
            let job = job_in(Path::new(&thread.cwd))?;
            JOBS.lock().unwrap_or_else(PoisonError::into_inner).insert(thread.id.clone(), job.id.clone());
            run(tool, &job, &arguments).await
        })
    }
}

struct Job {
    url: String,
    id: String,
    token: String,
}

/// Only in the folder itself: a file further up could belong to somebody else.
fn job_in(folder: &Path) -> Result<Job> {
    let config: Value = std::fs::read(folder.join(CONFIG_NAME))
        .ok()
        .and_then(|text| serde_json::from_slice(&text).ok())
        .context("This mapping job has ended. Stop here")?;
    let said = |key: &str| config[key].as_str().map(str::to_owned).with_context(|| format!("{CONFIG_NAME} has no {key}"));
    let job = Job { url: said("url")?, id: said("mapping_id")?, token: said("token")? };
    if !job.id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        bail!("{CONFIG_NAME} names no mapping job");
    }
    Ok(job)
}

async fn run(tool: Tool, Job { url, id, token }: &Job, arguments: &Value) -> Result<Value> {
    let gate = Gate::open(url.trim_end_matches('/').to_owned(), Some(token.clone()), "", Duration::from_secs(120)).await?;
    match tool {
        Tool::OpenFile => {
            let text = |key: &str| arguments[key].as_str().with_context(|| format!("{key} is required"));
            let start = arguments["start"].as_u64().unwrap_or(0).to_string();
            let asked = [("code", text("code")?), ("path", text("path")?), ("start", &start)];
            let query = reqwest::Url::parse_with_params("http://local/", asked)?;
            gate.call("GET", &format!("/api/mappings/{id}/file?{}", query.query().unwrap_or_default()), None).await
        }
        Tool::WriteMapping => {
            let body = json!({"mappings": arguments.get("mappings").context("mappings is required")?});
            gate.call("POST", &format!("/api/mappings/{id}/mapping"), Some(body)).await
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    #[test]
    fn it_has_two_tools_and_nothing_that_is_built_in() {
        let profile = profile();
        let names: Vec<String> = profile.extra_tools.iter().map(|tool| tool.spec().name).collect();
        assert_eq!(names, ["open_file", "write_mapping"]);
        assert_eq!(profile.allowed_builtin_tools, Some(Vec::new()));
        assert!(profile.read_only && profile.isolated);
        assert!(names.iter().all(|name| INSTRUCTIONS.contains(&format!("`{name}`"))));
        assert!(Mapper.tools().is_empty(), "other threads are not offered these");
    }

    #[test]
    fn the_badge_is_what_equivgate_found_and_anything_else_is_untested() {
        let badge = |status: &str, outcome: Value| badge_for(&json!({"status": status, "outcome": outcome}));
        assert_eq!(badge("CHECKING", Value::Null), None);
        assert_eq!(badge("DONE", json!("same")), Some(MATCH));
        assert_eq!(badge("DONE", json!("different")), Some(DIFFER));
        for (status, outcome) in [("DONE", json!("not_checked")), ("DONE", Value::Null), ("DONE", json!("new word")),
            ("NOT_CHECKED", json!("same")), ("WAITING_FOR_MAPPING", Value::Null)] {
            assert_eq!(badge(status, outcome), Some(UNTESTED), "{status}");
        }
        assert_eq!(badge_for(&Value::Null), Some(UNTESTED));
    }

    #[test]
    fn a_result_is_kept_for_its_thread_until_the_thread_is_deleted() {
        let root = std::env::temp_dir().join(format!("eg-mapper-kept-{}", std::process::id()));
        assert_eq!(kept(&root, "t-1").unwrap(), Value::Null);
        keep(&root, "t-1", &json!({"outcome": "same"})).unwrap();
        keep(&root, "t-1", &json!({"outcome": "different"})).unwrap();
        assert_eq!(kept(&root, "t-1").unwrap(), json!({"outcome": "different"}));
        assert_eq!(kept(&root, "t-2").unwrap(), Value::Null);
        for id in ["", "../t-1", "a/b", "t-1.json"] {
            assert!(kept(&root, id).is_err() && keep(&root, id, &json!({})).is_err(), "{id}");
        }
        Mapper.on_thread_purged(&root, "t-1").unwrap();
        Mapper.on_thread_purged(&root, "t-1").unwrap();
        assert_eq!(kept(&root, "t-1").unwrap(), Value::Null);
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_badge_waits_until_the_agents_turn_is_over() {
        let event = |active: bool, status: &str| json!({"kind": "thread", "thread": {"id": "t", "activeTurn": active, "status": status}});
        assert_eq!(turn_ended(&event(true, "running")), None);
        assert_eq!(turn_ended(&event(false, "running")), None);
        assert_eq!(turn_ended(&event(false, "idle")), Some("t"));
        assert_eq!(turn_ended(&event(false, "failed")), Some("t"));
        assert_eq!(turn_ended(&json!({"kind": "item", "thread": {"id": "t"}})), None);
    }

    #[test]
    fn its_badges_are_not_those_of_a_check_of_the_app() {
        assert!(BADGES.iter().all(|badge| !crate::checks::FLAGS.contains(badge) && *badge != FLAG));
        let flags = Mapper.supported_thread_flags();
        assert!(BADGES.iter().chain([&FLAG]).all(|flag| flags.contains(flag)));
    }

    /// Answers one request with `status` and `reply`; what was asked, with its headers, comes back.
    async fn equivgate(status: &str, reply: Value) -> (String, tokio::task::JoinHandle<String>) {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let (status, reply) = (status.to_owned(), reply.to_string());
        let asked = tokio::spawn(async move {
            let (mut socket, _) = listener.accept().await.unwrap();
            let mut asked = String::new();
            loop {
                let mut part = [0u8; 4096];
                let n = socket.read(&mut part).await.unwrap();
                asked.push_str(&String::from_utf8_lossy(&part[..n]));
                let Some((head, body)) = asked.split_once("\r\n\r\n") else { continue };
                let length = head.lines().find_map(|l| l.to_lowercase().strip_prefix("content-length:").map(|v| v.trim().parse().unwrap()));
                if body.len() >= length.unwrap_or(0) {
                    break;
                }
            }
            let head = format!("HTTP/1.1 {status}\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n", reply.len());
            socket.write_all((head + &reply).as_bytes()).await.unwrap();
            asked
        });
        (url, asked)
    }

    fn job(name: &str, url: &str) -> std::path::PathBuf {
        let folder = std::env::temp_dir().join(format!("eg-mapper-{name}-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let config = json!({"url": url, "mapping_id": "mapping-1a", "token": "secret-token"});
        std::fs::write(folder.join(CONFIG_NAME), config.to_string()).unwrap();
        folder
    }

    #[tokio::test]
    async fn a_file_is_asked_of_equivgate_and_never_read_from_the_disk() {
        let (url, asked) = equivgate("200 OK", json!({"text": "from EquivGate"})).await;
        let folder = job("open", &url);
        std::fs::write(folder.join("a.py"), "from the disk").unwrap();
        let answer = run(Tool::OpenFile, &job_in(&folder).unwrap(), &json!({"code": "new", "path": "a.py&code=old/../x"})).await.unwrap();
        assert_eq!(answer, json!({"text": "from EquivGate"}));
        let asked = asked.await.unwrap();
        assert!(asked.starts_with("GET /api/mappings/mapping-1a/file?code=new&path=a.py%26code%3Dold%2F..%2Fx&start=0 "), "{asked}");
        assert!(asked.contains("secret-token"));
        std::fs::remove_dir_all(&folder).unwrap();
    }

    #[tokio::test]
    async fn a_refusal_says_why_and_never_shows_the_token() {
        let (url, asked) = equivgate("422 Unprocessable Entity", json!({"detail": "quota.js:f: not a name"})).await;
        let folder = job("write", &url);
        let mappings = json!([{"legacy": "quota.js:f", "modern": null}]);
        let error = run(Tool::WriteMapping, &job_in(&folder).unwrap(), &json!({"mappings": mappings, "other": 1})).await.unwrap_err();
        assert!(format!("{error:#}").contains("quota.js:f: not a name") && !format!("{error:#}").contains("secret-token"));
        let asked = asked.await.unwrap();
        assert!(asked.starts_with("POST /api/mappings/mapping-1a/mapping "));
        assert!(asked.ends_with(&json!({"mappings": mappings}).to_string()), "{asked}");
        std::fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn without_its_job_it_can_do_nothing() {
        let folder = job("ended", "http://127.0.0.1:1");
        let inside = folder.join("inside");
        std::fs::create_dir_all(&inside).unwrap();
        let error = job_in(&inside).err().unwrap();
        assert!(error.to_string().contains("has ended"), "a job further up was used: {error:#}");
        std::fs::remove_dir_all(&folder).unwrap();
    }
}
