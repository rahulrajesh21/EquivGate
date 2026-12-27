"use client";

import Link from "next/link";
import type { DemoTokensResponse, ProjectInfo, RoleKey, RunSummary, RuntimeMode } from "@/lib/types";
import { Avatar, Button, Segmented, StatusIcon, cx, type StatusKind } from "./ui";

/** Run states of the server's state machine, as status icons. */
export const RUN_STATE: Record<string, { kind: StatusKind; label: string }> = {
  CREATED: { kind: "progress", label: "Queued" },
  GENERATING: { kind: "progress", label: "Waiting for code" },
  AWAITING_APPROVAL: { kind: "review", label: "Awaiting approval" },
  APPROVED: { kind: "progress", label: "Approved" },
  VERIFYING: { kind: "progress", label: "Verifying" },
  CERTIFIED: { kind: "done", label: "Certified" },
  SHADOW_RELEASED: { kind: "done", label: "Shadow released" },
  RELEASED: { kind: "done", label: "Released" },
  FAILED: { kind: "urgent", label: "Failed" },
  CANCELLED: { kind: "canceled", label: "Cancelled" },
};

export function runStateOf(state: string | undefined): { kind: StatusKind; label: string } {
  return (state && RUN_STATE[state]) || { kind: "backlog", label: "No run" };
}

const PERSONAS: { role: RoleKey; label: string; initials: string; color: string }[] = [
  { role: "engineer", label: "Engineer", initials: "EN", color: "#4f6bd8" },
  { role: "compliance_officer", label: "Compliance officer", initials: "CO", color: "#c2873a" },
];

interface SidebarProps {
  tokens: DemoTokensResponse | null;
  activeRole: RoleKey;
  onRoleChange: (role: RoleKey) => void;
  project: ProjectInfo | null;
  approvedRules: string[];
  runs: RunSummary[] | null;
  runsError: string | null;
  currentRunId: string | null;
  onResetDemo: () => void;
}

/** "3m ago", "5h ago", "2d ago", or the date for older runs. */
export function ago(iso: string): string {
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (!Number.isFinite(seconds)) return "";
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  if (seconds < 7 * 86400) return `${Math.floor(seconds / 86400)}d ago`;
  return new Date(iso).toLocaleDateString();
}

function PastRuns({ runs, error, currentRunId }: {
  runs: RunSummary[] | null;
  error: string | null;
  currentRunId: string | null;
}) {
  return (
    <div className="mt-2 space-y-0.5">
      <div className="px-2 pt-1 text-[11px] text-fg-4">Runs</div>
      {error && runs === null ? (
        <p className="px-2 py-1 text-[11.5px] text-fg-3">{error}</p>
      ) : runs === null ? (
        <p className="px-2 py-1 text-[11.5px] text-fg-4">Loading…</p>
      ) : runs.length === 0 ? (
        <p className="px-2 py-1 text-[11.5px] text-fg-4">No runs yet. Start one with New proof run.</p>
      ) : (
        runs.map((run) => {
          const state = runStateOf(run.state);
          const current = run.run_id === currentRunId;
          return (
            // A full page load: the console opens ?run=<id> on load, with that run's status.
            <a
              key={run.run_id}
              href={`/?run=${encodeURIComponent(run.run_id)}`}
              aria-current={current ? "page" : undefined}
              title={`${run.run_id} · ${state.label}${run.error ? ` · ${run.error}` : ""}\nStarted ${new Date(run.created_at).toLocaleString()}`}
              className={cx(
                "flex items-start gap-2 rounded-md px-2 py-1 transition-colors",
                current ? "bg-surface-3" : "hover:bg-hover"
              )}
            >
              <span className="pt-0.5">
                <StatusIcon kind={state.kind} size={12} />
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline justify-between gap-2">
                  <span className={cx("truncate font-mono text-[11.5px]", current ? "text-fg" : "text-fg-2")}>
                    {run.run_id}
                  </span>
                  <span className="shrink-0 text-[10.5px] text-fg-4">{ago(run.created_at)}</span>
                </span>
                <span className="block truncate text-[11.5px] text-fg-3">
                  {state.label}
                </span>
              </span>
            </a>
          );
        })
      )}
    </div>
  );
}

