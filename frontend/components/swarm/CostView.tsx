"use client";

import type { SwarmMessage, SwarmUsage } from "@/lib/types";
import { EmptyState } from "../ui";
import { parseTs, type SwarmSnapshot } from "./model";
import { StatusChip } from "./parts";

interface TaskCost {
  id: string;
  title: string;
  worker: string;
  status: string;
  attempts: number;
  workerSeconds: number;
  checkSeconds: number;
  modelCalls: number;
  inputTokens: number;
  outputTokens: number;
  cost: number | null;
}

const CHECK_KINDS = new Set(["verdict", "critique", "escalation"]);

export function duration(seconds: number): string {
  if (seconds < 1) return seconds > 0 ? "<1s" : "0s";
  const s = Math.round(seconds);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

export function tokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 10_000) return `${Math.round(n / 1000)}k`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

function money(cost: number | null): string {
  if (cost === null) return "—";
  return cost < 0.01 ? `$${cost.toFixed(4)}` : `$${cost.toFixed(2)}`;
}

export function usageOf(message: SwarmMessage): SwarmUsage | null {
  const usage = (message.payload as { usage?: SwarmUsage }).usage;
  return usage && typeof usage === "object" ? usage : null;
}

/** Per-task model time, tokens and cost, summed over every attempt (rule rounds included). */
export function costByTask(messages: SwarmMessage[], snapshot: SwarmSnapshot): TaskCost[] {
  const rows = new Map<string, TaskCost>();
  for (const t of snapshot.tasks) {
    rows.set(t.id, {
      id: t.id, title: t.title, worker: t.worker ?? "", status: t.status, attempts: 0, workerSeconds: 0,
      checkSeconds: 0, modelCalls: 0, inputTokens: 0, outputTokens: 0, cost: null,
    });
  }
  for (const m of messages) {
    const row = m.task_id ? rows.get(m.task_id) : undefined;
    const usage = usageOf(m);
    if (!row || !usage) continue;
    if (m.kind === "submission") {
      row.attempts += 1;
      row.workerSeconds += usage.seconds ?? 0;
    } else if (CHECK_KINDS.has(m.kind)) {
      row.checkSeconds += usage.seconds ?? 0;
    } else {
      continue;
    }
    row.modelCalls += usage.model_calls ?? 0;
    row.inputTokens += usage.input_tokens ?? 0;
    row.outputTokens += usage.output_tokens ?? 0;
    if (usage.cost !== null && usage.cost !== undefined) row.cost = (row.cost ?? 0) + usage.cost;
  }
  return [...rows.values()];
}

export function CostView({ messages, snapshot }: { messages: SwarmMessage[]; snapshot: SwarmSnapshot }) {
  const rows = costByTask(messages, snapshot);
  const recorded = messages.some((m) => usageOf(m) !== null);
  if (rows.length === 0) return <EmptyState>No tasks yet.</EmptyState>;
  if (!recorded) {
    return <EmptyState>This run was recorded before the swarm tracked time and tokens. Start a new run to see them.</EmptyState>;
  }

  const sum = (pick: (r: TaskCost) => number) => rows.reduce((acc, r) => acc + pick(r), 0);
  const totalTokens = sum((r) => r.inputTokens + r.outputTokens);
  const costs = rows.filter((r) => r.cost !== null);
  const totalCost = costs.length ? costs.reduce((acc, r) => acc + (r.cost ?? 0), 0) : null;
  const wall = messages.length > 1 ? (parseTs(messages[messages.length - 1].ts) - parseTs(messages[0].ts)) / 1000 : 0;
  const maxTokens = Math.max(1, ...rows.map((r) => r.inputTokens + r.outputTokens));

  const tiles = [
    { label: "Wall clock", value: duration(wall), hint: "first to last board message" },
    { label: "Worker model time", value: duration(sum((r) => r.workerSeconds)), hint: "summed over workers working in parallel" },
    { label: "Verification time", value: duration(sum((r) => r.checkSeconds)), hint: "deterministic checks, plus the reviewer" },
    { label: "Tokens", value: tokens(totalTokens), hint: `${tokens(sum((r) => r.inputTokens))} in · ${tokens(sum((r) => r.outputTokens))} out · ${sum((r) => r.modelCalls)} model calls` },
    { label: "Cost", value: money(totalCost), hint: totalCost === null ? "the model gateway reports no prices" : "as reported by the model gateway" },
  ];

  return (
    <div className="max-h-[640px] overflow-y-auto">
      <div className="grid grid-cols-2 gap-px border-b border-line bg-line sm:grid-cols-5">
        {tiles.map((t) => (
          <div key={t.label} className="bg-surface px-4 py-2.5" title={t.hint}>
            <div className="text-[11.5px] text-fg-3">{t.label}</div>
            <div className="text-[17px] font-medium tabular-nums text-fg">{t.value}</div>
            <div className="truncate text-[11px] text-fg-4">{t.hint}</div>
          </div>
        ))}
      </div>
      <table className="w-full text-[12.5px]">
        <thead>
          <tr className="border-b border-line text-left text-[11.5px] text-fg-3">
            <th className="px-4 py-1.5 font-normal">Task</th>
            <th className="px-2 py-1.5 font-normal">Worker</th>
            <th className="px-2 py-1.5 text-right font-normal">Attempts</th>
            <th className="px-2 py-1.5 text-right font-normal">Worker time</th>
            <th className="px-2 py-1.5 text-right font-normal">Check time</th>
            <th className="px-2 py-1.5 font-normal">Tokens (in / out)</th>
            <th className="px-4 py-1.5 text-right font-normal">Cost</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const total = r.inputTokens + r.outputTokens;
            return (
              <tr key={r.id} className="border-b border-line last:border-0 hover:bg-hover">
                <td className="max-w-[280px] px-4 py-1.5">
                  <div className="flex items-center gap-2">
                    <StatusChip status={r.status} withLabel={false} />
                    <span className="font-mono text-fg-3">{r.id}</span>
                    <span className="truncate text-fg-2" title={r.title}>{r.title}</span>
                  </div>
                </td>
                <td className="px-2 py-1.5 text-fg-2">{r.worker}</td>
                <td className="px-2 py-1.5 text-right tabular-nums text-fg-2">{r.attempts}</td>
                <td className="px-2 py-1.5 text-right tabular-nums text-fg">{duration(r.workerSeconds)}</td>
                <td className="px-2 py-1.5 text-right tabular-nums text-fg-2">{duration(r.checkSeconds)}</td>
                <td className="px-2 py-1.5">
                  <div className="flex items-center gap-2">
                    <div className="h-1.5 w-20 overflow-hidden rounded-full bg-surface-3" aria-hidden>
                      <div className="h-full rounded-full bg-accent" style={{ width: `${(total / maxTokens) * 100}%` }} />
                    </div>
                    <span className="tabular-nums text-fg-2">
                      {total ? `${tokens(r.inputTokens)} / ${tokens(r.outputTokens)}` : "—"}
                    </span>
                  </div>
                </td>
                <td className="px-4 py-1.5 text-right tabular-nums text-fg-2">{money(r.cost)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
