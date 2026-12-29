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

use std::{
    collections::{BTreeSet, HashSet},
    path::Path,
    sync::Arc,
    time::Duration,
};

use anyhow::{Context, Result, bail};
use river_pilot_core::{
    app::Core,
    model::Thread,
    modules::{ExtensionModule, SessionProfile, ToolContext, ToolPlugin},
    store::Store,
};
use river_pilot_harness::{Class, Spec, tools::BoxFuture};
use serde_json::{Value, json};

use crate::checks::Gate;

pub const FLAG: &str = "equivgate-mapper";
/// In the thread's folder, written by whoever starts the thread (scripts/map_functions.py): url, mapping_id and token.
pub const CONFIG_NAME: &str = ".equivgate-mapping.json";
const INSTRUCTIONS: &str = include_str!("../instructions/MAPPER.md");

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
        vec![FLAG]
    }

    /// Set when a thread is created. Taking it off would give an agent that may have read a trick in the code a shell,
    /// and putting it on a thread that already worked would give the task to one that knows other things.
    fn validate_thread_flag(&self, _core: &Core, thread: Option<&Thread>, flag: &str, enabled: bool) -> Result<bool> {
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
            run(tool, Path::new(&thread.cwd), &arguments).await
        })
    }
}

async fn run(tool: Tool, folder: &Path, arguments: &Value) -> Result<Value> {
    // Only in the folder itself: a file further up could belong to somebody else.
    let config: Value = std::fs::read(folder.join(CONFIG_NAME))
        .ok()
        .and_then(|text| serde_json::from_slice(&text).ok())
        .context("This mapping job has ended. Stop here")?;
    let said = |key: &str| config[key].as_str().with_context(|| format!("{CONFIG_NAME} has no {key}"));
    let (url, id, token) = (said("url")?, said("mapping_id")?, said("token")?);
    if !id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        bail!("{CONFIG_NAME} names no mapping job");
    }
    let gate = Gate::open(url.trim_end_matches('/').to_owned(), Some(token.to_owned()), "", Duration::from_secs(120)).await?;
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
        let answer = run(Tool::OpenFile, &folder, &json!({"code": "new", "path": "a.py&code=old/../x"})).await.unwrap();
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
        let error = run(Tool::WriteMapping, &folder, &json!({"mappings": mappings, "other": 1})).await.unwrap_err();
        assert!(format!("{error:#}").contains("quota.js:f: not a name") && !format!("{error:#}").contains("secret-token"));
        let asked = asked.await.unwrap();
        assert!(asked.starts_with("POST /api/mappings/mapping-1a/mapping "));
        assert!(asked.ends_with(&json!({"mappings": mappings}).to_string()), "{asked}");
        std::fs::remove_dir_all(&folder).unwrap();
    }

    #[tokio::test]
    async fn without_its_job_it_can_do_nothing() {
        let folder = job("ended", "http://127.0.0.1:1");
        let inside = folder.join("inside");
        std::fs::create_dir_all(&inside).unwrap();
        let asked = json!({"code": "new", "path": "a.py"});
        let error = run(Tool::OpenFile, &inside, &asked).await.unwrap_err();
        assert!(error.to_string().contains("has ended"), "a job further up was used: {error:#}");
        std::fs::remove_dir_all(&folder).unwrap();
    }
}
