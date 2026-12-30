//! EquivGate as the judge inside River Pilot (Apache-2.0; see NOTICE).
//!
//! When a thread's work finishes, this module asks EquivGate to check the repository the thread works in and puts
//! the verdict on the thread as a flag, which the window draws as a badge that opens the report. What is left for the
//! user to decide (ship it, send it back) becomes a card on Needs you, written by EquivGate.
//!
//! * A rule of the business is approved or rejected on its card too, by the user only. The answer merely makes
//!   EquivGate ask for a confirmation in a window of its own; an answer another thread gave for the user is ignored.
//! * Agents work as in any River Pilot: no tool, instruction, skill or message comes from here, and no agent is
//!   told that a check ran or what it found. Only the user's own answer to a card reaches the thread. (Bugs in single
//!   functions, from recorded cases that agents may see, do go to a team's captain: captain.rs.)
//! * Which repositories are checked, and how, is EquivGate's to say: it reads `.github/equivgate.json` from the
//!   default branch. A repository without that file is left alone.
//! * A team's work is checked once, when it is all there: the parts of a team are not checked while the others work, and
//!   a team with a captain is checked where the captain joins the parts.
//! * Only this module sets the flags; the user can turn on "checking", which starts a check. A flag is taken off as soon as the thread works again, so a badge never speaks
//!   for code that changed after its check. An open card is taken back at the same moment, and code whose card the
//!   user has answered or dismissed is not asked about again.

use std::{
    collections::{HashMap, HashSet},
    path::{Path, PathBuf},
    sync::{Mutex, OnceLock},
    time::Duration,
};

use anyhow::{Context, Result, bail, ensure};
use river_pilot_core::{
    app::Core,
    delegation::{Caller, RequestState, WatchScope},
    flavor::AppFlavor,
    model::{Delegation, Placement, Thread},
    store::Store,
    modules::ExtensionModule,
    needs_human::{self, DeclaredKind, DeclaredNeed, ResolveNeed},
    warps::emit_thread,
};
use serde_json::{Value, json};

pub const CHECKING: &str = "equivgate-checking";
pub const PASS: &str = "equivgate-pass";
pub const DECIDE: &str = "equivgate-decide";
pub const BUGS: &str = "equivgate-bugs";
pub const NOT_CHECKED: &str = "equivgate-not-checked";
pub const FLAGS: [&str; 5] = [CHECKING, PASS, DECIDE, BUGS, NOT_CHECKED];

const SETTINGS: &str = ".github/equivgate.json";
/// How each of EquivGate's questions begins (`decision` in control/checks.py); it tells our cards from the agents'.
const ASKED_BY: &str = "EquivGate: ";
/// The choices that settle a rule (`APPROVE` and `REJECT` in control/checks.py). Any other answer is the thread's alone.
const RULE_CHOICES: [&str; 2] = ["Approve the rule", "Reject the rule"];
/// Choices that ask for more: when the next check finds the same again, the question is open again.
const NOT_SETTLED_BY: [&str; 3] = ["Check again", "Fix it", "Fix the differences"];
/// How long a thread may take to end its turn, and EquivGate to finish a check.
const TURN_ENDS_WITHIN: Duration = Duration::from_secs(60);
pub(crate) const CHECK_ENDS_WITHIN: Duration = Duration::from_secs(900);
/// A team counts as done when nobody in it has worked for this long: whoever hands the work out needs a moment to start
/// the next stage.
pub(crate) const TEAM_IS_QUIET_FOR: Duration = Duration::from_secs(6);
/// How long a finished thread's check waits for the Chief of Staff that started it, which may be busy with other things.
const CHIEF_ENDS_WITHIN: Duration = Duration::from_secs(600);
/// In River Pilot's data folder: what was asked, so that a settled question stays settled when the app restarts.
const ASKED_FILE: &str = "equivgate-asked.json";
/// Longer than EquivGate's own limit on its confirmation window (control/ask_person.py).
const PERSON_ANSWERS_WITHIN: Duration = Duration::from_secs(660);

pub struct ChecksModule {
    flavor: Option<AppFlavor>,
    core: OnceLock<Core>,
    /// The newest thing each thread did. A check that is no longer its thread's newest writes nothing.
    newest: Mutex<HashMap<String, u64>>,
    /// Threads at work, and whether they lost a badge by it. They are checked when their turn ends. River Pilot's
    /// settled requests would not do: a captain answers its only one early and is then woken by its workers.
    owed: Mutex<HashMap<String, bool>>,
    /// Which thread's turn ended well after which; the last one of a team without a captain has the finished work.
    ended: Mutex<HashMap<String, u64>>,
    /// The code and question of each thread's last card, unless it was taken back or answered without settling it.
    asked: Mutex<HashMap<String, String>>,
    /// The cards whose answer was already acted on: a settled card can be announced more than once.
    answered: Mutex<HashSet<String>>,
}

/// The user's answer to one of our cards.
#[derive(Clone, Debug, PartialEq)]
struct Answered {
    thread: String,
    card: String,
    question: String,
    choice: String,
    details: String,
}

/// What a check leaves on a thread.
#[derive(Debug, Default, PartialEq)]
struct Verdict {
    flag: &'static str,
    /// The question for the user, with the code it is about.
    card: Option<Card>,
}

#[derive(Clone, Debug, PartialEq)]
struct Card {
    about: String,
    question: String,
    options: Vec<String>,
    recommendation: Option<String>,
    blocked_on: String,
    context: String,
}

