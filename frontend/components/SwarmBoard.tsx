"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { fetchSwarmBoard } from "@/lib/api";
import type { SwarmCritique, SwarmMessage, SwarmPlan, SwarmTask } from "@/lib/types";

/** Mount with key={runId}: a new run starts a new board. */
interface SwarmBoardProps {
  runId: string;
  token: string | null;
  /** Keep polling while the run is still generating. */
  live: boolean;
}

const POLL_MS = 1000;

const STATUS_STYLE: Record<string, string> = {
  ASSIGNED: "border-slate-500/50 bg-slate-500/10 text-slate-300",
  IN_REVIEW: "border-sky-500/50 bg-sky-500/10 text-sky-300",
  REVISION_REQUESTED: "border-amber-500/50 bg-amber-500/10 text-amber-300",
  DONE: "border-emerald-500/50 bg-emerald-500/10 text-emerald-300",
  ESCALATED: "border-rose-500/60 bg-rose-500/15 text-rose-300",
};

function roleOf(name: string): "coordinator" | "worker" | "verifier" | "board" {
  if (name === "Coordinator") return "coordinator";
  if (name.startsWith("Worker-")) return "worker";
  if (name.startsWith("Verifier-")) return "verifier";
  return "board";
}

const ROLE_STYLE = {
  coordinator: { avatar: "bg-violet-500/25 text-violet-200 border-violet-400/50", name: "text-violet-300" },
  worker: { avatar: "bg-sky-500/20 text-sky-200 border-sky-400/50", name: "text-sky-300" },
  verifier: { avatar: "bg-emerald-500/20 text-emerald-200 border-emerald-400/50", name: "text-emerald-300" },
  board: { avatar: "bg-slate-600/30 text-slate-300 border-slate-500/50", name: "text-slate-400" },
};

function initials(name: string): string {
  const [word, num] = name.split("-");
  return num ? `${word[0]}${num}` : word.slice(0, 2);
}

function time(ts: string): string {
  const d = new Date(ts.endsWith("Z") || ts.includes("+") ? ts : `${ts}Z`);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleTimeString([], { hour12: false });
}

function StatusChip({ status }: { status: string }) {
  return (
    <span
      className={`rounded border px-1.5 py-px font-mono text-[10px] tracking-wide ${STATUS_STYLE[status] ?? STATUS_STYLE.ASSIGNED}`}
    >
      {status.replace("_", " ")}
    </span>
  );
}

function Avatar({ name, size = "md" }: { name: string; size?: "sm" | "md" }) {
  const style = ROLE_STYLE[roleOf(name)];
  const dims = size === "sm" ? "h-6 w-6 text-[10px]" : "h-8 w-8 text-[11px]";
  return (
    <div className={`flex shrink-0 items-center justify-center rounded-md border font-mono font-semibold ${dims} ${style.avatar}`}>
      {initials(name)}
    </div>
  );
}

/** Message text with @mentions highlighted, as in a chat client. */
function MessageText({ text }: { text: string }) {
  const parts = text.split(/(@(?:Coordinator|Worker-\d+|Verifier-\d+)\b)/g);
  return (
    <p className="whitespace-pre-wrap break-words text-[13px] leading-relaxed text-slate-200">
      {parts.map((part, i) =>
        part.startsWith("@") ? (
          <span key={i} className={`rounded bg-white/5 px-0.5 font-medium ${ROLE_STYLE[roleOf(part.slice(1))].name}`}>
            {part}
          </span>
        ) : (
          <span key={i}>{part}</span>
        )
      )}
    </p>
  );
}

