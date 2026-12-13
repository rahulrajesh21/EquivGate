"use client";

import type { SwarmCritique, SwarmMessage, SwarmPlan, SwarmReviewNote } from "@/lib/types";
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

export function CritiqueView({ critique, heading }: { critique: SwarmCritique; heading?: string }) {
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
        {heading ?? `Critique · attempt ${critique.attempt}`} · {critique.check === "review" ? "reviewer call, confirmed in the sandbox" : `${critique.check} check`}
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

const REVIEW_OUTCOME: Record<string, { label: string; color: string }> = {
  diverges: { label: "Differs", color: "var(--color-st-urgent)" },
  equal: { label: "Same result", color: "var(--color-st-review)" },
  concern: { label: "Concern only", color: "var(--color-fg-3)" },
  inconclusive: { label: "Not compared", color: "var(--color-st-warn)" },
  not_callable: { label: "Not callable", color: "var(--color-st-warn)" },
  reviewer_error: { label: "Reviewer failed", color: "var(--color-st-warn)" },
};

export function reviewOutcome(outcome: string | undefined) {
  return REVIEW_OUTCOME[outcome ?? ""] ?? REVIEW_OUTCOME.concern;
}

/** A reviewer's proposal and what each call returned on the legacy and the ported function. */
export function ReviewNoteView({ note }: { note: SwarmReviewNote }) {
  const outcome = reviewOutcome(note.outcome);
  return (
    <div className="rounded-md border border-line bg-surface-2">
      <div className="flex items-center gap-2 border-b border-line px-3 py-1.5 text-[11.5px] text-fg-3">
        <span className="h-2 w-2 rounded-full" style={{ background: outcome.color }} />
        <span className="text-fg-2">{outcome.label}</span>· attempt {note.attempt} ·{" "}
        {note.mode === "probe" ? "a confirmed difference is a critique" : "advisory only"}
      </div>
      <div className="space-y-2 px-3 py-2 text-[12.5px]">
        {note.function && <div className="font-mono text-fg">{note.function}</div>}
        {note.concern && <p className="text-fg-2 [overflow-wrap:anywhere]">{note.concern}</p>}
        {(note.calls ?? []).map((call, i) => (
          <div key={i} className="rounded border border-line bg-sidebar px-2.5 py-1.5 font-mono text-[11.5px]">
            <div className="text-fg [overflow-wrap:anywhere]">{call.call}</div>
            {call.error ? (
              <div className="text-st-warn [overflow-wrap:anywhere]">{call.error}</div>
            ) : (
              <dl className="mt-1 grid grid-cols-[52px_minmax(0,1fr)] gap-x-2 text-fg-2">
                <dt className="text-fg-3">legacy</dt>
                <dd className="[overflow-wrap:anywhere]">{call.legacy}</dd>
                <dt className="text-fg-3">port</dt>
                <dd className={`[overflow-wrap:anywhere] ${call.same === false ? "text-[#f2a7a7]" : ""}`}>{call.modern}</dd>
              </dl>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

interface RuleBrief {
  id: string;
  title: string;
  hint?: string;
  params?: Record<string, unknown>;
}

function RulesView({ rules }: { rules: RuleBrief[] }) {
  return (
    <div className="overflow-hidden rounded-md border border-line">
      {rules.map((r) => (
        <div key={r.id} className="space-y-0.5 border-b border-line px-3 py-2 text-[12.5px] last:border-0">
          <div>
            <span className="font-mono text-fg">{r.id}</span> <span className="text-fg-2">{r.title}</span>
          </div>
          {r.hint && <p className="text-fg-3">{r.hint}</p>}
          {r.params && (
            <div className="font-mono text-[11.5px] text-fg-3">
              reference: the legacy system run with {JSON.stringify(r.params)}
            </div>
          )}
        </div>
      ))}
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
  if (message.kind === "triage" && payload.critique)
    return <CritiqueView critique={payload.critique as SwarmCritique} heading="Changed by the approved rule" />;
  if (message.kind === "rule_round") return <RulesView rules={(payload.rules ?? []) as RuleBrief[]} />;
  if (payload.critique) return <CritiqueView critique={payload.critique as SwarmCritique} />;
  if (message.kind === "review_note") return <ReviewNoteView note={payload as unknown as SwarmReviewNote} />;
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
  if (message.kind === "rule_round") return "Approved rules";
  if (message.kind === "triage") return message.payload?.affected ? "Why it is reopened" : "Evidence";
  if (message.payload?.critique) return "Critique";
  if (message.kind === "submission") return "Diff";
  if (message.kind === "assignment") return "Task payload";
  if (message.kind === "review_note") return `Review · ${reviewOutcome(String(message.payload?.outcome)).label}`;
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
        <span className="text-[12px] text-fg-3">
          {message.kind === "review_note" ? "reviewer note, for humans" : "posted to the board"}
        </span>
      )}
    </span>
  );
}