impl ChecksModule {
    /// `flavor` is the product's identity, for a build in which no other module brings one.
    pub fn new(flavor: Option<AppFlavor>) -> &'static Self {
        Box::leak(Box::new(Self { flavor, core: OnceLock::new(), newest: Mutex::default(), owed: Mutex::default(), ended: Mutex::default(), asked: Mutex::default(), answered: Mutex::default() }))
    }

    fn supersede(&self, thread: &str) -> u64 {
        let mut newest = self.newest.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        let turn = newest.entry(thread.to_owned()).or_default();
        *turn += 1;
        *turn
    }

    fn is_newest(&self, thread: &str, turn: u64) -> bool {
        self.newest.lock().unwrap_or_else(std::sync::PoisonError::into_inner).get(thread) == Some(&turn)
    }

    /// The thread works, so it is owed a check. Whether that is news.
    fn owe(&self, thread: &str, had_badge: bool) -> bool {
        let mut owed = self.owed.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        let news = !owed.contains_key(thread);
        *owed.entry(thread.to_owned()).or_default() |= had_badge;
        news
    }

    /// Whether the thread was owed a check, and lost a badge; it no longer is.
    fn settle(&self, thread: &str) -> Option<bool> {
        self.owed.lock().unwrap_or_else(std::sync::PoisonError::into_inner).remove(thread)
    }

    /// The thread's turn ended well.
    fn finish(&self, thread: &str) {
        let mut ended = self.ended.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        let last = ended.values().max().copied().unwrap_or_default();
        ended.insert(thread.to_owned(), last + 1);
    }

    fn ended_after(&self, mate: &str, thread: &str) -> bool {
        let ended = self.ended.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        ended.get(mate) > ended.get(thread)
    }

    /// Waits until the thread's team is done. Whether this thread then has the work to judge, and not another of the team.
    async fn has_the_teams_work(&self, core: &Core, id: &str, turn: u64) -> bool {
        let (started, mut quiet_since) = (tokio::time::Instant::now(), tokio::time::Instant::now());
        while self.is_newest(id, turn) {
            match team_of(core, id) {
                Team::None => return true,
                Team::Captain => return false,
                Team::Mates { busy, chief_busy, mates } => {
                    if mates.iter().any(|mate| self.ended_after(mate, id)) {
                        return false;
                    }
                    if busy || (chief_busy && started.elapsed() < CHIEF_ENDS_WITHIN) {
                        quiet_since = tokio::time::Instant::now();
                    } else if quiet_since.elapsed() >= TEAM_IS_QUIET_FOR {
                        return true;
                    }
                }
            }
            tokio::time::sleep(Duration::from_secs(1)).await;
        }
        false
    }

    /// `asked`: by the user, who gets a check of the folder as it is now, also while a team works.
    async fn check(&self, core: &Core, id: &str, turn: u64, asked: bool) {
        let Some(thread) = idle(core, id).await else { return };
        if !self.is_newest(id, turn) || !judged(core, &thread) {
            return;
        }
        if !asked {
            if waits_for_others(core, &thread) {
                self.owe(id, false);
                return;
            }
            if !self.has_the_teams_work(core, id, turn).await {
                return;
            }
        }
        let verdict = match judge(&thread.cwd, || self.show(core, id, turn, Some(CHECKING))).await {
            Ok(None) => return,
            Ok(Some(verdict)) => verdict,
            Err(error) => {
                eprintln!("equivgate: {} was not checked: {error:#}", thread.cwd);
                // Without EquivGate only the working files can say whether this repository is one it checks.
                if !Path::new(&thread.cwd).ancestors().any(|dir| dir.join(SETTINGS).is_file()) {
                    return;
                }
                Verdict { flag: NOT_CHECKED, card: Some(no_answer(&format!("{error:#}"))) }
            }
        };
        self.show(core, id, turn, Some(verdict.flag));
        if let Some(card) = verdict.card
            && self.is_newest(id, turn)
            && self.first_time(id, &card)
            && let Err(error) = declare(core, id, &card)
        {
            eprintln!("equivgate: could not ask about thread {id}: {error:#}");
            self.ask_again(id);
        }
    }

    /// The user asked for a check in the report. The flag that asked for it goes even when nothing is there to check.
    async fn check_again(&self, core: &Core, id: &str) {
        let turn = self.supersede(id);
        self.check(core, id, turn, true).await;
        if core.state.store.lock().thread(id).is_ok_and(|thread| thread.flags.contains(CHECKING)) {
            self.show(core, id, turn, None);
        }
    }

    /// Whether the user has not yet settled this question about this code on this thread; it now counts as asked.
    fn first_time(&self, thread: &str, card: &Card) -> bool {
        let key = format!("{} {}", card.about, card.question);
        let mut asked = self.asked.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        let new = asked.insert(thread.to_owned(), key.clone()) != Some(key);
        if new {
            self.keep(&asked);
        }
        new
    }

    fn ask_again(&self, thread: &str) {
        let mut asked = self.asked.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        if asked.remove(thread).is_some() {
            self.keep(&asked);
        }
    }

    fn keep(&self, asked: &HashMap<String, String>) {
        let Some(core) = self.core.get() else { return };
        if let Err(error) = write_asked(&core.state.root, asked) {
            eprintln!("equivgate: a settled question may be asked again after a restart: {error:#}");
        }
    }

    /// The answer may settle a rule: EquivGate asks the user to confirm in its own window, and the code is then checked
    /// again. Not confirmed, nothing is decided and the card comes back.
    async fn ruled(&self, core: &Core, answer: Answered) {
        let id = &answer.thread;
        let Ok(folder) = core.state.store.lock().thread(id).map(|thread| thread.cwd) else { return };
        match confirm_rule(&folder, &answer).await {
            Ok(false) => return,
            Ok(true) => {}
            Err(error) => {
                eprintln!("equivgate: no rule was decided for {folder}: {error:#}");
                self.ask_again(id);
            }
        }
        let turn = self.supersede(id);
        self.check(core, id, turn, true).await;
    }

    /// Takes back our open card: the thread works again, or a new check began. One the user settled stays asked.
    fn take_back(&self, core: &Core, thread: &str) -> Result<()> {
        if withdraw(core, thread)? {
            self.ask_again(thread);
        }
        Ok(())
    }

    /// Makes `flag` the thread's only EquivGate flag, unless the thread has moved on since `turn`.
    fn show(&self, core: &Core, id: &str, turn: u64, flag: Option<&str>) {
        if self.is_newest(id, turn)
            && let Err(error) = self.take_back(core, id).and_then(|()| set(core, id, flag))
        {
            eprintln!("equivgate: could not update thread {id}: {error:#}");
        }
    }
}

