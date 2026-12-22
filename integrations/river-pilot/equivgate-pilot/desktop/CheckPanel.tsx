import { invoke } from '@tauri-apps/api/core';
import { useContext, useEffect, useState, type ReactNode } from 'react';
import { act } from '../api';
import type { ExtensionPanelProps } from '../extensions';
import { OpenBrowserTab } from '../hooks';
import { openLink } from '../openLink';
import { BADGES, badgeOf, type Badge } from './extension';
import type { Apps, Check, CheckSummary, Counts, Difference, Part, Result, Ruling, Web } from './check';
import './checkPanel.css';

// EquivGate's report on a thread's folder, as a view of the side pane. It shows what EquivGate stored about a check
// and judges nothing itself. "Check again" goes through src/checks.rs, so the badge and the card follow.

const CHECKING = 'equivgate-checking';
/** How often a running check is read again. */
const POLL_MS = 1_000;
/** How long to wait before trying again when EquivGate gave no answer. */
const RETRY_MS = 5_000;

const ask = <T,>(method: string, params: object) => invoke<T>('extension_call', { method, params });
/** `Gate::call` in src/checks.rs puts the status before EquivGate's own words. */
const wordsOf = (error: unknown) =>
  (error instanceof Error ? error.message : String(error)).replace(/^EquivGate refused \([^)]*\): /, '');
const when = (at: string) =>
  new Date(at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });

const badge = (flag: Badge['flag']) => BADGES.find((one) => one.flag === flag)!;

/** The badge that fits a stored check, by the rules of `flag_for` in src/checks.rs. */
function badgeFor({ status, verdict }: CheckSummary): Badge {
  if (status === 'RUNNING') return badge(CHECKING);
  if (status !== 'DONE') return badge('equivgate-not-checked');
  if (verdict === 'PASS') return badge('equivgate-pass');
  if (verdict === 'NEEDS_APPROVAL') return badge('equivgate-decide');
  return badge(verdict ? 'equivgate-bugs' : 'equivgate-not-checked');
}

function headline(check: Check): string {
  if (check.status === 'RUNNING') return 'Checking…';
  const rules = check.result?.approved_rules?.join(', ');
  switch (check.status === 'DONE' && check.verdict) {
    case 'PASS':
      return rules
        ? `The new code follows ${rules} and otherwise behaves the same as the old code`
        : 'The new code behaves the same as the old code';
    case 'NEEDS_APPROVAL':
      return 'No bugs found, but you must decide on a rule';
    case 'BUGS':
      return rules
        ? `The new code does not do what the old code and ${rules} ask for`
        : 'The new code behaves differently from the old code';
    case 'CANNOT_RUN':
      return 'The new code did not run';
    default:
      return 'This code could not be checked';
  }
}

/** Why the newest stored result may not be about the code as it is now; nothing when it is. */
function doubt(check: Check, flag: Badge['flag'] | undefined): string | undefined {
  if (check.status === 'RUNNING' || flag === CHECKING || flag === badgeFor(check).flag) return undefined;
  if (!flag)
    return 'The agent may have changed the code after this check. EquivGate checks it again when the agent finishes.';
  if (flag === 'equivgate-not-checked')
    return 'EquivGate could not check the code as it is now. This result is from before.';
  return 'The badge is from another check of this folder. Check again to bring them together.';
}

function Mark({ of, size = 14 }: { of: Badge; size?: number }) {
  return (
    <svg viewBox="0 0 16 16" width={size} height={size} style={{ color: of.color }} aria-hidden="true">
      {of.paths.map((path) => (
        <path key={path} d={path} fill="currentColor" fillRule="evenodd" />
      ))}
    </svg>
  );
}

function show(value: unknown): string {
  if (value === undefined) return 'missing';
  return typeof value === 'string' ? value : JSON.stringify(value);
}

