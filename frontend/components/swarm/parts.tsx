"use client";

import type { SwarmCritique, SwarmMessage, SwarmPlan } from "@/lib/types";
import { Avatar, TaskStatus } from "../ui";
import { roleOf, type AgentActivity, type Role } from "./model";

/** Each role has one colour: avatars, mentions and graph lines all use it. */
export const ROLE_COLOR: Record<Role, { solid: string; text: string }> = {
  coordinator: { solid: "#8b6fe0", text: "text-[#b9a7f5]" },
  worker: { solid: "#3e83d6", text: "text-[#8fbaf0]" },
  verifier: { solid: "#3a9a78", text: "text-[#86d1b4]" },
  board: { solid: "#5d6068", text: "text-fg-3" },
};

export const ACTIVITY: Record<AgentActivity, { label: string; color: string }> = {
  idle: { label: "Idle", color: "var(--color-fg-4)" },
  working: { label: "Working", color: "var(--color-st-progress)" },
  reviewing: { label: "Reviewing", color: "var(--color-st-review)" },
  waiting: { label: "Waiting", color: "var(--color-fg-3)" },
  done: { label: "Done", color: "var(--color-st-done)" },
  escalated: { label: "Escalated", color: "var(--color-st-urgent)" },
};

export function initials(name: string): string {
  const [word, num] = name.split("-");
  return num ? `${word[0]}${num}` : word.slice(0, 2);
}

export function StatusChip({ status, withLabel = true }: { status: string; withLabel?: boolean }) {
  return <TaskStatus status={status} withLabel={withLabel} />;
}

/** The agent's avatar in its role colour, ringed by what it is doing. */
export function AgentBadge({ name, size = 24, activity }: { name: string; size?: number; activity?: AgentActivity }) {
  const ring = activity && activity !== "idle" && activity !== "waiting" ? ACTIVITY[activity].color : undefined;
  return (
    <Avatar
      initials={initials(name)}
      color={ROLE_COLOR[roleOf(name)].solid}
      size={size}
      ring={ring}
      title={activity ? `${name}: ${ACTIVITY[activity].label}` : name}
    />
  );
}

export function Mention({ name }: { name: string }) {
  return <span className={`font-medium ${ROLE_COLOR[roleOf(name)].text}`}>@{name}</span>;
}

