/**
 * Rebuilds what the swarm looked like after any post on its board, so the graph can replay a run
 * step by step. It follows the same moves the server's task tracker accepts (swarm/board.py).
 */
import type { SwarmCritique, SwarmMessage, SwarmPlan } from "@/lib/types";

export type Role = "coordinator" | "worker" | "verifier" | "board";
export type AgentActivity = "idle" | "working" | "reviewing" | "waiting" | "done" | "escalated";

export interface TaskState {
  id: string;
  title: string;
  worker: string | null;
  verifier: string | null;
  ownedFiles: string[];
  status: string;
  attempts: number;
  lastCritique: SwarmCritique | null;
}

export interface AgentState {
  name: string;
  role: Role;
  pod: number | null; // which verifier pod (1-based); null for the Coordinator
  activity: AgentActivity;
  tasks: string[];
  sent: number;
  received: number;
}

export interface SwarmSnapshot {
  plan: SwarmPlan | null;
  maxAttempts: number;
  tasks: TaskState[];
  agents: AgentState[];
  /** Agent A is waiting on agent B (dashed edges in the graph). */
  waiting: [string, string][];
  integration: { candidate: string | null; replay: string | null; done: boolean };
  escalated: string[];
  finished: boolean;
  /** "migration" (Loop 1), or "rule" once compliance approved rules and the swarm applies them (Loop 2). */
  round: "migration" | "rule";
}

export function roleOf(name: string): Role {
  if (name === "Coordinator") return "coordinator";
  if (name.startsWith("Worker-")) return "worker";
  if (name.startsWith("Verifier-")) return "verifier";
  return "board";
}

export function agentNumber(name: string): number {
  return Number(name.split("-")[1] ?? 0);
}

/** Worker-k is reviewed by Verifier-ceil(k/2); a pod is one Verifier and its Workers. */
export function podOf(name: string): number | null {
  const role = roleOf(name);
  if (role === "worker") return Math.ceil(agentNumber(name) / 2);
  if (role === "verifier") return agentNumber(name);
  return null;
}