function DiffView({ diff }: { diff: string }) {
  if (!diff.trim()) return <p className="font-mono text-[11px] text-slate-500">No changes.</p>;
  return (
    <pre className="max-h-72 overflow-auto rounded border border-[#1e2638] bg-[#050608] p-2 font-mono text-[11px] leading-snug">
      {diff.split("\n").map((line, i) => {
        const color = line.startsWith("+++") || line.startsWith("---")
          ? "text-slate-400"
          : line.startsWith("+")
            ? "text-emerald-300 bg-emerald-500/5"
            : line.startsWith("-")
              ? "text-rose-300 bg-rose-500/5"
              : line.startsWith("@@")
                ? "text-violet-300"
                : "text-slate-400";
        return (
          <div key={i} className={color}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}

function CritiqueView({ critique }: { critique: SwarmCritique }) {
  const rows: [string, string][] = [
    ["Function", critique.function],
    ["Legacy behaviour", critique.legacy_behavior],
    ["Observed divergence", critique.observed_divergence],
    ["Required fix", critique.required_fix],
  ];
  return (
    <div className="rounded border border-amber-500/30 bg-amber-950/10 p-2">
      <div className="mb-1 flex items-center gap-2 font-mono text-[10px] uppercase tracking-wide text-amber-300/80">
        Critique · attempt {critique.attempt} · {critique.check} check
      </div>
      <dl className="grid grid-cols-[140px_1fr] gap-x-3 gap-y-1 text-[12px]">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="font-mono text-[11px] text-slate-500">{label}</dt>
            <dd className={`whitespace-pre-wrap break-words ${label === "Function" ? "font-mono text-amber-200" : "text-slate-200"}`}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function PlanView({ plan }: { plan: SwarmPlan }) {
  return (
    <div className="space-y-2">
      <p className="text-[12px] text-slate-400">{plan.rationale}</p>
      <table className="w-full font-mono text-[11px]">
        <thead>
          <tr className="text-left text-slate-500">
            <th className="py-0.5 pr-2 font-normal">Task</th>
            <th className="pr-2 font-normal">Legacy</th>
            <th className="pr-2 font-normal">Owns</th>
            <th className="font-normal">Pair</th>
          </tr>
        </thead>
        <tbody>
          {plan.tasks.map((t) => (
            <tr key={t.id} className="border-t border-[#1e2638] text-slate-300">
              <td className="py-0.5 pr-2 text-slate-400">{t.id}</td>
              <td className="pr-2">{t.legacy_files.join(", ")}</td>
              <td className="pr-2">{t.owned_files.join(", ")}</td>
              <td>
                <span className="text-sky-300">{t.worker}</span> → <span className="text-emerald-300">{t.verifier}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Details({ message }: { message: SwarmMessage }) {
  const payload = message.payload as Record<string, unknown>;
  if (message.kind === "plan" && payload.plan) return <PlanView plan={payload.plan as SwarmPlan} />;
  if (payload.critique) return <CritiqueView critique={payload.critique as SwarmCritique} />;
  if (message.kind === "submission") return <DiffView diff={String(payload.diff ?? "")} />;
  if (message.kind === "assignment") {
    const task = (payload.task ?? {}) as { owned_files?: string[]; contract?: Record<string, unknown> };
    const sources = Object.keys((payload.legacy_sources ?? {}) as Record<string, string>);
    return (
      <div className="space-y-1 font-mono text-[11px] text-slate-400">
        <div>Owns (isolated branch): <span className="text-slate-200">{(task.owned_files ?? []).join(", ")}</span></div>
        <div>Legacy sources attached: <span className="text-slate-200">{sources.join(", ") || "none"}</span></div>
        {task.contract && (
          <pre className="max-h-48 overflow-auto rounded border border-[#1e2638] bg-[#050608] p-2 text-[11px] text-slate-300">
            {JSON.stringify(task.contract, null, 2)}
          </pre>
        )}
      </div>
    );
  }
  return (
    <pre className="max-h-48 overflow-auto rounded border border-[#1e2638] bg-[#050608] p-2 font-mono text-[11px] text-slate-300">
      {JSON.stringify(payload, null, 2)}
    </pre>
  );
}

function hasDetails(message: SwarmMessage): boolean {
  return Object.keys(message.payload ?? {}).length > 0;
}

function detailLabel(message: SwarmMessage): string {
  if (message.kind === "plan") return "Show plan";
  if (message.payload?.critique) return "Show critique";
  if (message.kind === "submission") return "Show diff";
  if (message.kind === "assignment") return "Show task payload";
  return "Show details";
}

function Message({ message, grouped }: { message: SwarmMessage; grouped: boolean }) {
  const [open, setOpen] = useState(message.kind === "critique" || message.kind === "escalation");
  const role = roleOf(message.author);
  const escalated = message.status === "ESCALATED";
  return (
    <div
      className={`group flex gap-2.5 px-3 ${grouped ? "pt-0.5" : "pt-2.5"} pb-1 hover:bg-white/[0.02] ${
        escalated ? "border-l-2 border-rose-500/70 bg-rose-950/10" : "border-l-2 border-transparent"
      }`}
    >
      <div className="w-8">{!grouped && <Avatar name={message.author} />}</div>
      <div className="min-w-0 flex-1">
        {!grouped && (
          <div className="flex items-baseline gap-2">
            <span className={`text-[13px] font-semibold ${ROLE_STYLE[role].name}`}>{message.author}</span>
            <span className="font-mono text-[10px] text-slate-500">{time(message.ts)}</span>
          </div>
        )}
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <MessageText text={message.text} />
          </div>
          <div className="flex shrink-0 items-center gap-1.5 pt-0.5">
            {message.task_id && <span className="font-mono text-[10px] text-slate-500">{message.task_id}</span>}
            {message.status && <StatusChip status={message.status} />}
          </div>
        </div>
        {hasDetails(message) && (
          <div className="mt-1">
            <button
              type="button"
              onClick={() => setOpen((v) => !v)}
              className="font-mono text-[10px] text-slate-500 hover:text-slate-300"
            >
              {open ? "▾ Hide" : `▸ ${detailLabel(message)}`}
            </button>
            {open && (
              <div className="mt-1">
                <Details message={message} />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function AttemptDots({ task }: { task: SwarmTask }) {
  return (
    <div className="flex gap-0.5" title={`${task.attempts} of ${task.max_attempts} reviews used`}>
      {Array.from({ length: task.max_attempts }).map((_, i) => {
        const used = i < task.attempts;
        const color = !used
          ? "bg-slate-700"
          : task.status === "ESCALATED"
            ? "bg-rose-400"
            : task.status === "DONE" && i === task.attempts - 1
              ? "bg-emerald-400"
              : "bg-amber-400";
        return <span key={i} className={`h-1.5 w-3 rounded-sm ${color}`} />;
      })}
    </div>
  );
}

function TaskCard({ task, selected, onSelect }: { task: SwarmTask; selected: boolean; onSelect: () => void }) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`w-full rounded border px-2 py-1.5 text-left transition ${
        selected ? "border-sky-500/60 bg-sky-500/10" : "border-[#1e2638] bg-[#050608] hover:border-slate-500"
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[11px] text-slate-300">{task.task_id}</span>
        <StatusChip status={task.status} />
      </div>
      <div className="mt-0.5 truncate font-mono text-[11px] text-slate-400" title={task.owned_files.join(", ")}>
        {task.owned_files.join(", ")}
      </div>
      <div className="mt-1 flex items-center justify-between">
        <span className="font-mono text-[10px]">
          <span className="text-sky-300">{task.worker}</span>
          <span className="text-slate-600"> → </span>
          <span className="text-emerald-300">{task.verifier}</span>
        </span>
        <AttemptDots task={task} />
      </div>
    </button>
  );
}

type Filter = { kind: "all" } | { kind: "agent"; name: string } | { kind: "task"; id: string };

export function SwarmBoard({ runId, token, live }: SwarmBoardProps) {
  const [messages, setMessages] = useState<SwarmMessage[]>([]);
  const [tasks, setTasks] = useState<SwarmTask[]>([]);
  const [plan, setPlan] = useState<SwarmPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>({ kind: "all" });
  const [follow, setFollow] = useState(true);
  const lastId = useRef(0);
  const feedRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!token) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      try {
        const board = await fetchSwarmBoard(runId, token, lastId.current);
        if (stopped) return;
        if (board.messages.length > 0) {
          lastId.current = board.last_id;
          setMessages((prev) => [...prev, ...board.messages.filter((m) => !prev.some((p) => p.id === m.id))]);
        }
        setTasks(board.tasks);
        if (board.plan) setPlan(board.plan);
        setError(null);
      } catch (err) {
        if (!stopped) setError(err instanceof Error ? err.message : String(err));
      }
      if (!stopped && live) timer = setTimeout(tick, POLL_MS);
    };
    tick();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [runId, token, live]);

  const visible = useMemo(() => {
    if (filter.kind === "agent") return messages.filter((m) => m.mentions.includes(filter.name));
    if (filter.kind === "task") return messages.filter((m) => m.task_id === filter.id);
    return messages;
  }, [messages, filter]);

  useEffect(() => {
    if (follow && feedRef.current) feedRef.current.scrollTop = feedRef.current.scrollHeight;
  }, [visible, follow]);

  const agents = useMemo(() => ["Coordinator", ...(plan?.workers ?? []), ...(plan?.verifiers ?? [])], [plan]);
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const t of tasks) c[t.status] = (c[t.status] ?? 0) + 1;
    return c;
  }, [tasks]);
  const busy = useMemo(() => {
    // An agent is busy while a task it works on or reviews waits on it.
    const set = new Set<string>();
    for (const t of tasks) {
      if ((t.status === "ASSIGNED" || t.status === "REVISION_REQUESTED") && t.worker) set.add(t.worker);
      if (t.status === "IN_REVIEW" && t.verifier) set.add(t.verifier);
    }
    return set;
  }, [tasks]);

  const filterTitle =
    filter.kind === "agent"
      ? `Inbox of @${filter.name}: only the posts that tag it (all it ever receives)`
      : filter.kind === "task"
        ? `Thread for ${filter.id}`
        : "All activity";

  return (
    <section className="rounded-lg border border-[#1e2638] bg-[#0b0e14]">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1e2638] px-4 py-2.5">
        <div className="flex items-center gap-2.5">
          <span className={`h-2 w-2 rounded-full ${live ? "animate-pulse bg-emerald-400" : "bg-slate-500"}`} />
          <h2 className="font-mono text-xs font-semibold uppercase tracking-wider text-white"># migration-swarm</h2>
          <span className="font-mono text-[11px] text-slate-500">{runId}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-slate-400">
          {plan && (
            <span>
              {plan.tasks.length} tasks · {plan.workers.length} workers (cap {plan.max_workers}) · {plan.verifiers.length} verifiers
            </span>
          )}
          {["DONE", "IN_REVIEW", "REVISION_REQUESTED", "ESCALATED"].map((s) =>
            counts[s] ? (
              <span key={s} className="flex items-center gap-1">
                <StatusChip status={s} />
                <span>{counts[s]}</span>
              </span>
            ) : null
          )}
        </div>
      </header>

      {error && <div className="border-b border-amber-500/30 px-4 py-1.5 font-mono text-[11px] text-amber-300">{error}</div>}

      <div className="grid grid-cols-1 lg:grid-cols-[220px_1fr_260px]">
        {/* Agents */}
        <aside className="border-b border-[#1e2638] p-3 lg:border-b-0 lg:border-r">
          <div className="mb-1.5 font-mono text-[10px] uppercase tracking-wide text-slate-500">Agents</div>
          <button
            type="button"
            onClick={() => setFilter({ kind: "all" })}
            className={`mb-1 w-full rounded px-2 py-1 text-left font-mono text-[12px] ${
              filter.kind === "all" ? "bg-white/5 text-white" : "text-slate-400 hover:text-slate-200"
            }`}
          >
            # all activity
          </button>
          {agents.map((name) => {
            const pairedWorkers = plan ? Object.entries(plan.pairing).filter(([, v]) => v === name).map(([w]) => w) : [];
            const selected = filter.kind === "agent" && filter.name === name;
            return (
              <button
                type="button"
                key={name}
                onClick={() => setFilter({ kind: "agent", name })}
                className={`flex w-full items-center gap-2 rounded px-2 py-1 text-left ${
                  selected ? "bg-white/5" : "hover:bg-white/[0.03]"
                }`}
              >
                <Avatar name={name} size="sm" />
                <div className="min-w-0 flex-1">
                  <div className={`truncate text-[12px] ${ROLE_STYLE[roleOf(name)].name}`}>{name}</div>
                  {pairedWorkers.length > 0 && (
                    <div className="truncate font-mono text-[10px] text-slate-500">reviews {pairedWorkers.join(", ")}</div>
                  )}
                </div>
                <span
                  className={`h-1.5 w-1.5 rounded-full ${busy.has(name) && live ? "bg-amber-400" : "bg-slate-600"}`}
                  title={busy.has(name) ? "working" : "idle"}
                />
              </button>
            );
          })}
          <p className="mt-3 text-[11px] leading-snug text-slate-500">
            Agents never read this board. Pick one to see its inbox: the only posts the router delivered to it.
          </p>
        </aside>

        {/* Feed */}
        <div className="flex min-w-0 flex-col">
          <div className="flex items-center justify-between border-b border-[#1e2638] px-3 py-1.5">
            <span className="font-mono text-[11px] text-slate-400">{filterTitle}</span>
            <label className="flex items-center gap-1.5 font-mono text-[10px] text-slate-500">
              <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
              follow
            </label>
          </div>
          <div ref={feedRef} className="h-[460px] overflow-y-auto pb-2">
            {visible.length === 0 ? (
              <p className="p-4 font-mono text-[12px] text-slate-500">
                {live ? "Waiting for the Coordinator's plan..." : "No posts."}
              </p>
            ) : (
              visible.map((m, i) => {
                const prev = visible[i - 1];
                const grouped =
                  Boolean(prev) &&
                  prev.author === m.author &&
                  new Date(m.ts).getTime() - new Date(prev.ts).getTime() < 60_000 &&
                  m.kind !== "plan";
                return <Message key={m.id} message={m} grouped={grouped} />;
              })
            )}
          </div>
        </div>

        {/* Tasks */}
        <aside className="border-t border-[#1e2638] p-3 lg:border-l lg:border-t-0">
          <div className="mb-1.5 flex items-center justify-between font-mono text-[10px] uppercase tracking-wide text-slate-500">
            <span>Tasks</span>
            <span className="normal-case">reviews used / {tasks[0]?.max_attempts ?? 3}</span>
          </div>
          <div className="max-h-[460px] space-y-1.5 overflow-y-auto">
            {tasks.length === 0 ? (
              <p className="font-mono text-[11px] text-slate-500">No tasks yet.</p>
            ) : (
              tasks.map((t) => (
                <TaskCard
                  key={t.task_id}
                  task={t}
                  selected={filter.kind === "task" && filter.id === t.task_id}
                  onSelect={() =>
                    setFilter(filter.kind === "task" && filter.id === t.task_id ? { kind: "all" } : { kind: "task", id: t.task_id })
                  }
                />
              ))
            )}
          </div>
        </aside>
      </div>
    </section>
  );
}