/// For the desktop app: its window and the daemon it starts are River Pilot with the checks and the mapper, under our name.
pub fn register_product() -> Result<()> {
    river_pilot_core::modules::register(std::sync::Arc::new(Checks(ChecksModule::new(Some(crate::FLAVOR)))))?;
    river_pilot_core::modules::register(std::sync::Arc::new(crate::mapper::Mapper))
}

/// Registered once per process and never dropped, so tasks can hold it.
pub struct Checks(pub &'static ChecksModule);

impl ExtensionModule for Checks {
    fn id(&self) -> &'static str {
        "equivgate-checks"
    }

    fn label(&self) -> &'static str {
        "EquivGate checks"
    }

    fn version(&self) -> &'static str {
        env!("CARGO_PKG_VERSION")
    }

    fn flavor(&self) -> Option<AppFlavor> {
        self.0.flavor
    }

    fn supported_thread_flags(&self) -> Vec<&'static str> {
        FLAGS.to_vec()
    }

    /// A verdict is not a setting, so every change is refused but one: turning "checking" on starts a new check, also
    /// after a turn the user stopped, which left no badge. River Pilot takes none while the thread works. Its command
    /// line can ask too, which only costs a check.
    fn validate_thread_flag(&self, core: &Core, thread: Option<&Thread>, flag: &str, enabled: bool) -> Result<bool> {
        if !FLAGS.contains(&flag) {
            return Ok(false);
        }
        match thread {
            Some(thread) if may_ask(&thread.flags, flag, enabled) => {
                let (module, core, id) = (self.0, core.clone(), thread.id.clone());
                core.clone().runtime().spawn(async move { module.check_again(&core, &id).await });
                Ok(true)
            }
            _ => bail!("{flag} is EquivGate's verdict; only a check can change it"),
        }
    }

    fn on_core_start(&self, core: &Core) {
        let _ = self.0.core.set(core.clone());
        *self.0.asked.lock().unwrap_or_else(std::sync::PoisonError::into_inner) = read_asked(&core.state.root);
        let threads = core.state.store.lock().threads().unwrap_or_default();
        for thread in threads.iter().filter(|t| t.host == core.state.host && FLAGS.iter().any(|f| t.flags.contains(*f))) {
            // A check the last shutdown cut off has no result, and builds before 23 Dec 2026 judged parts of a team.
            let part = thread.placement != Placement::Retired
                && (!judged(core, thread)
                    || waits_for_others(core, thread)
                    || matches!(team_of(core, &thread.id), Team::Captain | Team::Mates { busy: true, .. }));
            let flag = match thread.flags.contains(CHECKING) {
                _ if part => None,
                true => Some(NOT_CHECKED),
                false => continue,
            };
            if let Err(error) = withdraw(core, &thread.id).and_then(|_| set(core, &thread.id, flag)) {
                eprintln!("equivgate: could not update thread {}: {error:#}", thread.id);
            }
        }
    }

    fn on_event(&self, core: &Core, name: &str, payload: &Value) {
        if name != "river-pilot-event" {
            return;
        }
        if let Some(answer) = answered(payload) {
            let (module, core) = (self.0, core.clone());
            if module.answered.lock().unwrap_or_else(std::sync::PoisonError::into_inner).insert(answer.card.clone()) {
                if NOT_SETTLED_BY.contains(&answer.choice.as_str()) {
                    module.ask_again(&answer.thread);
                }
                core.runtime().spawn(async move { module.ruled(&core, answer).await });
            }
            return;
        }
        let thread = &payload["thread"];
        if payload["kind"] != "thread" {
            return;
        }
        let Some(id) = thread["id"].as_str().map(str::to_owned) else { return };
        let (module, core) = (self.0, core.clone());
        if thread["activeTurn"] == true {
            let badge = has_badge(thread);
            if module.owe(&id, badge) || badge {
                let turn = module.supersede(&id);
                if badge {
                    core.runtime().spawn(async move { module.show(&core, &id, turn, None) });
                }
            }
        } else if thread["status"] != "running"
            && let Some(had_badge) = module.settle(&id)
            && (had_badge || ended_well(thread))
        {
            if ended_well(thread) {
                module.finish(&id);
            }
            let turn = module.supersede(&id);
            core.runtime().spawn(async move { module.check(&core, &id, turn, false).await });
        }
    }
}

/// The user's own answer to a card of ours. One that another thread gave ("acts for me") carries its id in `from`.
fn answered(event: &Value) -> Option<Answered> {
    let item = &event["item"];
    if event["kind"] != "item" || item["kind"] != "question" || item["state"] != "resolved" || !item["from"].is_null() {
        return None;
    }
    let question = &item["request"]["questions"][0];
    let (asked, answer) = (question["question"].as_str()?, &question["answer"]);
    if !asked.starts_with(ASKED_BY) || answer["skipped"] == true {
        return None;
    }
    Some(Answered {
        thread: event["threadId"].as_str()?.to_owned(),
        card: item["id"].as_str()?.to_owned(),
        question: asked.to_owned(),
        choice: answer["selected"][0].as_str()?.to_owned(),
        details: answer["text"].as_str().unwrap_or_default().to_owned(),
    })
}