export function snapshotAt(messages: SwarmMessage[], cursor: number): SwarmSnapshot {
  const upto = messages.slice(0, Math.max(0, cursor + 1));
  const planMsg = upto.find((m) => m.kind === "plan");
  const plan = (planMsg?.payload?.plan as SwarmPlan | undefined) ?? null;
  const maxAttempts = Number(planMsg?.payload?.max_attempts ?? 3);

  const tasks = new Map<string, TaskState>();
  const sent = new Map<string, number>();
  const received = new Map<string, number>();
  let integration = { candidate: null as string | null, replay: null as string | null, done: false };
  let finished = false;
  let round: "migration" | "rule" = "migration";

  for (const m of upto) {
    sent.set(m.author, (sent.get(m.author) ?? 0) + 1);
    for (const r of m.mentions) received.set(r, (received.get(r) ?? 0) + 1);
    if (m.kind === "integration") {
      if (m.payload?.candidate) integration.candidate = m.text;
      if (m.payload?.replay) {
        integration.replay = m.text;
        integration.done = true;
        finished = true;
      }
    }
    if (m.kind === "summary") finished = true;
    if (m.kind === "rule_round") {
      // Loop 2 reopens the swarm: integration starts over once the reopened tasks are DONE again.
      round = "rule";
      finished = false;
      integration = { candidate: null, replay: null, done: false };
    }
    if (!m.task_id || !m.status) continue;
    if (m.status === "ASSIGNED") {
      const spec = (m.payload?.task ?? {}) as { title?: string; worker?: string; verifier?: string; owned_files?: string[] };
      tasks.set(m.task_id, {
        id: m.task_id,
        title: spec.title ?? m.task_id,
        worker: spec.worker ?? null,
        verifier: spec.verifier ?? null,
        ownedFiles: spec.owned_files ?? [],
        status: "ASSIGNED",
        attempts: 0,
        lastCritique: null,
      });
      continue;
    }
    const task = tasks.get(m.task_id);
    if (!task) continue;
    if (m.status === "IN_REVIEW") task.attempts += 1;
    if (m.payload?.critique) task.lastCritique = m.payload.critique as SwarmCritique;
    task.status = m.status;
  }

  const names = new Set<string>(["Coordinator", ...(plan?.workers ?? []), ...(plan?.verifiers ?? [])]);
  for (const t of tasks.values()) {
    if (t.worker) names.add(t.worker);
    if (t.verifier) names.add(t.verifier);
  }

  const waiting: [string, string][] = [];
  const busy = new Map<string, AgentActivity>();
  const mark = (name: string | null, a: AgentActivity) => {
    if (!name) return;
    const rank: AgentActivity[] = ["idle", "done", "waiting", "reviewing", "working", "escalated"];
    const prev = busy.get(name) ?? "idle";
    if (rank.indexOf(a) > rank.indexOf(prev)) busy.set(name, a);
  };
  for (const t of tasks.values()) {
    if (t.status === "ASSIGNED" || t.status === "REVISION_REQUESTED") {
      mark(t.worker, "working");
      if (t.verifier && t.worker) waiting.push([t.verifier, t.worker]);
    } else if (t.status === "IN_REVIEW") {
      mark(t.verifier, "reviewing");
      mark(t.worker, "waiting");
      if (t.worker && t.verifier) waiting.push([t.worker, t.verifier]);
    } else if (t.status === "ESCALATED") {
      mark(t.worker, "escalated");
    }
  }
  const open = [...tasks.values()].some((t) => t.status !== "DONE" && t.status !== "ESCALATED");
  if (open || (tasks.size > 0 && !finished)) mark("Coordinator", open ? "waiting" : "working");
  if (open) {
    for (const t of tasks.values()) {
      if (t.status !== "DONE" && t.status !== "ESCALATED" && t.worker) waiting.push(["Coordinator", t.worker]);
    }
  }

  const agents: AgentState[] = [...names].map((name) => {
    const mine = [...tasks.values()].filter((t) => t.worker === name || t.verifier === name);
    let activity = busy.get(name) ?? "idle";
    if (activity === "idle" && mine.length > 0 && mine.every((t) => t.status === "DONE")) activity = "done";
    if (activity === "idle" && name === "Coordinator" && finished) activity = "done";
    return {
      name,
      role: roleOf(name),
      pod: podOf(name),
      activity,
      tasks: mine.map((t) => t.id),
      sent: sent.get(name) ?? 0,
      received: received.get(name) ?? 0,
    };
  });
  agents.sort((a, b) => order(a.name) - order(b.name));

  return {
    plan,
    maxAttempts,
    tasks: [...tasks.values()],
    agents,
    waiting: dedupe(waiting),
    integration,
    escalated: [...tasks.values()].filter((t) => t.status === "ESCALATED").map((t) => t.id),
    finished,
    round,
  };
}

function order(name: string): number {
  const role = roleOf(name);
  return (role === "coordinator" ? 0 : role === "worker" ? 100 : 200) + agentNumber(name);
}

function dedupe(pairs: [string, string][]): [string, string][] {
  const seen = new Set<string>();
  return pairs.filter(([a, b]) => {
    const key = `${a}>${b}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function parseTs(ts: string): number {
  const t = new Date(ts.endsWith("Z") || ts.includes("+") ? ts : `${ts}Z`).getTime();
  return Number.isNaN(t) ? 0 : t;
}

export function clock(ts: string): string {
  const t = parseTs(ts);
  return t ? new Date(t).toLocaleTimeString([], { hour12: false }) : ts;
}

export function elapsed(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `+${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `+${m}m ${s % 60}s`;
  return `+${Math.floor(m / 60)}h ${m % 60}m`;
}
