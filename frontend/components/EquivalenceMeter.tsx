"use client";

import { useEffect } from "react";
import { API_BASE, fetchRunStatus } from "@/lib/api";
import type { ProjectInfo, ReplayReport, ReplayRunRecord, RunStatusResponse } from "@/lib/types";

interface EquivalenceMeterProps {
  runId: string | null;
  token: string | null;
  runStatus: RunStatusResponse | null;
  latestReport: ReplayReport | null;
  onStatusUpdate: (status: RunStatusResponse) => void;
  project: ProjectInfo | null;
}

export function EquivalenceMeter({
  runId,
  token,
  runStatus,
  latestReport,
  onStatusUpdate,
  project,
}: EquivalenceMeterProps) {
  const isRunning = runStatus?.meta?.status === "RUNNING";

  // Connect to /api/runs/{run_id}/stream (SSE via fetch) with polling fallback
  useEffect(() => {
    if (!runId || !token) return;
    let cancelled = false;
    const controller = new AbortController();

    async function connectStream() {
      try {
        const res = await fetch(`${API_BASE}/api/runs/${encodeURIComponent(runId!)}/stream`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: controller.signal,
        });
        if (!res.ok || !res.body) {
          throw new Error("SSE stream unavailable");
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (!cancelled) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split("\n\n");
          buffer = frames.pop() || "";
          for (const frame of frames) {
            const line = frame.split("\n").find((l) => l.startsWith("data: "));
            if (line) {
              const payload = JSON.parse(line.slice(6)) as RunStatusResponse;
              if (!cancelled) onStatusUpdate(payload);
            }
          }
        }
      } catch {
        // Fallback polling
        if (!cancelled) {
          try {
            const polled = await fetchRunStatus(runId!, token!);
            if (!cancelled) onStatusUpdate(polled);
          } catch {
            // ignore transient errors
          }
        }
      }
    }

    connectStream();
    const interval = setInterval(async () => {
      if (cancelled || !runId || !token) return;
      try {
        const polled = await fetchRunStatus(runId, token);
        if (!cancelled) onStatusUpdate(polled);
        if (
          polled.meta?.status === "COMPLETED" ||
          polled.meta?.status === "FAILED" ||
          polled.meta?.status === "AWAITING_COMPLIANCE_APPROVAL"
        ) {
          clearInterval(interval);
        }
      } catch {
        // ignore transient polling errors
      }
    }, 2500);

    return () => {
      cancelled = true;
      controller.abort();
      clearInterval(interval);
    };
  }, [runId, token, isRunning, onStatusUpdate]);

  const matched = latestReport?.matched ?? 0;
  // No run yet: no denominator to show (the project's case count is only known per run).
  const total = latestReport?.total ?? 0;
  const pct = total > 0 ? Math.round((matched / total) * 100) : 0;
  const bugs = latestReport?.migration_bug_count ?? 0;
  const conflicts = latestReport?.regulatory_conflict_count ?? 0;
  const drift = latestReport?.total_dollar_drift ?? "0.00";
  const dbDiffs = latestReport?.db_row_mismatch_count ?? 0;
  const replayRuns: ReplayRunRecord[] = runStatus?.replay_runs ?? [];
  const holdoutRun = [...replayRuns].reverse().find((r) => r.split === "holdout");
  const holdoutReport: ReplayReport | null = (() => {
    if (!holdoutRun) return null;
    try {
      return JSON.parse(holdoutRun.report_json) as ReplayReport;
    } catch {
      return null;
    }
  })();
  const holdoutCoverage = holdoutReport?.coverage ?? null;
  const holdoutBoundaryComplete = holdoutCoverage?.boundary_cases_complete ?? false;
  const holdoutLinePct =
    holdoutCoverage && "legacy_lines" in holdoutCoverage
      ? holdoutCoverage.legacy_lines.percent
      : (holdoutCoverage as { legacy_lines_percent?: number } | null)?.legacy_lines_percent;
  const currentStage = runStatus?.meta?.current_stage ?? "Idle";
  const currentAgent = runStatus?.meta?.current_agent ?? "None";
  const stageHistory = runStatus?.meta?.stage_history ?? [];
  const runState = runStatus?.meta?.state;
  const runError = runState === "FAILED" || runState === "CANCELLED" ? runStatus?.meta?.error : undefined;

  return (
    <section className="flex flex-col gap-4 rounded-lg border border-[#1e2638] bg-[#0b0e14] p-4">
      <div className="flex items-center justify-between">
        <h2 className="font-mono text-xs font-semibold tracking-wider text-slate-300 uppercase">
          Equivalence Meter
        </h2>
        <span
          className={`rounded px-2 py-0.5 font-mono text-[11px] ${
            latestReport?.status === "EQUIVALENT"
              ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
              : latestReport?.status === "SANDBOX_ERROR"
                ? "bg-rose-500/20 text-rose-300 border border-rose-500/40"
                : latestReport?.status === "DIVERGENT"
                  ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                  : "bg-slate-800 text-slate-400"
          }`}
        >
          {latestReport?.status ?? runStatus?.meta?.status ?? "IDLE"}
        </span>
      </div>

      {/* Live Stage & Active Agent */}
      <div className="rounded-md border border-[#1e2638] bg-[#050608] p-3">
        <div className="flex items-center justify-between">
          <span className="font-mono text-[10px] uppercase text-slate-500">Active Agent</span>
          <span className="flex items-center gap-1.5 font-mono text-[10px] text-slate-400">
            <span
              className={`h-2 w-2 rounded-full ${
                isRunning ? "animate-pulse bg-sky-400" : "bg-slate-600"
              }`}
            />
            {isRunning ? "EXECUTING" : runStatus?.meta?.status ?? "IDLE"}
          </span>
        </div>
        <div className="mt-1 font-mono text-xs font-semibold text-sky-300">{currentAgent}</div>
        <div className="mt-0.5 font-mono text-[11px] text-slate-300">{currentStage}</div>
        {runError && (
          <div className="mt-2 rounded border border-rose-500/40 bg-rose-950/40 p-2 font-mono text-[11px] text-rose-200">
            <span className="font-semibold uppercase">Run {runState?.toLowerCase()}:</span> {runError}
          </div>
        )}
        {stageHistory.length > 0 && (
          <div className="mt-2 border-t border-[#1e2638] pt-2">
            <div className="font-mono text-[10px] uppercase text-slate-500">Recent Events</div>
            <ul className="mt-1 space-y-0.5 font-mono text-[10px] text-slate-400">
              {stageHistory.slice(-4).map((ev, idx) => (
                <li key={`${ev}-${idx}`} className="truncate">
                  {ev}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {/* Progress Bar */}
      <div className="rounded-md border border-[#1e2638] bg-[#050608] p-3">
        <div className="flex items-baseline justify-between">
          <span className="font-mono text-2xl font-bold text-white">
            {matched} <span className="text-sm font-normal text-slate-500">/ {latestReport ? total : "–"}</span>
          </span>
          <span className="font-mono text-xs text-slate-400">{pct}% parity</span>
        </div>
        <div className="mt-2.5 h-2 w-full overflow-hidden rounded-full bg-[#1e2638]">
          <div
            className={`h-full transition-all duration-500 ${
              matched === total && total > 0 ? "bg-emerald-400" : "bg-sky-400"
            }`}
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>

      {/* Metric Cards */}
      <div className="grid grid-cols-2 gap-2.5">
        <div className="rounded-md border border-[#1e2638] bg-[#050608] p-3">
          <div className="font-mono text-[10px] uppercase text-slate-500">Migration Bugs</div>
          <div className={`mt-1 font-mono text-lg font-semibold ${bugs > 0 ? "text-rose-400" : "text-emerald-400"}`}>
            {bugs}
          </div>
        </div>
        <div className="rounded-md border border-[#1e2638] bg-[#050608] p-3">
          <div className="font-mono text-[10px] uppercase text-slate-500">Reg Conflicts</div>
          <div className={`mt-1 font-mono text-lg font-semibold ${conflicts > 0 ? "text-rose-400" : "text-emerald-400"}`}>
            {conflicts}
          </div>
        </div>
        <div className="rounded-md border border-[#1e2638] bg-[#050608] p-3">
          <div className="font-mono text-[10px] uppercase text-slate-500">
            Drift{project?.comparison.drift_field ? ` (${project.comparison.drift_field})` : ""}
          </div>
          <div className={`mt-1 font-mono text-lg font-semibold ${drift !== "0.00" ? "text-amber-300" : "text-emerald-400"}`}>
            {drift}
          </div>
        </div>
        <div className="rounded-md border border-[#1e2638] bg-[#050608] p-3">
          <div className="font-mono text-[10px] uppercase text-slate-500">DB Row Diffs</div>
          <div className={`mt-1 font-mono text-lg font-semibold ${dbDiffs > 0 ? "text-amber-300" : "text-emerald-400"}`}>
            {dbDiffs}
          </div>
        </div>
      </div>

      {/* Hidden holdout: decides certification; the generator never sees it */}
      <div className="rounded-md border border-[#1e2638] bg-[#050608] p-3 font-mono text-xs">
        <div className="mb-1 flex items-center justify-between text-[11px] uppercase text-slate-400">
          <span>Holdout (hidden from generator)</span>
          {holdoutReport?.details_hidden ? <span className="text-slate-500">details: approvers only</span> : null}
        </div>
        {holdoutRun ? (
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-slate-300">
            <span
              className={
                holdoutRun.migration_bug_count + holdoutRun.db_row_mismatch_count === 0
                  ? "text-emerald-300"
                  : "text-rose-300"
              }
            >
              {holdoutRun.matched}/{holdoutRun.total} matched
            </span>
            <span>bugs={holdoutRun.migration_bug_count}</span>
            <span>db_diffs={holdoutRun.db_row_mismatch_count}</span>
            <span>conf={holdoutRun.regulatory_conflict_count}</span>
            <span className={holdoutBoundaryComplete ? "text-emerald-300" : "text-amber-300"}>
              boundary cases {holdoutBoundaryComplete ? "covered" : "missing"}
            </span>
            {holdoutLinePct !== undefined ? <span>legacy lines {holdoutLinePct}%</span> : null}
          </div>
        ) : (
          <p className="text-slate-500">
            {runError ? "Not run: the run stopped before the holdout replay." : "Runs after the generator finishes."}
          </p>
        )}
      </div>

      {/* Iteration Timeline */}
      <div className="rounded-md border border-[#1e2638] bg-[#050608] p-3">
        <div className="mb-2 font-mono text-[11px] uppercase text-slate-400">
          Iteration Timeline
        </div>
        {replayRuns.length === 0 ? (
          <p className="font-mono text-xs text-slate-500">No replay iterations recorded yet.</p>
        ) : (
          <div className="flex flex-col gap-2">
            {replayRuns.map((r) => (
              <div
                key={r.id}
                className="flex items-center justify-between rounded border border-[#1e2638] bg-[#0b0e14] px-2.5 py-1.5 font-mono text-xs"
              >
                <span className="text-slate-300">
                  Iter {r.iteration} · {r.split === "holdout" ? "holdout" : "train"}
                  {r.status === "EQUIVALENT" ? " (Post-Approval)" : ""}
                </span>
                <span className="text-slate-400">
                  {r.matched}/{r.total} | bugs={r.migration_bug_count} | conf={r.regulatory_conflict_count}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