export function Sidebar({
  tokens,
  activeRole,
  onRoleChange,
  project,
  approvedRules,
  runs,
  runsError,
  currentRunId,
  onResetDemo,
}: SidebarProps) {
  const scopes = tokens ? tokens[activeRole].scopes : [];
  const nav = [
    { href: "#diffs", label: "Diffs", icon: <IconDiff /> },
    { href: "#approvals", label: "Approvals", icon: <IconCheck /> },
    { href: "#ledger", label: "Ledger", icon: <IconLedger /> },
  ];
  return (
    <aside className="flex w-full shrink-0 flex-col border-b border-line bg-sidebar lg:sticky lg:top-0 lg:h-screen lg:w-[236px] lg:border-b-0 lg:border-r">
      {/* Workspace */}
      <div className="flex h-11 items-center gap-2 px-3">
        <span className="flex h-5 w-5 items-center justify-center rounded-[5px] bg-accent text-[11px] font-bold text-white">E</span>
        <span className="text-[13px] font-semibold text-fg">EquivGate</span>
      </div>

      {/* Persona */}
      <div className="px-2 pb-2">
        <div className="px-2 pb-1 text-[11.5px] font-medium text-fg-3">Acting as</div>
        {PERSONAS.map((p) => (
          <button
            key={p.role}
            type="button"
            onClick={() => onRoleChange(p.role)}
            aria-pressed={activeRole === p.role}
            className={cx(
              "flex h-7 w-full items-center gap-2 rounded-md px-2 text-[13px] transition-colors",
              activeRole === p.role ? "bg-surface-3 text-fg" : "text-fg-2 hover:bg-hover"
            )}
          >
            <Avatar initials={p.initials} color={p.color} size={18} />
            {p.label}
            {activeRole === p.role && <span className="ml-auto h-1.5 w-1.5 rounded-full bg-accent" />}
          </button>
        ))}
        <p className="mt-1 px-2 text-[11px] leading-snug text-fg-4" title={scopes.join(", ")}>
          {scopes.length ? `${scopes.length} scopes · ${scopes.slice(0, 3).join(", ")}${scopes.length > 3 ? "…" : ""}` : "loading scopes…"}
        </p>
      </div>

      {/* Navigation */}
      <nav className="border-t border-line px-2 py-2">
        <div className="px-2 pb-1 text-[11.5px] font-medium text-fg-3">Run</div>
        {nav.map((n) => (
          <a
            key={n.href}
            href={n.href}
            className="flex h-7 items-center gap-2 rounded-md px-2 text-[13px] text-fg-2 transition-colors hover:bg-hover hover:text-fg"
          >
            <span className="text-fg-3">{n.icon}</span>
            {n.label}
          </a>
        ))}
        <Link
          href="/checks"
          title="Check a finished folder of new code against the legacy code, whoever wrote it"
          className="flex h-7 items-center gap-2 rounded-md px-2 text-[13px] text-fg-2 transition-colors hover:bg-hover hover:text-fg"
        >
          <span className="text-fg-3">
            <IconCheck />
          </span>
          Folder checks
        </Link>
      </nav>

      {/* Project */}
      <div className="min-h-0 flex-1 overflow-y-auto border-t border-line px-2 py-2">
        <div className="px-2 pb-1 text-[11.5px] font-medium text-fg-3">Project</div>
        <div className="flex items-center gap-2 px-2 py-1">
          <span className="flex h-4 w-4 items-center justify-center rounded bg-surface-3 text-[9px] text-fg-2">◆</span>
          <span className="truncate text-[13px] text-fg" title={project?.title}>
            {project?.title ?? "Loading…"}
          </span>
        </div>
        {project && (
          <div className="mt-1 space-y-0.5">
            <div className="px-2 pt-1 text-[11px] text-fg-4">Rules</div>
            {project.rules.map((r) => {
              const approved = approvedRules.includes(r.id);
              return (
                <div key={r.id} className="flex items-start gap-2 rounded-md px-2 py-1 hover:bg-hover" title={r.title}>
                  <span className="pt-0.5">
                    <StatusIcon kind={approved ? "done" : "todo"} size={12} />
                  </span>
                  <span className="min-w-0">
                    <span className="block truncate font-mono text-[11.5px] text-fg-2">{r.id}</span>
                    <span className="block truncate text-[11.5px] text-fg-3">{r.title}</span>
                  </span>
                </div>
              );
            })}
          </div>
        )}
        {tokens && <PastRuns runs={runs} error={runsError} currentRunId={currentRunId} />}
      </div>

      {/* Footer */}
      <div className="flex items-center gap-1 border-t border-line px-2 py-2">
        <Button variant="ghost" size="xs" onClick={onResetDemo} disabled={!tokens}>
          Reset demo
        </Button>
      </div>
    </aside>
  );
}

