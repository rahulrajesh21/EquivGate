"use client";

import { useEffect } from "react";
import { API_BASE, fetchRunStatus } from "@/lib/api";
import type { ProjectInfo, ReplayReport, ReplayRunRecord, RunStatusResponse } from "@/lib/types";
import { runStateOf } from "./Shell";
import { Label, Meter, Notice, Panel, PropertyRow, SectionLabel, StatusIcon } from "./ui";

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

  const state = runStateOf(runState);
  const allMatched = matched === total && total > 0;
  const reportStatus = latestReport?.status;
  const holdoutClean = holdoutRun ? holdoutRun.migration_bug_count + holdoutRun.db_row_mismatch_count === 0 : false;

  return (
    <Panel
      title="Run"
      actions={
        reportStatus ? (
          <Label color={reportStatus === "EQUIVALENT" ? "var(--color-st-done)" : reportStatus === "SANDBOX_ERROR" ? "var(--color-st-urgent)" : "var(--color-st-progress)"}>
            {reportStatus === "EQUIVALENT" ? "Equivalent" : reportStatus === "SANDBOX_ERROR" ? "Sandbox error" : "Divergent"}
          </Label>
        ) : undefined
      }
      bodyClassName="px-4 pb-3"
    >
      {/* Properties */}
      <div className="pt-2">
        <PropertyRow label="Status">
          <span className="inline-flex items-center gap-1.5">
            <StatusIcon kind={state.kind} />
            {state.label}
          </span>
        </PropertyRow>
        <PropertyRow label="Active agent">
          <span className="inline-flex items-center gap-1.5">
            {isRunning && <span className="soft-pulse h-1.5 w-1.5 rounded-full bg-st-progress" />}
            {currentAgent}
          </span>
        </PropertyRow>
        <PropertyRow label="Stage">
          <span className="text-fg-2">{currentStage}</span>
        </PropertyRow>
      </div>

      {runError && (
        <div className="mt-2">
          <Notice tone="danger" title={`Run ${runState?.toLowerCase()}`}>
            {runError}
          </Notice>
        </div>
      )}

      {/* Parity */}
      <SectionLabel>Training parity</SectionLabel>
      <div className="rounded-md border border-line bg-surface-2 p-3">
        <div className="flex items-baseline justify-between">
          <span className="text-[22px] font-semibold tracking-tight text-fg tabular-nums">
            {matched}
            <span className="text-[13px] font-normal text-fg-3"> / {latestReport ? total : "–"} {project?.case.noun_plural ?? "cases"}</span>
          </span>
          <span className="text-[12px] text-fg-3 tabular-nums">{pct}%</span>
        </div>
        <div className="mt-2">
          <Meter value={pct} color={allMatched ? "var(--color-st-done)" : "var(--color-accent)"} />
        </div>
        <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2">
          <Metric label="Migration bugs" value={bugs} bad={bugs > 0} />
          <Metric label="Rule conflicts" value={conflicts} warn={conflicts > 0} />
          <Metric
            label={`Drift${project?.comparison.drift_field ? ` (${project.comparison.drift_field})` : ""}`}
            value={drift}
            warn={drift !== "0.00"}
          />
          <Metric label="State row diffs" value={dbDiffs} warn={dbDiffs > 0} />
        </div>
      </div>

      {/* Holdout */}
      <SectionLabel
        actions={holdoutReport?.details_hidden ? <span className="text-[11px] text-fg-4">details: approvers only</span> : undefined}
      >
        Hidden holdout
      </SectionLabel>
      {holdoutRun ? (
        <div className="space-y-0.5">
          <PropertyRow label="Matched">
            <span className="inline-flex items-center gap-1.5 tabular-nums">
              <StatusIcon kind={holdoutClean ? "done" : "urgent"} size={12} />
              {holdoutRun.matched}/{holdoutRun.total}
            </span>
          </PropertyRow>
          <PropertyRow label="Bugs · rows">
            <span className="tabular-nums text-fg-2">
              {holdoutRun.migration_bug_count} · {holdoutRun.db_row_mismatch_count}
            </span>
          </PropertyRow>
          <PropertyRow label="Boundaries">
            <span className={holdoutBoundaryComplete ? "text-fg-2" : "text-st-progress"}>
              {holdoutBoundaryComplete ? "All covered" : "Some missing"}
            </span>
          </PropertyRow>
          {holdoutLinePct !== undefined && (
            <PropertyRow label="Legacy lines">
              <span className="tabular-nums text-fg-2">{holdoutLinePct}%</span>
            </PropertyRow>
          )}
        </div>
      ) : (
        <p className="text-[12px] text-fg-3">
          {runError ? "Not run: the run stopped before the holdout replay." : "Runs after the generator finishes; never shown to it."}
        </p>
      )}

      {/* Activity */}
      <SectionLabel>Activity</SectionLabel>
      {replayRuns.length === 0 && stageHistory.length === 0 ? (
        <p className="text-[12px] text-fg-3">No activity yet.</p>
      ) : (
        <ol className="relative space-y-2 border-l border-line pl-3.5">
          {replayRuns.map((r) => (
            <li key={`r-${r.id}`} className="relative text-[12px]">
              <span className="absolute -left-[18.5px] top-[3px] rounded-full bg-surface">
                <StatusIcon kind={r.status === "EQUIVALENT" ? "done" : r.status === "SANDBOX_ERROR" ? "urgent" : "progress"} size={10} />
              </span>
              <span className="text-fg">
                Replay {r.iteration} · {r.split === "holdout" ? "holdout" : "training"}
              </span>
              <span className="text-fg-3 tabular-nums">
                {" "}
                — {r.matched}/{r.total}, {r.migration_bug_count} bugs, {r.regulatory_conflict_count} waiting on rules
              </span>
            </li>
          ))}
          {stageHistory.slice(-4).map((ev, idx) => (
            <li key={`e-${idx}`} className="relative truncate text-[12px] text-fg-3" title={ev}>
              <span className="absolute -left-[16.5px] top-[6px] h-1.5 w-1.5 rounded-full bg-fg-4" />
              {ev}
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}

function Metric({ label, value, bad, warn }: { label: string; value: number | string; bad?: boolean; warn?: boolean }) {
  return (
    <div className="min-w-0">
      <div className="truncate text-[11.5px] text-fg-3" title={label}>
        {label}
      </div>
      <div
        className={`text-[14px] font-medium tabular-nums ${bad ? "text-st-urgent" : warn ? "text-st-progress" : "text-fg"}`}
      >
        {value}
      </div>
    </div>
  );
}
