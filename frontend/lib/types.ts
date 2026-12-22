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

export interface RuleSummary {
  id: string;
  title: string;
  source: string;
  applies_when: string;
  approver_role: string;
  generator_hint: string;
  sha256: string;
}

/** GET /api/project: naming and config of the active project (no case data). */
export interface ProjectInfo {
  id: string;
  title: string;
  sha256: string;
  case: { id_field: string; noun: string; noun_plural: string };
  candidate: {
    filename: string;
    signature: string;
    entry_module?: string;
    layout?: Record<string, string>[];
  };
  comparison: { fields: string[]; drift_field: string | null };
  state_tables: string[];
  rules: RuleSummary[];
  approver_label: string;
}

export interface MigrationBug {
  case_id: string;
  classification: string;
  reason: string;
  fields?: string[];
  expected?: Record<string, unknown> | null;
  actual?: Record<string, unknown> | null;
  drift?: string;
}

/** A case whose right answer depends on a rule that is not approved yet. */
export interface RegulatoryConflict {
  case_id: string;
  classification: string;
  rule_id: string;
  rule_title: string;
  source: string;
  expected?: Record<string, unknown> | null;
  actual?: Record<string, unknown> | null;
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
  split?: "train" | "holdout";
  /** True when the caller may not see holdout cases (generators, and approvers who submitted the run). */
  details_hidden?: boolean;
  coverage?: CoverageSummary | CoverageReport | null;
  awaiting_rules?: Record<string, number>;
  approved_rules?: string[];
  expected_change_count?: number;
}

export interface CoverageSummary {
  cases: number;
  legacy_lines_percent: number;
  legacy_lines_uncovered: (number | string)[]; // line numbers, or "path:line" for several legacy files
  outcomes: Record<string, number>;
  boundary_cases_complete: boolean;
  boundary_cases_missing: Record<string, number[]>;
}

export interface CoverageReport {
  cases: number;
  legacy_lines: { covered: number; total: number; percent: number; uncovered: (number | string)[] };
  outcomes: Record<string, number>;
  partitions: Record<string, Record<string, number>>;
  required_boundary_cases: Record<string, { required: number[]; missing: number[] }>;
  boundary_cases_complete: boolean;
}