/// Which rule the answer is about and what it says, by the check the card came from; `None` when it settles no rule.
fn ruling(check: &Value, answer: &Answered) -> Option<Value> {
    let decision = &check["decision"];
    if decision["question"] != answer.question.as_str() {
        return None;
    }
    let verdict = decision["ruling"]["answers"][&answer.choice].as_str()?;
    let reason: String = answer.details.chars().take(1000).collect();
    Some(json!({"rule_id": decision["ruling"]["rule_id"].as_str()?, "decision": verdict, "reason": reason}))
}

/// Whether the answer was about a rule, and the user confirmed it to EquivGate. An error means nothing was decided.
async fn confirm_rule(folder: &str, answer: &Answered) -> Result<bool> {
    if !RULE_CHOICES.contains(&answer.choice.as_str()) {
        return Ok(false);
    }
    let gate = Gate::connect("compliance_officer", PERSON_ANSWERS_WITHIN).await?;
    let newest = gate.checks_of(folder, "1").await?;
    let path = path_of(newest["checks"][0]["check_id"].as_str().context("no check of this folder")?)?;
    let check = gate.call("GET", &path, None).await?;
    let ruling = ruling(&check, answer).context("a newer check no longer asks this")?;
    gate.call("POST", &format!("{path}/rule"), Some(ruling)).await?;
    Ok(true)
}

/// Turning "checking" on is the one change the user may make, unless a check runs already.
fn may_ask(flags: &std::collections::BTreeSet<String>, flag: &str, enabled: bool) -> bool {
    flag == CHECKING && enabled && !flags.contains(CHECKING)
}

fn path_of(check: &str) -> Result<String> {
    ensure!(!check.is_empty() && check.chars().all(|c| c.is_ascii_alphanumeric() || c == '-'), "not a check: {check:?}");
    Ok(format!("/api/checks/{check}"))
}

/// What the window's report (desktop/CheckPanel.tsx) may ask EquivGate for: reading checks, running the old and the new
/// web app to try them, what is kept of a mapping, and `rule`, which only makes EquivGate ask the person at this computer in a window of its own.
pub async fn for_window(method: &str, params: &Value) -> Result<Value> {
    let text = |name: &str| params[name].as_str().with_context(|| format!("{name} is missing"));
    let patience = Duration::from_secs(30);
    match method {
        "checks" => Gate::connect("engineer", patience).await?.checks_of(text("folder")?, "20").await,
        "check" => Gate::connect("engineer", patience).await?.call("GET", &path_of(text("check")?)?, None).await,
        "apps" | "start_apps" | "stop_apps" => {
            let path = format!("{}/apps{}", path_of(text("check")?)?, if method == "stop_apps" { "/stop" } else { "" });
            // Two servers may take a while to start.
            let gate = Gate::connect("engineer", Duration::from_secs(60)).await?;
            gate.call(if method == "apps" { "GET" } else { "POST" }, &path, None).await
        }
        "rule" => {
            let (path, ruling) = (path_of(text("check")?)?, json!({"rule_id": text("rule")?, "decision": text("decision")?}));
            let gate = Gate::connect("compliance_officer", PERSON_ANSWERS_WITHIN).await?;
            gate.call("POST", &format!("{path}/rule"), Some(ruling)).await
        }
        "mapping" => crate::mapper::kept(&river_pilot_daemon::dirs::Dirs::from_env()?.root, text("thread")?),
        _ => bail!("{method} is not something the report asks for"),
    }
}

/// The thread still shows what an earlier check found.
fn has_badge(thread: &Value) -> bool {
    thread["flags"].as_array().is_some_and(|flags| flags.iter().any(|f| FLAGS.iter().any(|own| f == own)))
}

/// The turn ended by itself, not by an error or a Stop.
fn ended_well(thread: &Value) -> bool {
    matches!(thread["status"].as_str(), Some("idle" | "delegating")) && thread["stoppedByUser"] != true
}

fn set(core: &Core, id: &str, flag: Option<&str>) -> Result<()> {
    set_one_of(core, id, &FLAGS, flag)
}

/// Makes `flag` the only one of `ours` on the thread.
pub(crate) fn set_one_of(core: &Core, id: &str, ours: &[&str], flag: Option<&str>) -> Result<()> {
    let thread = {
        let mut store = core.state.store.lock();
        let mut thread = store.thread(id)?;
        for &own in ours {
            let wanted = flag == Some(own);
            if thread.flags.contains(own) != wanted {
                thread = store.set_flag(id, own, wanted)?;
            }
        }
        thread
    };
    emit_thread(core, &thread)
}

/// Nothing, when there is no such file or it cannot be read: a question asked twice is better than one never asked.
fn read_asked(root: &Path) -> HashMap<String, String> {
    std::fs::read(root.join(ASKED_FILE)).ok().and_then(|text| serde_json::from_slice(&text).ok()).unwrap_or_default()
}

fn write_asked(root: &Path, asked: &HashMap<String, String>) -> Result<()> {
    let new = root.join(format!("{ASKED_FILE}.new"));
    std::fs::write(&new, serde_json::to_vec(asked)?)?;
    Ok(std::fs::rename(new, root.join(ASKED_FILE))?)
}

