import type {
  CutoverCertificateResponse,
  DemoTokensResponse,
  ProjectInfo,
  RunStatusResponse,
  RuntimeMode,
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
  runId?: string
): Promise<{ ok: boolean; run_id: string; status: string; mode: string }> {
  return requestJson("/api/runs/start", token, {
    method: "POST",
    body: JSON.stringify({ mode, ...(runId ? { run_id: runId } : {}) }),
  });
}

export async function fetchProject(token: string): Promise<ProjectInfo> {
  return requestJson<ProjectInfo>("/api/project", token);
}

export async function resetDemo(token: string): Promise<{ ok: boolean; message: string }> {
  return requestJson("/api/runs/reset", token, {
    method: "POST",
  });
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
): Promise<{ exists: boolean; code: string; line_count: number; sha256: string | null; seq: number }> {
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