export interface ReplayRunRecord {
  id: number;
  run_id: string;
  iteration: number;
  split?: "train" | "holdout";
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
  rule_id: string;
  rule_sha256?: string | null;
  candidate_sha256?: string | null;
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
    approved_rules?: string[];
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
    project?: { id: string; sha256: string };
    legacy_code_sha256?: string;
    modern_artifact: {
      path: string;
      sha256: string;
      seq?: number | null;
      line_count: number;
      entry?: { path: string; module: string; function: string } | null;
      files?: { path: string; sha256: string; lines: number }[];
    };
    rules?: Array<{
      id: string;
      title: string | null;
      source: string | null;
      sha256: string;
      applied: boolean;
      approval: (Partial<ComplianceRulingRecord> & { ledger_entry_id: number }) | null;
    }>;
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

/** One module of a candidate. */
export interface CandidateFile {
  path: string;
  code: string;
  line_count: number;
}

/** GET /api/workspace/modern-code: the run's latest candidate, every module. */
export interface ModernCodeResponse {
  exists: boolean;
  code: string;
  entry: string | null;
  line_count: number;
  sha256: string | null;
  seq: number;
  files: CandidateFile[];
}

export type RunGenerator = "agent" | "swarm";

/** One earlier run, as GET /api/runs lists it (newest first). */
export interface RunSummary {
  run_id: string;
  created_at: string;
  updated_at: string;
  state: string;
  status: string;
  mode: RuntimeMode;
  generator: RunGenerator;
  max_workers: number | null;
  error: string | null;
}

/** One post on the migration swarm's activity board (GET /api/swarm/{run_id}/board). */
export interface SwarmMessage {
  id: number;
  run_id: string;
  ts: string;
  author: string;
  mentions: string[];
  kind: string;
  task_id: string | null;
  status: string | null;
  text: string;
  payload: Record<string, unknown>;
}

export interface SwarmCritique {
  task_id: string;
  attempt: number;
  function: string;
  legacy_behavior: string;
  observed_divergence: string;
  required_fix: string;
  check: string;
  evidence?: Record<string, unknown>;
}

export interface SwarmReviewNote {
  attempt: number;
  mode: "advisory" | "probe";
  outcome: "diverges" | "equal" | "concern" | "inconclusive" | "not_callable" | "reviewer_error";
  function?: string;
  concern?: string;
  calls?: { call: string; legacy?: string; modern?: string; same?: boolean | null; error?: string }[];
}

export interface SwarmTask {
  task_id: string;
  title: string;
  worker: string | null;
  verifier: string | null;
  owned_files: string[];
  legacy_files: string[];
  kind: string | null;
  status: string;
  attempts: number;
  max_attempts: number;
  updated_at: string;
}

export interface SwarmPlan {
  mode: string;
  language?: string;
  max_workers: number;
  workers: string[];
  verifiers: string[];
  pairing: Record<string, string>;
  tasks: { id: string; title: string; worker: string; verifier: string; legacy_files: string[]; owned_files: string[] }[];
  module_map: Record<string, string>;
  rationale: string;
}

export interface SwarmBoardResponse {
  run_id: string;
  messages: SwarmMessage[];
  plan: SwarmPlan | null;
  max_attempts: number;
  tasks: SwarmTask[];
  last_id: number;
}

/** Model usage and time of one swarm step (a worker attempt or a verifier check). */
export interface SwarmUsage {
  seconds?: number;
  model_calls?: number;
  input_tokens?: number;
  output_tokens?: number;
  cost?: number | null;
}

/** A recorded legacy call, as Python would print it (reference message, for the side-by-side view). */
export interface SwarmSample {
  function: string;
  call: string;
  result: string;
  state: boolean;
}

export interface WorkspaceAppServer {
  url: string;
  port: number;
  alive: boolean;
  pid: number;
}

export interface WorkspaceAppLaunch {
  run_id: string;
  running: boolean;
  started_at: number;
  modern: WorkspaceAppServer;
  legacy: WorkspaceAppServer;
}

export interface WorkspaceAppInfo {
  available: boolean;
  reason?: string;
  modern_module?: string;
  dev: boolean;
  launch: WorkspaceAppLaunch | null;
}

export interface SmokeReport {
  status: "passed" | "failed" | "script_broken" | "skipped";
  reason?: string;
  steps?: number;
  browser?: string;
  captures?: number;
}

/** A project a finished folder can be checked against. */
export interface CheckProject {
  id: string;
  title: string;
  active: boolean;
  rules: CheckRule[];
}

export interface CheckRule {
  id: string;
  title: string;
  source: string;
  applies_when: string;
  text: string;
}

export type RuleDecision = "APPROVED" | "REJECTED";

export interface CheckCounts {
  cases: number;
  matched: number;
  bugs: number;
  database_row_differences: number;
  held_for_rules: number;
  held_same_as_legacy: number;
}

/** One difference on a training case: an output (case_id) or a database row (table). */
export interface CheckDifference {
  case_id?: string;
  fields?: string[];
  case?: Record<string, unknown> | null;
  table?: string;
  primary_key?: string;
  expected?: Record<string, unknown> | null;
  actual?: Record<string, unknown> | null;
}

export interface CheckPart {
  cases: number;
  same: number;
  different: number;
}

/** The new web server and page next to the old ones; only for a project with a web app. */
export interface CheckWeb {
  server: string;
  requests: { training: CheckPart; hidden: CheckPart } | null;
  page: { training: CheckPart; hidden: CheckPart } | null; // a session of steps ends at its first difference
  differences: { part: "server" | "page" | "database"; where: string; sent: unknown; what: string; old: unknown; new: unknown }[];
  error: string | null;
}

export type CheckVerdict = "PASS" | "BUGS" | "NEEDS_APPROVAL" | "CANNOT_RUN";

export interface CheckResult {
  entry: string;
  files: string[];
  left_out: Record<string, string[]>;
  unchanged_legacy_files: string[];
  code_sha256: string;
  training: CheckCounts & { legacy_code_run_percent: number | null };
  hidden: CheckCounts; // counts only: the hidden cases themselves are never sent
  differences: CheckDifference[];
  rules_to_approve: string[];
  /** Every rule this check met or followed; checks from before rules could be decided here have none. */
  rules?: CheckRule[];
  approved_rules?: string[];
  rejected_rules?: string[];
  web?: CheckWeb | null; // not in checks from before the web app was compared
  error: string | null;
  verdict: CheckVerdict;
}

export interface FolderCheckSummary {
  check_id: string;
  created_at: string;
  finished_at: string | null;
  project: string;
  folder: string;
  entry: string | null;
  legacy: string | null;
  status: "RUNNING" | "DONE" | "NOT_CHECKED";
  verdict: CheckVerdict | null;
  error: string | null;
}

export interface FolderCheck extends FolderCheckSummary {
  result: CheckResult | null;
  /** By rule id, as it stands now: it can be newer than the check. */
  rule_decisions?: Record<string, { decision: RuleDecision; by: string; reason: string; at: string }>;
}
