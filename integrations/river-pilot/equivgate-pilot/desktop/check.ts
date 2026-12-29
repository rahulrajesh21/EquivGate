// What EquivGate's API says about a check (`CheckStore.get` in control/checks.py).

export type Ruling = 'APPROVED' | 'REJECTED';

export interface CheckSummary {
  check_id: string;
  created_at: string;
  finished_at: string | null;
  folder: string;
  status: 'RUNNING' | 'DONE' | 'NOT_CHECKED';
  verdict: 'PASS' | 'BUGS' | 'NEEDS_APPROVAL' | 'CANNOT_RUN' | null;
  error: string | null;
}

export interface Counts {
  cases: number;
  matched: number;
  bugs: number;
  database_row_differences: number;
  held_for_rules: number;
}

/** An output (`case_id`) or a database row (`table`) that is not as it should be. */
export interface Difference {
  case_id?: string;
  fields?: string[];
  case?: Record<string, unknown> | null;
  table?: string;
  primary_key?: string;
  expected?: Record<string, unknown> | null;
  actual?: Record<string, unknown> | null;
}

export interface Part {
  cases: number;
  same: number;
  different: number;
}

/** The new web server and page next to the old ones, for a project that has them. */
export interface Web {
  server: string;
  requests: { training: Part; hidden: Part } | null;
  page: { training: Part; hidden: Part } | null;
  /** The project's own requests by address, without what was asked for in it. Not in results of an older EquivGate. */
  addresses?: { address: string; cases: number; same: number }[];
  differences: { part: string; where: string; sent: unknown; what: string; old: unknown; new: unknown; ran?: Ran }[];
  error: string | null;
}

/** The checked folder's web app, to try (`CheckStore.apps`). `running` has the addresses of both while they run. */
export interface Apps {
  available: boolean;
  running: { legacy: string; modernized: string; code_sha256: string } | null;
}

/** A rule of the business the code's behaviour may change by. */
export interface Rule {
  id: string;
  title: string;
  text: string;
  source: string;
}

/** Functions that ran for a request that differs. Only a hint: the names of the two apps are not matched. */
export interface Ran {
  old: RanLine[];
  new: RanLine[];
}

export interface RanLine {
  function: string;
  file: string;
  calls: string[];
  more: number;
}

/** Recorded use of the old app, by real or by simulated people, replayed on both. Of the values only plain numbers: the rest is real people's data. */
export interface Replay {
  name: string;
  /** By people who do not exist. Not in results of an older EquivGate. */
  simulated?: boolean;
  actions: number;
  same: number;
  different: number;
  database_row_differences: number;
  held_for_rules: number;
  unsteady?: number; // not in results of an older EquivGate
  first: { action: number | null; part: string; what: string; asked?: string; numbers?: [string, string][]; ran?: Ran }[];
  error: string | null;
}

export interface CodeFunction {
  name: string;
  line: number;
  lines: number;
  /** How many of its lines ran; 0: it did not run. */
  ran: number;
  by: ('given' | 'hidden' | 'recorded')[];
}

/** Which code of one app ran during the check (control/tested.py). */
export interface Side {
  /** Null for a language whose functions EquivGate does not know. */
  functions: { total: number; ran: number } | null;
  lines: { total: number; ran: number };
  files: { file: string; functions: CodeFunction[] }[];
  not_loaded: { file: string; functions: number }[];
}

export interface Coverage {
  old: Side | null;
  new: Side | null;
  /** False: a part of the check could not say what ran. */
  complete: boolean;
}

export interface Result {
  code_sha256: string;
  entry: string;
  files: string[];
  left_out: Record<string, string[]>;
  unchanged_legacy_files: string[];
  training: Counts & { legacy_code_run_percent: number | null };
  /** Counts only: EquivGate never sends the hidden cases. */
  hidden: Counts;
  differences: Difference[];
  rules?: Rule[];
  approved_rules?: string[];
  web?: Web | null;
  recorded?: Replay[];
  coverage?: Coverage | null; // undefined in results of an older EquivGate
  error: string | null;
  verdict: NonNullable<CheckSummary['verdict']>;
}

export interface Check extends CheckSummary {
  result: Result | null;
  /** By rule, as it stands now: it can be newer than the check. */
  rule_decisions?: Record<string, { decision: Ruling; by: string; reason: string; at: string }>;
}

/** One old function and the new one that a mapping names for it (`_result` in module_check/mapping.py). */
export interface FunctionResult {
  legacy: string;
  modern: string | null;
  status: 'same' | 'different' | 'not_checked' | 'refused';
  reason: string | null;
  calls: number;
  different: number;
  differences: { old_call: string; new_call: string; fields: Record<string, { old: string; new: string }> }[];
  not_compared: string[];
  converted: string[];
  notes: string[];
  /** Of a function that differs: the agents whose folder its lines come from. */
  written_by?: { id: string; title: string }[];
}

/** The job of one mapping agent, as src/mapper.rs kept it. */
export interface MappingJob {
  folder?: string;
  error: string | null;
  /** The captain that was told of what differs or could not be tested again; null when none was found. */
  told?: { id: string; title: string; last: boolean; failed?: string } | null;
  result: { functions: FunctionResult[]; not_comparable: Record<string, string> } | null;
}