/// Posts the card on Needs you. The thread does not wait for the answer, and is woken by it.
fn declare(core: &Core, id: &str, card: &Card) -> Result<()> {
    let need = DeclaredNeed {
        kind: DeclaredKind::Decision,
        url: format!("thread:{id}"),
        title: card.question.clone(),
        question: Some(card.question.clone()),
        blocked_on: Some(card.blocked_on.clone()),
        context: Some(card.context.clone()),
        recommendation: card.recommendation.clone(),
        options: card.options.clone(),
        body: None,
        due: None,
        memory: None,
        recommendations: Vec::new(),
        priority: None,
        multiple: false,
    };
    core.state.store.lock().declare_needs(id, None, &[need])?;
    needs_human::emit(core)
}

/// Resolves the thread's open EquivGate cards; whether there was one. A dismissed card counts as settled.
fn withdraw(core: &Core, id: &str) -> Result<bool> {
    let ours = format!("decision:{id}:{ASKED_BY}");
    let taken = {
        let store = core.state.store.lock();
        let open: Vec<_> = store
            .needs_human(Some(id))?
            .into_iter()
            .filter(|need| need.thread_id == id && need.id.starts_with(&ours) && !need.dismissed)
            .collect();
        for need in &open {
            store.resolve_need(id, ResolveNeed { need: need.id.clone() })?;
        }
        !open.is_empty()
    };
    if taken {
        needs_human::emit(core)?;
    }
    Ok(taken)
}

/// The thread once its turn has ended: a request settles a moment before that.
pub(crate) async fn idle(core: &Core, id: &str) -> Option<Thread> {
    let started = tokio::time::Instant::now();
    while started.elapsed() < TURN_ENDS_WITHIN {
        let thread = core.state.store.lock().thread(id).ok()?;
        if !thread.active_turn {
            return Some(thread);
        }
        tokio::time::sleep(Duration::from_millis(200)).await;
    }
    None
}

/// Whether a thread's folder is its own finished work to judge. A helper's is part of the work of the thread that
/// started it, and the thread that acts for the user (the Chief of Staff) only hands work out.
fn judged(core: &Core, thread: &Thread) -> bool {
    thread.parent.is_none()
        && thread.role.is_none()
        && !thread.memory_agent
        && !thread.delegate
        && !thread.flags.contains(crate::mapper::FLAG)
        && thread.placement != Placement::Retired
        && !started_by_an_agent(core, &thread.id)
}

/// A captain's part owners are no children of it; only its request, their first one, tells whose work they do.
fn started_by_an_agent(core: &Core, id: &str) -> bool {
    starter(&core.state.store.lock(), id).is_some_and(|starter| !starter.delegate)
}

/// The thread whose request was this one's first; `None` when the user started it.
fn starter(store: &Store, id: &str) -> Option<Thread> {
    let first = [RequestState::Completed, RequestState::Active, RequestState::Queued]
        .into_iter()
        .find_map(|state| store.requests(id, state).ok()?.into_iter().next())?;
    match first.caller {
        Caller::Thread { thread } => store.thread(&thread).ok(),
        _ => None,
    }
}

/// How a thread that the Chief of Staff started belongs to a team.
#[derive(Debug, PartialEq)]
enum Team {
    /// The user started it, or it is the captain.
    None,
    /// Its group has a captain, whose folder gets the joined work.
    Captain,
    /// Nobody leads the group. `mates` may be empty: more may still be started while the chief is busy.
    Mates { busy: bool, chief_busy: bool, mates: Vec<String> },
}

fn team_of(core: &Core, id: &str) -> Team {
    let store = core.state.store.lock();
    let Ok(thread) = store.thread(id) else { return Team::None };
    let Some(chief) = starter(&store, id) else { return Team::None };
    if leads(&store, &thread) {
        return Team::None;
    }
    let mates = mates(&store, &thread);
    if mates.iter().any(|mate| leads(&store, mate)) {
        return Team::Captain;
    }
    Team::Mates {
        busy: mates.iter().any(works),
        chief_busy: works(&chief),
        mates: mates.into_iter().map(|mate| mate.id).collect(),
    }
}

/// A captain is told of everything that happens in its own group.
pub(crate) fn leads(store: &Store, thread: &Thread) -> bool {
    thread.warp.as_ref().is_some_and(|warp| {
        let watches = store.watches(&thread.id).unwrap_or_default();
        !thread.delegate && watches.iter().any(|watch| watch.scope == WatchScope::Warp && watch.target == *warp)
    })
}

/// The other threads agents started in this one's group for the same repository. A thread the user started there works
/// on something of its own.
fn mates(store: &Store, thread: &Thread) -> Vec<Thread> {
    let (Some(warp), Some(repository)) = (&thread.warp, repository_of(Path::new(&thread.cwd))) else { return Vec::new() };
    let threads = store.threads().unwrap_or_default();
    threads
        .into_iter()
        .filter(|mate| {
            mate.warp.as_ref() == Some(warp)
                && mate.id != thread.id
                && mate.parent.is_none()
                && !mate.delegate
                && mate.placement != Placement::Retired
                && repository_of(Path::new(&mate.cwd)).as_ref() == Some(&repository)
                && starter(store, &mate.id).is_some()
        })
        .collect()
}

/// Also a thread that "Stop all" paused, or that lost the model service: River Pilot lets both go on later.
fn works(thread: &Thread) -> bool {
    thread.active_turn || thread.status.busy() || thread.stopped_by_all || thread.failed_on.is_some()
}