/** Text with @mentions coloured by role and `code` spans. */
export function MessageText({ text, className = "" }: { text: string; className?: string }) {
  const parts = text.split(/(@(?:Coordinator|Worker-\d+|Verifier-\d+)\b|`[^`]+`)/g);
  return (
    <p className={`whitespace-pre-wrap text-[13px] leading-[1.55] text-fg-2 [overflow-wrap:anywhere] ${className}`}>
      {parts.map((part, i) =>
        part.startsWith("@") ? (
          <span key={i} className={`font-medium ${ROLE_COLOR[roleOf(part.slice(1))].text}`}>
            {part}
          </span>
        ) : part.startsWith("`") && part.endsWith("`") && part.length > 2 ? (
          <code key={i} className="rounded bg-surface-3 px-1 py-px font-mono text-[12px] text-fg">
            {part.slice(1, -1)}
          </code>
        ) : (
          <span key={i}>{part}</span>
        )
      )}
    </p>
  );
}

export function DiffView({ diff }: { diff: string }) {
  if (!diff.trim()) return <p className="text-[12px] text-fg-3">No changes from the legacy module.</p>;
  return (
    <pre className="max-h-72 overflow-auto rounded-md border border-line bg-sidebar py-1.5 font-mono text-[11.5px] leading-[1.6]">
      {diff.split("\n").map((line, i) => {
        const style =
          line.startsWith("+++") || line.startsWith("---")
            ? "text-fg-3"
            : line.startsWith("+")
              ? "bg-[#3a9a78]/12 text-[#9fdcc3]"
              : line.startsWith("-")
                ? "bg-st-urgent/10 text-[#f2a7a7]"
                : line.startsWith("@@")
                  ? "text-fg-3"
                  : "text-fg-2";
        return (
          <div key={i} className={`px-3 ${style}`}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}

export function CritiqueView({ critique }: { critique: SwarmCritique }) {
  const rows: [string, string][] = [
    ["Function", critique.function],
    ["Legacy behaviour", critique.legacy_behavior],
    ["Observed", critique.observed_divergence],
    ["Required fix", critique.required_fix],
  ];
  return (
    <div className="rounded-md border border-line bg-surface-2">
      <div className="flex items-center gap-2 border-b border-line px-3 py-1.5 text-[11.5px] text-fg-3">
        <TaskStatus status="REVISION_REQUESTED" withLabel={false} />
        Critique · attempt {critique.attempt} · {critique.check} check
      </div>
      <dl className="grid grid-cols-[104px_minmax(0,1fr)] gap-x-3 gap-y-1.5 px-3 py-2 text-[12.5px]">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-fg-3">{label}</dt>
            <dd className={`min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere] ${label === "Function" ? "font-mono text-fg" : "text-fg-2"}`}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export function PlanView({ plan }: { plan: SwarmPlan }) {
  return (
    <div className="space-y-2">
      <p className="text-[12.5px] text-fg-3">{plan.rationale}</p>
      <div className="overflow-hidden rounded-md border border-line">
        {plan.tasks.map((t) => (
          <div key={t.id} className="flex items-center gap-3 border-b border-line px-3 py-1.5 text-[12px] last:border-0">
            <span className="w-6 font-mono text-fg-3">{t.id}</span>
            <span className="min-w-0 flex-1 truncate font-mono text-fg-2">
              {t.legacy_files.join(", ")} <span className="text-fg-4">→</span> {t.owned_files.join(", ")}
            </span>
            <span className="flex items-center gap-1">
              <AgentBadge name={t.worker} size={16} />
              <AgentBadge name={t.verifier} size={16} />
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function MessageDetails({ message }: { message: SwarmMessage }) {
  const payload = message.payload as Record<string, unknown>;
  if (message.kind === "plan" && payload.plan) return <PlanView plan={payload.plan as SwarmPlan} />;
  if (payload.critique) return <CritiqueView critique={payload.critique as SwarmCritique} />;
  if (message.kind === "submission") return <DiffView diff={String(payload.diff ?? "")} />;
  if (message.kind === "assignment") {
    const task = (payload.task ?? {}) as { owned_files?: string[]; contract?: Record<string, unknown> };
    const sources = Object.keys((payload.legacy_sources ?? {}) as Record<string, string>);
    return (
      <div className="space-y-1.5 text-[12px]">
        <div className="text-fg-3">
          Owns (own branch) <span className="font-mono text-fg-2">{(task.owned_files ?? []).join(", ")}</span>
        </div>
        <div className="text-fg-3">
          Legacy sources attached <span className="font-mono text-fg-2">{sources.join(", ") || "none"}</span>
        </div>
        {task.contract && (
          <pre className="max-h-48 overflow-auto rounded-md border border-line bg-sidebar p-2 font-mono text-[11px] text-fg-2">
            {JSON.stringify(task.contract, null, 2)}
          </pre>
        )}
      </div>
    );
  }
  return (
    <pre className="max-h-48 overflow-auto rounded-md border border-line bg-sidebar p-2 font-mono text-[11px] text-fg-2">
      {JSON.stringify(payload, null, 2)}
    </pre>
  );
}

export function detailLabel(message: SwarmMessage): string {
  if (message.kind === "plan") return "Plan";
  if (message.payload?.critique) return "Critique";
  if (message.kind === "submission") return "Diff";
  if (message.kind === "assignment") return "Task payload";
  return "Details";
}

export function hasDetails(message: SwarmMessage): boolean {
  return Object.keys(message.payload ?? {}).length > 0;
}

/** "Author → @A @B" header line. */
export function Routing({ message }: { message: SwarmMessage }) {
  return (
    <span className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 text-[13px]">
      <span className="font-medium text-fg">{message.author}</span>
      {message.mentions.length > 0 ? (
        <>
          <span className="text-fg-4">→</span>
          {message.mentions.map((m) => (
            <Mention key={m} name={m} />
          ))}
        </>
      ) : (
        <span className="text-[12px] text-fg-3">posted to the board</span>
      )}
    </span>
  );
}
