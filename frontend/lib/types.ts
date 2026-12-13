export type RoleKey = "engineer" | "compliance_officer";
export type RuntimeMode = "SHADOW" | "PRODUCTION";

export interface PersonaTokenInfo {
  role: RoleKey;
  sub: string;
  scopes: string[];
  token: string;
}

export interface DemoTokensResponse {
  engineer: PersonaTokenInfo;
  compliance_officer: PersonaTokenInfo;
}

export interface MigrationBug {
  claim_id: string;
  classification: string;
  reason: string;
  expected?: Record<string, unknown> | null;
  actual?: Record<string, unknown> | null;
  payout_drift?: string;
  deductible_drift?: string;
}

export interface RegulatoryConflict {
  claim_id: string;
  policy_id: string;
  filing_lag_days: number;
  classification: string;
  clause: string;
  legacy_output?: Record<string, unknown> | null;
  modern_output?: Record<string, unknown> | null;
  detail: string;
}

export interface DbRowDiff {
  table: string;
  primary_key: string;
  expected?: Record<string, unknown> | null;
  actual?: Record<string, unknown> | null;
}

export interface ReplayReport {
  status: "EQUIVALENT" | "DIVERGENT" | "SANDBOX_ERROR";
  matched: number;
  total: number;
  migration_bug_count: number;
  regulatory_conflict_count: number;
  db_row_mismatch_count: number;
  total_dollar_drift: string;
  migration_bugs: MigrationBug[];
  db_row_diffs: DbRowDiff[];
  regulatory_conflicts: RegulatoryConflict[];
  error?: string;
}

export interface ReplayRunRecord {
  id: number;
  run_id: string;
  iteration: number;
  ts: string;
  status: string;
  matched: number;
  total: number;
  migration_bug_count: number;
  regulatory_conflict_count: number;
  db_row_mismatch_count: number;
  total_dollar_drift: string;
  report_json: string;
}

export interface ComplianceRulingRecord {
  id: number;
  ts: string;
  run_id: string;
  decision: string;
  officer_sub: string;
  rationale: string;
}

export interface VirtualWriteRecord {
  id: number;
  ts: string;
  run_id: string;
  mode: string;
  tool_name: string;
  actor_role: string;
  args_json: string;
  status: string;
}

export interface RunStatusResponse {
  run_id: string;
  meta: {
    run_id: string;
    /** Coarse status for the UI: RUNNING | AWAITING_COMPLIANCE_APPROVAL | COMPLETED | FAILED | UNKNOWN */
    status: string;
    /** Server-side state machine: CREATED, GENERATING, AWAITING_APPROVAL, APPROVED, VERIFYING,
     *  CERTIFIED, SHADOW_RELEASED, RELEASED, FAILED, CANCELLED */
    state?: string;
    submitter_sub?: string;
    mode?: string;
    enforce_30d_ruling?: boolean;
    current_stage?: string;
    current_agent?: string;
    stage_history?: string[];
    error?: string;
  };
  replay_runs: ReplayRunRecord[];
  compliance_rulings: ComplianceRulingRecord[];
  virtual_writes: VirtualWriteRecord[];
  jobs?: { id: number; kind: string; status: string; attempts: number; max_attempts: number; error: string | null }[];
}

export interface CutoverCertificateResponse {
  json: {
    certificate_type: string;
    run_id: string;
    generated_at: string;
    bulletin_clauses: string[];
    legacy_modules: string[];
    modern_artifact: {
      path: string;
      sha256: string;
      seq?: number | null;
      line_count: number;
    };
    compliance_ruling: ComplianceRulingRecord | null;
    replay_iterations: Array<{
      iteration: number;
      status: string;
      matched: number;
      total: number;
      migration_bug_count: number;
      regulatory_conflict_count: number;
      db_row_mismatch_count: number;
      total_dollar_drift: string;
    }>;
    inputs?: Record<string, string>;
    evidence?: {
      ledger_entries: { id: number; kind: string; entry_hash: string }[];
      ledger_head: { entry_id: number; entry_hash: string };
    };
    cutover_ready: boolean;
    /** Null for an unsigned preview (run not certified yet). */
    signature?: {
      algorithm: string;
      key_id: string;
      certificate_sha256: string;
      signature: string;
      ledger_entry_id: number;
    } | null;
  };
  markdown: string;
  /** Release controller's live check of the signed certificate against the ledger and stored code. */
  verification?: { ok: boolean; problems: string[]; certificate_sha256: string | null } | null;
  release_log?: VirtualWriteRecord[];
}