function Table({ head, rows }: { head: string[]; rows: [string, ...ReactNode[]][] }) {
  return (
    <table>
      <thead>
        <tr>
          {head.map((name) => (
            <th key={name} scope="col">
              {name}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map(([name, ...cells]) => (
          <tr key={name}>
            <th scope="row">{name}</th>
            {cells.map((cell, at) => (
              <td key={at}>{cell}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const bad = (count: number) => (count ? <span className="equivgate-bad">{count}</span> : count);
const same = (part: Part) => (
  <span className={part.different ? 'equivgate-bad' : undefined}>
    {part.same} of {part.cases}
  </span>
);

function Numbers({ result }: { result: Result }) {
  const row = (name: string, counts: Counts): [string, ...ReactNode[]] => [
    name,
    counts.cases,
    counts.matched,
    bad(counts.bugs),
    bad(counts.database_row_differences),
    counts.held_for_rules,
  ];
  const lines = result.training.legacy_code_run_percent;
  return (
    <section>
      <h3>Engine</h3>
      <Table
        head={['Cases', 'Run', 'Same', 'Bugs', 'Rows differ', 'Held']}
        rows={[row('Given', result.training), row('Hidden', result.hidden)]}
      />
      <p className="equivgate-note">
        Hidden cases are new on every check, and only their counts are shown.
        {lines !== null && ` The given cases ran ${lines}% of the old code's lines.`}
      </p>
    </section>
  );
}

function WebNumbers({ web }: { web: Web }) {
  const rows: [string, ...ReactNode[]][] = [];
  if (web.requests) rows.push(['Server answers', same(web.requests.training), same(web.requests.hidden)]);
  if (web.page) rows.push(['Page steps', same(web.page.training), same(web.page.hidden)]);
  const stopped = web.page && web.page.training.different + web.page.hidden.different > 0;
  return (
    <section>
      <h3>Web server and page</h3>
      <Table head={['Old and new side by side', 'Given, same', 'Hidden, same']} rows={rows} />
      <p className="equivgate-note">
        The same clicks go to the old and the new page, and the text and the picture are compared after each one.
        {stopped && ' The steps stop at the first difference.'}
      </p>
    </section>
  );
}

const SIDES = { legacy: 'Legacy app', modernized: 'Modernized app' } as const;

/** Links to the old and the new web app, which EquivGate runs from the first click until they are stopped. */
function TryApps({ check }: { check: string }) {
  const openBrowserTab = useContext(OpenBrowserTab);
  const [apps, setApps] = useState<Apps>();
  const [busy, setBusy] = useState<'start_apps' | 'stop_apps'>();
  const [problem, setProblem] = useState<string>();

  useEffect(() => {
    let stopped = false;
    ask<Apps>('apps', { check }).then(
      (found) => !stopped && setApps(found),
      () => {}, // the panel already says when EquivGate does not answer
    );
    return () => {
      stopped = true;
    };
  }, [check]);

  if (!apps?.available) return null;
  const tell = async (method: 'start_apps' | 'stop_apps', then?: (now: Apps) => Promise<void>) => {
    setBusy(method);
    setProblem(undefined);
    try {
      const now = await ask<Apps>(method, { check });
      setApps(now);
      await then?.(now);
    } catch (error) {
      setProblem(wordsOf(error));
    } finally {
      setBusy(undefined);
    }
  };
  // Asking to start is also right while they run: EquivGate then only says where, or starts them again with newer code.
  const open = (side: keyof typeof SIDES) =>
    tell('start_apps', async ({ running }) => {
      if (running) await openLink(running[side], { openBrowserTab });
    });
  return (
    <section>
      <h3>Try both apps</h3>
      <ul className="equivgate-apps">
        {(Object.keys(SIDES) as (keyof typeof SIDES)[]).map((side) => (
          <li key={side}>
            <span>{SIDES[side]}</span>
            <button type="button" className="equivgate-link" disabled={!!busy} onClick={() => void open(side)}>
              {apps.running?.[side] ?? 'Open'}
            </button>
          </li>
        ))}
      </ul>
      <p className="equivgate-note" role="status">
        {busy === 'start_apps' && !apps.running
          ? 'Starting both apps…'
          : 'Each app has its own copy of the sample data. What you change is gone when they stop.'}
      </p>
      {problem && (
        <pre className="equivgate-problem" role="alert">
          {problem}
        </pre>
      )}
      {apps.running && (
        <button type="button" disabled={!!busy} onClick={() => void tell('stop_apps')}>
          Stop both
        </button>
      )}
    </section>
  );
}

/** One value the old and the new code disagree on. */
function Values({ name, old, now, oldName = 'Old' }: { name: string; old: unknown; now: unknown; oldName?: string }) {
  return (
    <dl className="equivgate-values">
      <dt className="equivgate-field">{name}</dt>
      <dt>{oldName}</dt>
      <dd>{show(old)}</dd>
      <dt>New</dt>
      <dd className="equivgate-bad">{show(now)}</dd>
    </dl>
  );
}

function EngineDifference({ of: found, oldName }: { of: Difference; oldName: string }) {
  const { expected, actual } = found;
  const fields = found.fields?.length
    ? found.fields
    : Object.keys({ ...expected, ...actual }).filter((name) => show(expected?.[name]) !== show(actual?.[name]));
  return (
    <li>
      <code>{found.table ? `${found.table}, row ${found.primary_key}` : found.case_id}</code>
      {expected && actual ? (
        fields.map((name) => (
          <Values key={name} name={name} old={expected[name]} now={actual[name]} oldName={oldName} />
        ))
      ) : (
        <p className="equivgate-bad">
          {expected ? 'Missing from the new code' : 'The old code does not produce this'}
        </p>
      )}
      {found.case && (
        <details>
          <summary>Input</summary>
          <pre>{JSON.stringify(found.case, null, 2)}</pre>
        </details>
      )}
    </li>
  );
}

function Differences({ result }: { result: Result }) {
  const web = result.web?.differences ?? [];
  const total = result.training.bugs + result.training.database_row_differences;
  const shown = result.differences.length;
  if (!web.length && !shown)
    return result.verdict === 'BUGS' ? (
      <p className="equivgate-note">
        Only hidden cases showed the difference, so there is no example to show: the given cases miss this behaviour.
      </p>
    ) : null;
  const oldName = result.approved_rules?.length ? 'Should be' : 'Old';
  return (
    <section>
      <h3>
        What differs
        {total > shown && <span className="equivgate-quiet"> · first {shown} of {total} in the engine</span>}
      </h3>
      <ul className="equivgate-list">
        {result.differences.map((found, at) => (
          <EngineDifference key={at} of={found} oldName={oldName} />
        ))}
        {web.map((found, at) => (
          <li key={`web-${at}`}>
            <code>{found.where}</code>
            <Values name={`${found.part}: ${found.what}`} old={found.old} now={found.new} />
            {found.sent !== null && (
              <details>
                <summary>Sent</summary>
                <pre>{show(found.sent)}</pre>
              </details>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The rules behind a check, and what the user decided. The buttons only make EquivGate ask in its own window. */
function Rules({
  check,
  deciding,
  decide,
}: {
  check: Check;
  deciding: boolean;
  decide?: (rule: string, decision: Ruling) => void;
}) {
  const rules = check.result?.rules ?? [];
  if (!rules.length) return null;
  return (
    <section>
      <h3>Rules</h3>
      <ul className="equivgate-list">
        {rules.map((rule) => {
          const said = check.rule_decisions?.[rule.id];
          return (
            <li key={rule.id}>
              <p>
                <code>{rule.id}</code> {rule.title}
              </p>
              <details>
                <summary>What the rule says</summary>
                <p>{rule.text}</p>
                <p className="equivgate-quiet">{rule.source}</p>
              </details>
              <p className="equivgate-quiet">
                {said
                  ? `${said.decision === 'APPROVED' ? 'Approved' : 'Rejected'} by ${said.by} on ${when(said.at)}: ${said.reason}`
                  : 'Not decided. Its cases were held and not judged.'}
              </p>
              {decide && (
                <div className="row">
                  {said?.decision !== 'APPROVED' && (
                    <button type="button" disabled={deciding} onClick={() => decide(rule.id, 'APPROVED')}>
                      {said ? 'Approve instead…' : 'Approve…'}
                    </button>
                  )}
                  {said?.decision !== 'REJECTED' && (
                    <button type="button" disabled={deciding} onClick={() => decide(rule.id, 'REJECTED')}>
                      {said ? 'Reject instead…' : 'Reject…'}
                    </button>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {deciding && <p role="status">EquivGate opened a window on your screen. Write your reason there and confirm.</p>}
    </section>
  );
}

const LEFT_OUT: Record<string, string> = {
  legacy_program: 'copy of the old program',
  legacy_folder: 'old code',
  tests: 'tests',
  links: 'links',
  not_importable: 'not importable',
};

function Read({ check, result }: { check: Check; result: Result }) {
  return (
    <details className="equivgate-read">
      <summary>What was checked</summary>
      <dl>
        <dt>Folder</dt>
        <dd>{check.folder}</dd>
        <dt>Called</dt>
        <dd>{result.entry}</dd>
        {result.web && (
          <>
            <dt>Web server</dt>
            <dd>{result.web.server}</dd>
          </>
        )}
        <dt>Code read</dt>
        <dd>
          {result.files.map((file) => (
            <div key={file}>
              {file}
              {result.unchanged_legacy_files.includes(file) && (
                <span className="equivgate-quiet"> (same as the old file)</span>
              )}
            </div>
          ))}
        </dd>
        {Object.entries(result.left_out).map(([why, paths]) => (
          <div key={why} className="equivgate-left-out">
            <dt>Left out</dt>
            <dd>
              {LEFT_OUT[why] ?? why}: {paths.slice(0, 8).join(', ')}
              {paths.length > 8 && ` and ${paths.length - 8} more`}
            </dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function Report({ check, ...rules }: { check: Check } & Omit<Parameters<typeof Rules>[0], 'check'>) {
  const { result } = check;
  const problem = check.error ?? result?.error ?? result?.web?.error;
  return (
    <>
      {problem && <pre className="equivgate-problem">{problem}</pre>}
      {result && <TryApps key={check.check_id} check={check.check_id} />}
      {result && result.verdict !== 'CANNOT_RUN' && <Numbers result={result} />}
      {result?.web && !result.web.error && <WebNumbers web={result.web} />}
      {result && result.verdict !== 'CANNOT_RUN' && <Differences result={result} />}
      <Rules check={check} {...rules} />
      {result && <Read check={check} result={result} />}
    </>
  );
}

export function CheckPanel({ thread, visible }: ExtensionPanelProps) {
  // Another thread is another report: nothing of the last one may stay on the screen.
  return <FolderReport key={`${thread?.id} ${thread?.cwd}`} thread={thread} visible={visible} />;
}

function FolderReport({ thread, visible }: ExtensionPanelProps) {
  const folder = thread?.cwd;
  const flag = badgeOf(thread)?.flag;
  const [checks, setChecks] = useState<CheckSummary[]>();
  const [check, setCheck] = useState<Check>();
  /** An earlier check the user opened; otherwise the newest is shown. */
  const [chosen, setChosen] = useState<string>();
  const [unreachable, setUnreachable] = useState<string>();
  const [refused, setRefused] = useState<string>();
  const [deciding, setDeciding] = useState(false);
  const [asked, setAsked] = useState(0);

  useEffect(() => {
    if (!visible || !folder) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const read = async () => {
      let again = flag === CHECKING ? POLL_MS : 0;
      try {
        const { checks: found } = await ask<{ checks: CheckSummary[] }>('checks', { folder });
        const id = chosen ?? found[0]?.check_id;
        const next = id === undefined ? undefined : await ask<Check>('check', { check: id });
        if (stopped) return;
        setChecks(found);
        setCheck(next);
        setUnreachable(undefined);
        if (found[0]?.status === 'RUNNING' || next?.status === 'RUNNING') again = POLL_MS;
      } catch (error) {
        if (stopped) return;
        setUnreachable(wordsOf(error));
        again = RETRY_MS;
      }
      if (again) timer = setTimeout(() => void read(), again);
    };
    void read();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [visible, folder, chosen, flag, asked]);

  if (!thread || !folder) return <div className="equivgate-panel">Open a thread to see its check.</div>;

  const checkAgain = async () => {
    setRefused(undefined);
    try {
      await act({ action: 'set_flag', id: thread.id, flag: CHECKING, enabled: true });
      setChosen(undefined);
      setAsked((count) => count + 1);
    } catch (error) {
      setRefused(wordsOf(error));
    }
  };
  const decide = async (rule: string, decision: Ruling) => {
    setDeciding(true);
    setRefused(undefined);
    try {
      await ask('rule', { check: check?.check_id, rule, decision });
      await checkAgain(); // the code is judged by the decision
    } catch (error) {
      setRefused(wordsOf(error));
    } finally {
      setDeciding(false);
    }
  };

  const newest = checks?.[0];
  const running = flag === CHECKING || newest?.status === 'RUNNING';
  const older = check !== undefined && check.check_id !== newest?.check_id;
  const doubtful = check && !older && doubt(check, flag);
  const look = check && badgeFor(check);
  return (
    <div className="equivgate-panel">
      {check && look && (
        <header>
          <Mark of={look} size={20} />
          <div role="status">
            <h2>{headline(check)}</h2>
            <p className="equivgate-quiet">
              {check.finished_at ? `Checked ${when(check.finished_at)}` : `Started ${when(check.created_at)}`}
              {older && ' · an earlier check'}
            </p>
          </div>
          {flag && (
            <button
              type="button"
              disabled={running || deciding || Boolean(thread.activeTurn)}
              title="Checks the code as it is now, with new hidden cases"
              onClick={() => void checkAgain()}
            >
              {running ? 'Checking…' : 'Check again'}
            </button>
          )}
        </header>
      )}
      {unreachable && (
        <div className="equivgate-problem" role="alert">
          {unreachable.startsWith('EquivGate is not reachable')
            ? 'EquivGate is not running on this Mac, so there is no newer result to show. Trying again every few seconds.'
            : 'EquivGate could not answer. Trying again every few seconds.'}
          <details>
            <summary>Details</summary>
            {unreachable}
          </details>
        </div>
      )}
      {refused && (
        <p className="equivgate-problem" role="alert">
          {refused}
        </p>
      )}
      {doubtful && <p className="equivgate-doubt">{doubtful}</p>}
      {check && (
        <Report
          check={check}
          deciding={deciding}
          decide={older || running || !flag ? undefined : (rule, decision) => void decide(rule, decision)}
        />
      )}
      {!check && !unreachable && (
        <p className="equivgate-quiet">
          {checks ? 'EquivGate has not checked this folder yet. It does when an agent finishes work in it.' : 'Loading…'}
        </p>
      )}
      {checks && checks.length > 1 && (
        <section>
          <h3>Checks of this folder</h3>
          <ul className="equivgate-history">
            {checks.map((one) => {
              const its = badgeFor(one);
              return (
                <li key={one.check_id}>
                  <button
                    type="button"
                    aria-current={one.check_id === check?.check_id}
                    onClick={() => setChosen(one.check_id === newest?.check_id ? undefined : one.check_id)}
                  >
                    <Mark of={its} />
                    <span>{its.label}</span>
                    <time dateTime={one.created_at}>{when(one.created_at)}</time>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}
    </div>
  );
}