/// The `.git` folder that all worktrees of a repository share.
pub(crate) fn repository_of(folder: &Path) -> Option<PathBuf> {
    let git = folder.ancestors().map(|dir| dir.join(".git")).find(|git| git.exists())?;
    if git.is_dir() {
        return git.canonicalize().ok();
    }
    let link = std::fs::read_to_string(&git).ok()?;
    let own = git.parent()?.join(link.strip_prefix("gitdir:")?.trim());
    let shared = std::fs::read_to_string(own.join("commondir")).map_or_else(|_| own.clone(), |to| own.join(to.trim()));
    shared.canonicalize().ok()
}

/// A lead that waits for its team ends its turn too, but gets another one when they report back. A captain hears from
/// everyone in its group, also from those the Chief of Staff started.
pub(crate) fn waits_for_others(core: &Core, thread: &Thread) -> bool {
    let store = core.state.store.lock();
    let asked = store.outstanding_requests().unwrap_or_default();
    asked.iter().any(|request| request["callerId"] == thread.id.as_str())
        || store.threads().unwrap_or_default().iter().any(|t| {
            t.parent.as_deref() == Some(&thread.id)
                && t.placement != Placement::Retired
                && t.delegation == Some(Delegation::Working)
        })
        || (leads(&store, thread) && mates(&store, thread).iter().any(works))
}

/// EquivGate's verdict on the repository `folder` is in; `None` when it is not one EquivGate checks.
async fn judge(folder: &str, started: impl FnOnce()) -> Result<Option<Verdict>> {
    let gate = Gate::connect("engineer", Duration::from_secs(30)).await?;
    let check = gate.call("POST", "/api/checks/repository", Some(json!({"folder": folder}))).await?["check"].take();
    if check.is_null() {
        return Ok(None);
    }
    started();
    let path = format!("/api/checks/{}", check["check_id"].as_str().context("EquivGate named no check")?);
    let deadline = tokio::time::Instant::now() + CHECK_ENDS_WITHIN;
    loop {
        let check = gate.call("GET", &path, None).await?;
        if check["status"] != "RUNNING" {
            return Ok(Some(Verdict { flag: flag_for(&check), card: card_for(&check) }));
        }
        if tokio::time::Instant::now() > deadline {
            bail!("the check did not finish in {} minutes", CHECK_ENDS_WITHIN.as_secs() / 60);
        }
        tokio::time::sleep(Duration::from_millis(700)).await;
    }
}

/// Anything but a verdict this build knows is "not checked", never a pass.
fn flag_for(check: &Value) -> &'static str {
    match (check["status"].as_str(), check["verdict"].as_str()) {
        (Some("DONE"), Some("PASS")) => PASS,
        (Some("DONE"), Some("NEEDS_APPROVAL")) => DECIDE,
        (Some("DONE"), Some("BUGS" | "CANNOT_RUN")) => BUGS,
        _ => NOT_CHECKED,
    }
}

/// The question EquivGate left for the user, if any. A card it wrote in a form this build does not know is not posted.
fn card_for(check: &Value) -> Option<Card> {
    let (decision, text) = (&check["decision"], |value: &Value| value.as_str().map(str::to_owned));
    let question = text(&decision["question"]).filter(|question| question.starts_with(ASKED_BY))?;
    Some(Card {
        about: text(&decision["about"])?,
        question,
        options: decision["options"].as_array()?.iter().map(text).collect::<Option<_>>()?,
        recommendation: text(&decision["recommendation"]),
        blocked_on: text(&decision["blocked_on"])?,
        context: text(&decision["context"])?,
    })
}

/// The question when EquivGate itself gave no result, so it could not write one. Worded like its own for a check it
/// could not do (`_not_checked` in control/checks.py).
fn no_answer(reason: &str) -> Card {
    Card {
        about: reason.to_owned(),
        question: format!("{ASKED_BY}this code was not checked. Check it again?"),
        options: vec!["Check again".into(), "Leave it unchecked".into()],
        recommendation: Some("Check again".into()),
        blocked_on: "Fix the problem below first, then choose Check again.".into(),
        context: format!(
            "The problem is with EquivGate or this computer, not with the code, so the team has nothing to change. The \
             code may or may not behave like the old code.\n\n```\n{}\n```",
            reason.replace("```", "'''")
        ),
    }
}

/// EquivGate's API: `EQUIVGATE_URL` (default: this computer), with `EQUIVGATE_TOKEN` or a development token.
pub(crate) struct Gate {
    url: String,
    token: String,
    http: reqwest::Client,
}

impl Gate {
    /// `persona` names the development token to use.
    pub(crate) async fn connect(persona: &str, patience: Duration) -> Result<Self> {
        let set = |name| std::env::var(name).ok().filter(|value: &String| !value.is_empty());
        let url = set("EQUIVGATE_URL").unwrap_or_else(|| "http://127.0.0.1:7777".into());
        Self::open(url.trim_end_matches('/').to_owned(), set("EQUIVGATE_TOKEN"), persona, patience).await
    }

    pub(crate) async fn open(url: String, token: Option<String>, persona: &str, patience: Duration) -> Result<Self> {
        let http = reqwest::Client::builder().timeout(patience).build()?;
        let mut gate = Self { url, token: token.unwrap_or_default(), http };
        if gate.token.is_empty() {
            let tokens = gate.call("GET", "/api/auth/demo-tokens", None).await?;
            gate.token = tokens[persona]["token"].as_str().context("EquivGate gave no development token")?.to_owned();
        }
        Ok(gate)
    }

    /// The newest checks of a folder, one inside it or one around it.
    async fn checks_of(&self, folder: &str, limit: &str) -> Result<Value> {
        let url = reqwest::Url::parse_with_params(&format!("{}/api/checks", self.url), [("limit", limit), ("folder", folder)])?;
        self.call("GET", &format!("/api/checks?{}", url.query().unwrap_or_default()), None).await
    }