interface TopBarProps {
  project: ProjectInfo | null;
  runId: string | null;
  runState: string | undefined;
  mode: RuntimeMode;
  onModeChange: (mode: RuntimeMode) => void;
  isRunning: boolean;
  canStart: boolean;
  onStartRun: () => void;
}

export function TopBar({
  project,
  runId,
  runState,
  mode,
  onModeChange,
  isRunning,
  canStart,
  onStartRun,
}: TopBarProps) {
  const state = runStateOf(runState);
  return (
    <header className="sticky top-0 z-20 flex min-h-11 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line bg-app/90 px-4 py-1.5 backdrop-blur">
      <div className="flex min-w-0 items-center gap-1.5 text-[13px]">
        <span className="truncate text-fg-3">{project?.title ?? "Project"}</span>
        <span className="text-fg-4">›</span>
        {runId ? (
          <>
            <span className="font-mono text-[12.5px] text-fg">{runId}</span>
            <span className="ml-1.5 inline-flex items-center gap-1.5 rounded-full border border-line-strong px-2 py-0.5 text-[11.5px] text-fg-2">
              <StatusIcon kind={state.kind} size={12} />
              {state.label}
            </span>
          </>
        ) : (
          <span className="text-fg">New run</span>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Segmented
          label="Runtime mode"
          value={mode}
          onChange={onModeChange}
          options={[
            { value: "SHADOW", label: "Shadow" },
            { value: "PRODUCTION", label: "Production", tone: "danger" },
          ]}
        />
        <Button variant="primary" onClick={onStartRun} disabled={isRunning || !canStart}>
          {isRunning ? (
            <>
              <span className="soft-pulse h-1.5 w-1.5 rounded-full bg-white" /> Running…
            </>
          ) : (
            <>
              <span className="text-[14px] leading-none">+</span> New proof run
            </>
          )}
        </Button>
      </div>
    </header>
  );
}

function IconDiff() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.3" aria-hidden>
      <rect x="2" y="1.5" width="10" height="11" rx="2" />
      <path d="M5 5h4M7 3v4M5 10h4" />
    </svg>
  );
}
function IconCheck() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.3" aria-hidden>
      <path d="M7 1.5 12 3.5v3.3c0 3-2.2 5-5 5.7-2.8-.7-5-2.7-5-5.7V3.5z" />
      <path d="m4.8 7 1.6 1.6L9.4 5.6" />
    </svg>
  );
}
function IconLedger() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.3" aria-hidden>
      <path d="M2.5 3h9M2.5 7h9M2.5 11h6" />
    </svg>
  );
}
