"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { CertificateModal } from "@/components/CertificateModal";
import { ComplianceGateCard } from "@/components/ComplianceGateCard";
import { DiffInspector } from "@/components/DiffInspector";
import { EquivalenceMeter } from "@/components/EquivalenceMeter";
import { RoleSwitcher } from "@/components/RoleSwitcher";
import { SwarmBoard } from "@/components/SwarmBoard";
import { VirtualLedgerPanel } from "@/components/VirtualLedgerPanel";
import {
  ApiError,
  commitCutover,
  fetchCertificate,
  fetchDemoTokens,
  fetchModernCode,
  fetchRunStatus,
  resetDemo,
  startRun,
  submitRuleApproval,
  fetchProject,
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

  return (
    <div className="flex min-h-screen flex-col bg-[#050608] text-[#e6edf3]">
      <RoleSwitcher
        tokens={tokens}
        activeRole={activeRole}
        onRoleChange={(r) => {
          setActiveRole(r);
          setRbacError(null);
        }}
        mode={mode}
        onModeChange={setMode}
        generator={generator}
        onGeneratorChange={setGenerator}
        maxWorkers={maxWorkers}
        onMaxWorkersChange={setMaxWorkers}
        isRunning={isRunning}
        onStartRun={handleStartRun}
        onResetDemo={handleResetDemo}
        runId={runId}
      />

      {backendError && (
        <div className="mx-auto mt-3 w-full max-w-[1600px] px-5">
          <div className="rounded border border-amber-500/50 bg-amber-950/30 px-4 py-2 font-mono text-xs text-amber-200">
            {backendError}
          </div>
        </div>
      )}

      {runId && runGenerator === "swarm" && (
        <div className="mx-auto mt-4 w-full max-w-[1600px] px-5">
          <SwarmBoard
            key={runId}
            runId={runId}
            token={activeToken}
            live={!runStatus || ["CREATED", "GENERATING"].includes(runStatus.meta?.state ?? "CREATED")}
          />
        </div>
      )}

      <main className="mx-auto grid w-full max-w-[1600px] flex-1 grid-cols-1 gap-4 p-5 lg:grid-cols-12">
        {/* Left Column */}
        <div className="lg:col-span-3">
          <EquivalenceMeter
            runId={runId}
            token={activeToken}
            runStatus={runStatus}
            latestReport={latestReport}
            onStatusUpdate={handleStatusUpdate}
            project={project}
          />
        </div>

        {/* Center Column */}
        <div className="flex flex-col gap-4 lg:col-span-6">
          <DiffInspector report={latestReport} modernCode={modernFiles} project={project} />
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

        {/* Right Column */}
        <div className="lg:col-span-3">
          <VirtualLedgerPanel
            entries={runStatus?.virtual_writes ?? []}
            mode={mode}
            canOpenCertificate={canOpenCertificate}
            onTriggerCutoverCommit={handleTriggerCutoverCommit}
            onOpenCertificate={handleOpenCertificate}
            commitFeedback={commitFeedback}
          />
        </div>
      </main>

      <CertificateModal
        certificate={certificate}
        onClose={() => setCertificate(null)}
      />
    </div>
  );
}