    pub(crate) async fn call(&self, method: &str, path: &str, body: Option<Value>) -> Result<Value> {
        let url = format!("{}{path}", self.url);
        let mut request = if method == "GET" { self.http.get(&url) } else { self.http.post(&url) };
        if let Some(body) = body {
            request = request.json(&body);
        }
        if !self.token.is_empty() {
            request = request.bearer_auth(&self.token);
        }
        let response = request.send().await.context("EquivGate is not reachable")?;
        let status = response.status();
        let value: Value = response.json().await.unwrap_or(Value::Null);
        if !status.is_success() {
            let why = value.get("detail").unwrap_or(&value);
            bail!("EquivGate refused ({status}): {}", why.as_str().map_or_else(|| why.to_string(), str::to_owned));
        }
        Ok(value)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_known_verdict_counts_and_everything_else_is_not_checked() {
        let flag = |status: &str, verdict: Value| flag_for(&json!({"status": status, "verdict": verdict}));
        assert_eq!(flag("DONE", json!("PASS")), PASS);
        assert_eq!(flag("DONE", json!("NEEDS_APPROVAL")), DECIDE);
        assert_eq!((flag("DONE", json!("BUGS")), flag("DONE", json!("CANNOT_RUN"))), (BUGS, BUGS));
        for (status, verdict) in [("DONE", json!("NEW")), ("DONE", Value::Null), ("NOT_CHECKED", json!("PASS"))] {
            assert_eq!(flag(status, verdict), NOT_CHECKED);
        }
        assert_eq!(flag_for(&Value::Null), NOT_CHECKED);
    }

    fn check(code: &str, question: &str) -> Value {
        json!({"status": "DONE", "verdict": "PASS", "decision": {
            "about": code, "question": question, "options": ["Ship it", "Not yet"], "recommendation": "Ship it",
            "blocked_on": "Decide.", "context": "All the same."}})
    }

    #[test]
    fn only_a_complete_question_from_equivgate_becomes_a_card() {
        let card = card_for(&check("a1", "EquivGate: is it ready?")).unwrap();
        assert_eq!((card.about.as_str(), card.options.len()), ("a1", 2));
        assert_eq!(card_for(&check("a1", "Is it ready?")), None);
        let mut incomplete = check("a1", "EquivGate: is it ready?");
        incomplete["decision"]["context"] = Value::Null;
        assert_eq!(card_for(&incomplete), None);
        assert_eq!(card_for(&json!({"status": "NOT_CHECKED", "decision": null})), None);
        let mut not_checked = check("a1", "EquivGate: check it again?");
        (not_checked["status"], not_checked["verdict"]) = (json!("NOT_CHECKED"), Value::Null);
        assert!(card_for(&not_checked).is_some() && flag_for(&not_checked) == NOT_CHECKED);
    }

    #[test]
    fn no_answer_from_equivgate_is_a_question_too() {
        let card = no_answer("EquivGate is not reachable: ``` refused");
        assert!(card.question.starts_with(ASKED_BY) && card.options.contains(card.recommendation.as_ref().unwrap()));
        assert!(card.context.contains("is not reachable") && card.context.matches("```").count() == 2);
        let module = ChecksModule::new(None);
        assert!(module.first_time("t", &card) && !module.first_time("t", &card));
        assert!(module.first_time("t", &no_answer("the check did not finish in 15 minutes")));
    }

    #[test]
    fn code_the_user_has_decided_on_is_not_asked_about_again() {
        let module = ChecksModule::new(None);
        let card = |code: &str, question: &str| card_for(&check(code, question)).unwrap();
        assert!(module.first_time("t", &card("a1", "EquivGate: ship?")));
        assert!(!module.first_time("t", &card("a1", "EquivGate: ship?")));
        assert!(module.first_time("u", &card("a1", "EquivGate: ship?")));
        assert!(module.first_time("t", &card("a1", "EquivGate: send it back?")));
        assert!(module.first_time("t", &card("b2", "EquivGate: ship?")));
        module.ask_again("t");
        assert!(module.first_time("t", &card("b2", "EquivGate: ship?")));
    }

    #[test]
    fn what_was_asked_survives_a_restart() {
        let root = std::env::temp_dir().join(format!("equivgate-asked-{}", std::process::id()));
        std::fs::create_dir_all(&root).unwrap();
        assert!(read_asked(&root).is_empty());
        let asked = HashMap::from([("t".to_owned(), "a1 EquivGate: ship?".to_owned())]);
        write_asked(&root, &asked).unwrap();
        assert_eq!(read_asked(&root), asked);
        std::fs::write(root.join(ASKED_FILE), "{broken").unwrap();
        assert!(read_asked(&root).is_empty());
        std::fs::remove_dir_all(&root).unwrap();
    }

    fn answer_event(question: &str, choice: &str, from: Value) -> Value {
        json!({"kind": "item", "threadId": "t", "item": {"id": "i", "kind": "question", "state": "resolved", "from": from,
            "request": {"questions": [{"question": question, "answer": {"selected": [choice], "text": "Legal agreed"}}]}}})
    }

    #[test]
    fn only_the_users_own_answer_to_our_card_counts() {
        let ours = "EquivGate: no bugs. Approve the rule R1?";
        let answer = answered(&answer_event(ours, "Approve the rule", Value::Null)).unwrap();
        assert_eq!((answer.thread.as_str(), answer.choice.as_str(), answer.details.as_str()), ("t", "Approve the rule", "Legal agreed"));
        assert_eq!(answered(&answer_event(ours, "Approve the rule", json!("chief"))), None);
        assert_eq!(answered(&answer_event("Approve the rule R1?", "Approve the rule", Value::Null)), None);
        let mut open = answer_event(ours, "Approve the rule", Value::Null);
        open["item"]["state"] = json!("pending");
        assert_eq!(answered(&open), None);
        let mut taken_back = answer_event(ours, "Approve the rule", Value::Null);
        taken_back["item"]["request"]["questions"][0]["answer"] = Value::Null;
        assert_eq!(answered(&taken_back), None);
    }

    #[test]
    fn an_answer_settles_only_the_rule_its_card_asked_about() {
        let ours = "EquivGate: no bugs. Approve the rule R1?";
        let check = json!({"decision": {"question": ours, "ruling": {"rule_id": "R1",
            "answers": {"Approve the rule": "APPROVED", "Reject the rule": "REJECTED"}}}});
        let said = |question: &str, choice: &str| ruling(&check, &answered(&answer_event(question, choice, Value::Null)).unwrap());
        assert_eq!(said(ours, "Reject the rule"), Some(json!({"rule_id": "R1", "decision": "REJECTED", "reason": "Legal agreed"})));
        assert_eq!(said(ours, "Not now"), None);
        assert_eq!(said("EquivGate: no bugs. Approve the rule R2?", "Approve the rule"), None);
        assert_eq!(said("EquivGate: same. Is it ready to ship?", "Ship it"), None);
    }

    #[test]
    fn only_our_flags_are_badges() {
        assert!(has_badge(&json!({"flags": ["other", PASS]})));
        assert!(!has_badge(&json!({"flags": ["other"]})) && !has_badge(&json!({"activeTurn": true})));
    }

    #[test]
    fn the_user_may_ask_for_a_check_but_set_no_verdict() {
        let flags = |own: &[&str]| own.iter().map(|flag| (*flag).to_owned()).collect();
        assert!(may_ask(&flags(&[PASS]), CHECKING, true) && may_ask(&flags(&[NOT_CHECKED, "other"]), CHECKING, true));
        assert!(may_ask(&flags(&[]), CHECKING, true), "a stopped turn leaves no badge");
        assert!(!may_ask(&flags(&[CHECKING]), CHECKING, true) && !may_ask(&flags(&[CHECKING]), CHECKING, false));
        for verdict in [PASS, DECIDE, BUGS, NOT_CHECKED] {
            assert!(!may_ask(&flags(&[BUGS]), verdict, true) && !may_ask(&flags(&[verdict]), verdict, false));
        }
    }

    #[tokio::test]
    async fn the_report_reaches_checks_and_nothing_else_of_equivgate() {
        assert_eq!(path_of("check-1a2b3c4d").unwrap(), "/api/checks/check-1a2b3c4d");
        for id in ["", "../cutover/commit", "a?b", "a/rule", "a%2Fb"] {
            assert!(path_of(id).is_err(), "{id}");
        }
        assert!(for_window("commit", &json!({})).await.is_err());
        assert!(for_window("start_apps", &json!({"check": "x/../y"})).await.is_err());
        assert!(for_window("rule", &json!({"check": "../x", "rule": "R1", "decision": "APPROVED"})).await.is_err());
    }

    #[test]
    fn a_turn_that_failed_or_was_stopped_did_not_end_well() {
        assert!(ended_well(&json!({"status": "idle"})) && ended_well(&json!({"status": "delegating"})));
        assert!(!ended_well(&json!({"status": "failed"})));
        assert!(!ended_well(&json!({"status": "idle", "stoppedByUser": true})));
    }

    #[test]
    fn a_thread_that_moved_on_leaves_its_older_check_behind() {
        let module = ChecksModule::new(None);
        let first = module.supersede("a");
        module.supersede("b");
        assert!(module.is_newest("a", first));
        let second = module.supersede("a");
        assert!(!module.is_newest("a", first) && module.is_newest("a", second));
    }

    #[test]
    fn a_check_that_is_owed_is_run_once() {
        let module = ChecksModule::new(None);
        assert_eq!(module.settle("a"), None);
        assert!(module.owe("a", true) && !module.owe("a", false));
        assert_eq!((module.settle("a"), module.settle("a")), (Some(true), None));
    }

    #[test]
    fn the_last_of_a_team_to_finish_has_its_work() {
        let module = ChecksModule::new(None);
        module.finish("a");
        assert!(!module.ended_after("b", "a"), "b has not finished");
        module.finish("b");
        assert!(module.ended_after("b", "a") && !module.ended_after("a", "b"));
        module.finish("a");
        assert!(module.ended_after("a", "b") && !module.ended_after("a", "a"));
    }

    #[test]
    fn all_worktrees_of_a_repository_are_one_repository() {
        let root = std::env::temp_dir().join(format!("equivgate-worktrees-{}", std::process::id()));
        for folder in ["app/.git/worktrees/part", "app/modern", "part/modern", "other/.git", "plain"] {
            std::fs::create_dir_all(root.join(folder)).unwrap();
        }
        std::fs::write(root.join("part/.git"), format!("gitdir: {}\n", root.join("app/.git/worktrees/part").display())).unwrap();
        std::fs::write(root.join("app/.git/worktrees/part/commondir"), "../..\n").unwrap();
        let of = |folder: &str| repository_of(&root.join(folder));
        assert!(of("app").is_some() && of("app") == of("part") && of("app/modern") == of("part/modern"));
        assert_ne!(of("app"), of("other"));
        assert_eq!(of("plain"), None);
        std::fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn agents_get_nothing_from_this_module() {
        let checks = Checks(ChecksModule::new(None));
        assert!(checks.tools().is_empty() && checks.host_instructions().is_none());
        assert!(checks.builtin_skills().is_empty() && checks.optional_skills().is_empty());
    }
}
