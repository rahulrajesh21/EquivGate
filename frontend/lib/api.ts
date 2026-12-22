import type {
  CheckProject,
  CutoverCertificateResponse,
  DemoTokensResponse,
  FolderCheck,
  FolderCheckSummary,
  ModernCodeResponse,
  ProjectInfo,
  RuleDecision,
  RunGenerator,
  RunStatusResponse,
  RunSummary,
  RuntimeMode,
  SwarmBoardResponse,
  WorkspaceAppInfo,
  WorkspaceAppLaunch,
} from "./types";

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "http://localhost:7777";

export class ApiError extends Error {
  status: number;
  body: string;

  constructor(status: number, body: string) {
    super(`HTTP ${status}: ${body}`);
    this.status = status;
    this.body = body;
  }
}

async function requestJson<T>(path: string, token?: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  });
  const text = await res.text();
  if (!res.ok) {
    throw new ApiError(res.status, text);
  }
  return JSON.parse(text) as T;
}

export async function fetchDemoTokens(): Promise<DemoTokensResponse> {
  return requestJson<DemoTokensResponse>("/api/auth/demo-tokens");
}

export async function startRun(
  token: string,
  mode: RuntimeMode,
  options: { runId?: string; generator?: RunGenerator; maxWorkers?: number } = {}
): Promise<{ ok: boolean; run_id: string; status: string; mode: string; generator: RunGenerator }> {
  const { runId, generator = "agent", maxWorkers } = options;
  return requestJson("/api/runs/start", token, {
    method: "POST",
    body: JSON.stringify({
      mode,
      generator,
      ...(runId ? { run_id: runId } : {}),
      ...(generator === "swarm" && maxWorkers ? { max_workers: maxWorkers } : {}),
    }),
  });
}

/** The swarm's activity board, for humans: posts after `after` plus the current task cards. */
export async function fetchSwarmBoard(runId: string, token: string, after = 0): Promise<SwarmBoardResponse> {
  return requestJson<SwarmBoardResponse>(
    `/api/swarm/${encodeURIComponent(runId)}/board?after=${after}`,
    token
  );
}

export async function fetchWorkspaceApp(runId: string, token: string): Promise<WorkspaceAppInfo> {
  return requestJson<WorkspaceAppInfo>(`/api/workspace/${encodeURIComponent(runId)}/app`, token);
}

export async function startWorkspaceApp(runId: string, token: string): Promise<{ launch: WorkspaceAppLaunch }> {
  return requestJson(`/api/workspace/${encodeURIComponent(runId)}/app/start`, token, { method: "POST" });
}

export async function stopWorkspaceApp(runId: string, token: string): Promise<{ stopped: boolean }> {
  return requestJson(`/api/workspace/${encodeURIComponent(runId)}/app/stop`, token, { method: "POST" });
}

export async function fetchProject(token: string): Promise<ProjectInfo> {
  return requestJson<ProjectInfo>("/api/project", token);
}

export async function resetDemo(token: string): Promise<{ ok: boolean; message: string }> {
  return requestJson("/api/runs/reset", token, {
    method: "POST",
  });
}

export async function fetchRuns(token: string, limit = 30): Promise<RunSummary[]> {
  const data = await requestJson<{ runs: RunSummary[] }>(`/api/runs?limit=${limit}`, token);
  return data.runs;
}

export async function fetchRunStatus(runId: string, token: string): Promise<RunStatusResponse> {
  return requestJson<RunStatusResponse>(`/api/runs/${encodeURIComponent(runId)}/status`, token);
}

export async function submitRuleApproval(
  runId: string,
  ruleId: string,
  rationale: string,
  token: string
): Promise<{ ok: boolean; ruling_id: number; rule_id: string; job_id: number | null; pending_rules: string[] }> {
  return requestJson("/api/compliance/ruling", token, {
    method: "POST",
    body: JSON.stringify({ run_id: runId, rule_id: ruleId, rationale }),
  });
}

export async function commitCutover(
  runId: string,
  mode: RuntimeMode,
  certificateSummary: string,
  token: string
): Promise<Record<string, unknown>> {
  return requestJson("/api/cutover/commit", token, {
    method: "POST",
    body: JSON.stringify({
      run_id: runId,
      mode,
      certificate_summary: certificateSummary,
    }),
  });
}

export async function fetchModernCode(
  token: string,
  runId: string
): Promise<ModernCodeResponse> {
  return requestJson(`/api/workspace/modern-code?run_id=${encodeURIComponent(runId)}`, token);
}

export async function cancelRun(runId: string, token: string): Promise<{ ok: boolean }> {
  return requestJson(`/api/runs/${encodeURIComponent(runId)}/cancel`, token, { method: "POST" });
}

export async function fetchCertificate(
  runId: string,
  token: string
): Promise<CutoverCertificateResponse> {
  return requestJson<CutoverCertificateResponse>(
    `/api/certificate/${encodeURIComponent(runId)}`,
    token
  );
}

export async function fetchCheckProjects(token: string): Promise<CheckProject[]> {
  return (await requestJson<{ projects: CheckProject[] }>("/api/check-projects", token)).projects;
}

export async function startCheck(
  token: string,
  body: { folder: string; project: string; entry?: string; legacy?: string }
): Promise<FolderCheck> {
  return requestJson<FolderCheck>("/api/checks", token, { method: "POST", body: JSON.stringify(body) });
}

export async function fetchChecks(token: string, limit = 30, folder?: string): Promise<FolderCheckSummary[]> {
  const where = folder ? `&folder=${encodeURIComponent(folder)}` : "";
  return (await requestJson<{ checks: FolderCheckSummary[] }>(`/api/checks?limit=${limit}${where}`, token)).checks;
}

/** Opens a window on this Mac that asks the person there, and waits for the answer. */
export async function decideRule(checkId: string, ruleId: string, decision: RuleDecision, officer: string): Promise<FolderCheck> {
  return requestJson<FolderCheck>(`/api/checks/${encodeURIComponent(checkId)}/rule`, officer, {
    method: "POST",
    body: JSON.stringify({ rule_id: ruleId, decision }),
  });
}

export async function fetchCheck(checkId: string, token: string): Promise<FolderCheck> {
  return requestJson<FolderCheck>(`/api/checks/${encodeURIComponent(checkId)}`, token);
}
