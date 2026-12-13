"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { CertificateModal } from "@/components/CertificateModal";
import { ComplianceGateCard } from "@/components/ComplianceGateCard";
import { DiffInspector } from "@/components/DiffInspector";
import { EquivalenceMeter } from "@/components/EquivalenceMeter";
import { Sidebar, TopBar } from "@/components/Shell";
import { Notice } from "@/components/ui";
import { SwarmPanel } from "@/components/swarm/SwarmPanel";
import { VirtualLedgerPanel } from "@/components/VirtualLedgerPanel";
import {
  ApiError,
  commitCutover,
  fetchCertificate,
  fetchDemoTokens,
  fetchModernCode,
  fetchRunStatus,
  fetchRuns,
  resetDemo,
  startRun,
  submitRuleApproval,
  fetchProject,
  fetchSwarmBoard,
} from "@/lib/api";
import type {
  CutoverCertificateResponse,
  DemoTokensResponse,
  ModernCodeResponse,
  ProjectInfo,
  ReplayReport,
  RoleKey,
  RunGenerator,
  RunStatusResponse,
  RunSummary,
  RuntimeMode,
} from "@/lib/types";

export default function HomePage() {
  const [tokens, setTokens] = useState<DemoTokensResponse | null>(null);
  const [activeRole, setActiveRole] = useState<RoleKey>("engineer");
  const [mode, setMode] = useState<RuntimeMode>("SHADOW");
  const [generator, setGenerator] = useState<RunGenerator>("agent");
  const [maxWorkers, setMaxWorkers] = useState(4);
  const [runGenerator, setRunGenerator] = useState<RunGenerator | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [runStatus, setRunStatus] = useState<RunStatusResponse | null>(null);
  const [modernFiles, setModernFiles] = useState<ModernCodeResponse | null>(null);
  const [isStarting, setIsStarting] = useState(false);
  const [isApproving, setIsApproving] = useState(false);
  const [rbacError, setRbacError] = useState<string | null>(null);
  const [commitFeedback, setCommitFeedback] = useState<string | null>(null);
  const [certificate, setCertificate] = useState<CutoverCertificateResponse | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [project, setProject] = useState<ProjectInfo | null>(null);
  const [pastRuns, setPastRuns] = useState<RunSummary[] | null>(null);
  const [pastRunsError, setPastRunsError] = useState<string | null>(null);

  const activeToken = tokens ? tokens[activeRole].token : null;

  useEffect(() => {
    if (!activeToken) return;
    fetchProject(activeToken)
      .then(setProject)
      .catch(() => setProject(null));
  }, [activeToken]);

  useEffect(() => {
    fetchDemoTokens()
      .then((data) => {
        setTokens(data);
        setBackendError(null);
      })
      .catch((err) => {
        setBackendError(
          `Backend unreachable at http://localhost:7777 (${err instanceof Error ? err.message : String(err)})`
        );
      });
  }, []);

  // Open a run from the address bar (?run=<id>), so a swarm board can be shared, reopened and replayed.
  useEffect(() => {
    if (!activeToken || runId) return;
    const linked = new URLSearchParams(window.location.search).get("run");
    if (!linked) return;
    Promise.all([fetchRunStatus(linked, activeToken), fetchSwarmBoard(linked, activeToken, 0)])
      .then(([status, board]) => {
        setRunId(linked);
        setRunStatus(status);
        setRunGenerator(board.messages.length > 0 ? "swarm" : "agent");
      })
      .catch((err) => setBackendError(`Could not open run ${linked}: ${err instanceof Error ? err.message : String(err)}`));
  }, [activeToken, runId]);

  const latestReport: ReplayReport | null = useMemo(() => {
    // The diff inspector shows training results; holdout results appear as counts in the meter.
    const runs = (runStatus?.replay_runs ?? []).filter((r) => r.split !== "holdout");
    if (runs.length === 0) return null;
    try {
      return JSON.parse(runs[runs.length - 1].report_json) as ReplayReport;
    } catch {
      return null;
    }
  }, [runStatus]);

  const handleStatusUpdate = useCallback(
    (status: RunStatusResponse) => {
      setRunStatus(status);
      if (activeToken && status.run_id) {
        fetchModernCode(activeToken, status.run_id)
          .then((res) => setModernFiles(res))
          .catch(() => {});
      }
    },
    [activeToken]
  );

  async function handleStartRun() {
    if (!activeToken) return;
    setIsStarting(true);
    setRbacError(null);
    setCommitFeedback(null);
    setBackendError(null);
    try {
      const res = await startRun(activeToken, mode, { generator, maxWorkers });
      setRunId(res.run_id);
      setRunGenerator(res.generator ?? generator);
      window.history.replaceState(null, "", `?run=${encodeURIComponent(res.run_id)}`);
      const status = await fetchRunStatus(res.run_id, activeToken);
      setRunStatus(status);
    } catch (err) {
      setBackendError(err instanceof Error ? err.message : String(err));
    } finally {
      setIsStarting(false);
    }
  }

  async function handleResetDemo() {
    if (!activeToken) return;
    setRbacError(null);
    setCommitFeedback(null);
    setCertificate(null);
    setBackendError(null);
    try {
      await resetDemo(activeToken);
      setRunId(null);
      setRunGenerator(null);
      window.history.replaceState(null, "", window.location.pathname);
      setRunStatus(null);
      setModernFiles(null);
    } catch (err) {
      setBackendError(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleApproveRule(ruleId: string) {
    if (!activeToken || !runId) return;
    setIsApproving(true);
    setRbacError(null);
    try {
      const rule = project?.rules.find((r) => r.id === ruleId);
      await submitRuleApproval(runId, ruleId, `Approved ${ruleId}: ${rule?.title ?? "rule"}.`, activeToken);
      // The server queues Loop 2 once every rule the evidence waits on is approved; just refresh.
      const status = await fetchRunStatus(runId, activeToken);
      setRunStatus(status);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setRbacError(`HTTP 403 Forbidden: ${err.body}`);
      } else {
        setRbacError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setIsApproving(false);
    }
  }

  async function handleTriggerCutoverCommit() {
    if (!activeToken) return;
    const targetRunId = runId || "manual-check";
    setCommitFeedback(null);
    try {
      const res = await commitCutover(
        targetRunId,
        mode,
        `Cutover release for ${targetRunId}`,
        activeToken
      );
      setCommitFeedback(JSON.stringify(res));
      if (runId) {
        const status = await fetchRunStatus(runId, activeToken);
        setRunStatus(status);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setCommitFeedback(`HTTP ${err.status}: ${err.body}`);
      } else {
        setCommitFeedback(err instanceof Error ? err.message : String(err));
      }
    }
  }

  async function handleOpenCertificate() {
    if (!activeToken || !runId) return;
    try {
      const cert = await fetchCertificate(runId, activeToken);
      setCertificate(cert);
    } catch (err) {
      setBackendError(err instanceof Error ? err.message : String(err));
    }
  }

  const isRunning = runStatus?.meta?.status === "RUNNING" || isStarting;
  const approvedRules = runStatus?.meta?.approved_rules ?? [];
  const canOpenCertificate =
    Boolean(runId) &&
    latestReport?.status === "EQUIVALENT" &&
    latestReport.matched === latestReport.total;

  const runState = runStatus?.meta?.state;

  // Earlier runs for the sidebar; reloaded when a run starts or changes state, so its badge stays current.
  useEffect(() => {
    if (!activeToken) return;
    let stopped = false;
    fetchRuns(activeToken)
      .then((runs) => {
        if (stopped) return;
        setPastRuns(runs);
        setPastRunsError(null);
      })
      .catch((err) => {
        if (stopped) return;
        setPastRunsError(
          err instanceof ApiError && err.status === 404
            ? "This backend has no run list yet. Restart it to load the update."
            : "Could not load earlier runs."
        );
      });
    return () => {
      stopped = true;
    };
  }, [activeToken, runId, runState]);
  const showSwarm = Boolean(runId) && runGenerator === "swarm";

  return (
    <div className="flex min-h-screen flex-col bg-app text-fg lg:flex-row">
      <Sidebar
        tokens={tokens}
        activeRole={activeRole}
        onRoleChange={(r) => {
          setActiveRole(r);
          setRbacError(null);
        }}
        project={project}
        approvedRules={approvedRules}
        hasSwarm={showSwarm}
        runs={pastRuns}
        runsError={pastRunsError}
        currentRunId={runId}
        onResetDemo={handleResetDemo}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar
          project={project}
          runId={runId}
          runState={runState}
          mode={mode}
          onModeChange={setMode}
          generator={generator}
          onGeneratorChange={setGenerator}
          maxWorkers={maxWorkers}
          onMaxWorkersChange={setMaxWorkers}
          isRunning={isRunning}
          canStart={Boolean(tokens)}
          onStartRun={handleStartRun}
        />

        {backendError && (
          <div className="px-4 pt-3">
            <Notice tone="warn">{backendError}</Notice>
          </div>
        )}

        <main className="grid flex-1 grid-cols-1 gap-3 p-3 xl:grid-cols-[minmax(0,1fr)_340px]">
          <div className="flex min-w-0 flex-col gap-3">
            {showSwarm && runId && (
              <div id="swarm" className="scroll-mt-14">
                <SwarmPanel
                  key={runId}
                  runId={runId}
                  token={activeToken}
                  // Loop 1 (generating) and Loop 2 (approved, verifying): the swarm posts in both.
                  live={!runStatus || ["CREATED", "GENERATING", "APPROVED", "VERIFYING"].includes(runStatus.meta?.state ?? "CREATED")}
                />
              </div>
            )}
            <div id="approvals" className="scroll-mt-14">
              <ComplianceGateCard
                project={project}
                conflicts={latestReport?.regulatory_conflicts ?? []}
                approvedRules={approvedRules}
                activeRole={activeRole}
                submitting={isApproving}
                rbacError={rbacError}
                canApprove={runStatus?.meta?.state === "AWAITING_APPROVAL"}
                onApprove={handleApproveRule}
              />
            </div>
            <div id="diffs" className="scroll-mt-14">
              <DiffInspector report={latestReport} modernCode={modernFiles} project={project} />
            </div>
          </div>

          <aside className="flex min-w-0 flex-col gap-3">
            <EquivalenceMeter
              runId={runId}
              token={activeToken}
              runStatus={runStatus}
              latestReport={latestReport}
              onStatusUpdate={handleStatusUpdate}
              project={project}
            />
            <div id="ledger" className="scroll-mt-14">
              <VirtualLedgerPanel
                entries={runStatus?.virtual_writes ?? []}
                mode={mode}
                canOpenCertificate={canOpenCertificate}
                onTriggerCutoverCommit={handleTriggerCutoverCommit}
                onOpenCertificate={handleOpenCertificate}
                commitFeedback={commitFeedback}
              />
            </div>
          </aside>
        </main>
      </div>

      <CertificateModal certificate={certificate} onClose={() => setCertificate(null)} />
    </div>
  );
}
