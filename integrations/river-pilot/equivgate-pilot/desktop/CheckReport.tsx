import type { ReactNode } from 'react';
import type { Apps, Check, Counts, Difference, Part, Ran, Replay, Result, Rule, Ruling } from './check';
import { Few, Problem } from './parts';
import { TryApps } from './TryApps';
import { duration, secondsOf, when } from './words';

// What a finished check found. What needs the user comes first: a rule to decide, then what differs.

function show(value: unknown): string {
  if (value === undefined) return 'missing';
  return typeof value === 'string' ? value : JSON.stringify(value);
}

/** Both values as they are read; as data where they would read the same, such as the number 1 and the text "1". */
function showBoth(old: unknown, now: unknown): [string, string] {
  const read: [string, string] = [show(old), show(now)];
  return read[0] === read[1] ? [JSON.stringify(old) ?? read[0], JSON.stringify(now) ?? read[1]] : read;
}

const differ = (count: number) => `${count} ${count === 1 ? 'differs' : 'differ'}`;

/** One count of the table. The words say what the colour says. */
function Same({ same, cases, other, held = 0 }: { same: number; cases: number; other: number; held?: number }) {
  if (!cases) return <span className="equivgate-quiet">Not reached</span>;
  return (
    <>
      <span className={other ? 'equivgate-bad' : undefined}>
        {same} of {cases} the same
      </span>
      {other > 0 && <small className="equivgate-bad">{differ(other)}</small>}
      {held > 0 && <small>{held} held for a rule</small>}
    </>
  );
}
const cases = (of: Counts) => <Same same={of.matched} cases={of.cases} other={of.bugs} held={of.held_for_rules} />;
const part = (of: Part) => <Same same={of.same} cases={of.cases} other={of.different} />;
const rows = (count: number) => (count ? <span className="equivgate-bad">{differ(count)}</span> : 'All the same');

function Compared({ result, hasApp }: { result: Result; hasApp: boolean }) {
  const { training, hidden } = result;
  const web = result.web?.error ? undefined : result.web;
  const lines: [string, ReactNode, ReactNode][] = [];
  if (training.cases || !web) { // an app that is only a web app has no function to call
    lines.push(['Results of the code', cases(training), cases(hidden)],
      ['Database rows', rows(training.database_row_differences), rows(hidden.database_row_differences)]);
  }
  if (web?.requests) lines.push(['Answers of the web server', part(web.requests.training), part(web.requests.hidden)]);
  if (web?.page) lines.push(['Steps on the page', part(web.page.training), part(web.page.hidden)]);
  const stopped = web?.page && web.page.training.different + web.page.hidden.different > 0;
  const read = training.legacy_code_run_percent;
  return (
    <section>
      <h3>Old and new code compared</h3>
      <table>
        <thead>
          <tr>
            <td />
            <th scope="col">Given cases</th>
            <th scope="col">Hidden cases</th>
          </tr>
        </thead>
        <tbody>
          {lines.map(([name, given, unseen]) => (
            <tr key={name}>
              <th scope="row">{name}</th>
              <td>{given}</td>
              <td>{unseen}</td>
            </tr>
          ))}
          {hasApp && !result.web && (
            <tr>
              <th scope="row">Web server and page</th>
              <td colSpan={2} className="equivgate-quiet">
                Not compared
              </td>
            </tr>
          )}
        </tbody>
      </table>
      <p className="equivgate-quiet">
        Hidden cases are new on every check, and only their counts are shown.
        {typeof read === 'number' && ` The given cases ran ${read}% of the old code's lines.`}
        {stopped && ' The steps on the page stop at the first difference.'}
        {hasApp && !result.web && ' This project does not tell EquivGate how to compare the web server and the page.'}
      </p>
    </section>
  );
}

/** One value the old and the new code disagree on. */
function Values({ name, old, now, oldName = 'Old' }: { name: string; old: unknown; now: unknown; oldName?: string }) {
  const [before, after] = showBoth(old, now);
  return (
    <dl className="equivgate-values">
      <dt className="equivgate-field">{name}</dt>
      <dt>{oldName}</dt>
      <dd>{before}</dd>
      <dt>New</dt>
      <dd className="equivgate-bad">{after}</dd>
    </dl>
  );
}

function EngineDifference({ of: found, oldName }: { of: Difference; oldName: string }) {
  const { expected, actual } = found;
  const fields = found.fields?.length
    ? found.fields
    : Object.keys({ ...expected, ...actual }).filter(
        (name) => JSON.stringify(expected?.[name]) !== JSON.stringify(actual?.[name]),
      );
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

/** Real use of the old app, replayed on both: counts and places, no values. */
/** Who called whom, to show where to look. */
function WhatRan({ of }: { of?: Ran }) {
  if (!of?.new.length && !of?.old.length) return null;
  return (
    <details>
      <summary>Functions that ran</summary>
      {([['New code', of.new], ['Old code', of.old]] as const).map(([name, lines]) => (
        <div key={name}>
          <p>{name}</p>
          <ul>
            {lines.map((line) => (
              <li key={`${line.file}:${line.function}`}>
                <code>{line.function}</code> <small>{line.file}</small>
                {line.calls.length > 0 && ` → ${line.calls.join(', ')}`}
                {line.more > 0 && ` and ${line.more} more`}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </details>
  );
}

function RealUse({ replays }: { replays: Replay[] }) {
  if (!replays.length) return null;
  return (
    <section>
      <h3>Real use of the old app, replayed</h3>
      <ul className="equivgate-cards">
        {replays.map((of) => (
          <li key={of.name}>
            <code>{of.name}</code>
            <p>
              <Same same={of.same} cases={of.actions} other={of.different} held={of.held_for_rules} />
            </p>
            {(of.unsteady ?? 0) > 0 && (
              <p>
                In {of.unsteady} of them the old app does something differently each time. Those places were not compared.
              </p>
            )}
            {of.database_row_differences > 0 && (
              <p>Database rows: {rows(of.database_row_differences)}</p>
            )}
            {of.first.length > 0 && (
              <ul>
                {of.first.map((found, at) => (
                  <li key={at}>
                    {found.action === null ? 'At the end' : `Action ${found.action}`}: {found.part}
                    {found.what && `, ${found.what}`}
                    {found.asked && (
                      <>
                        {' '}
                        <code>{found.asked}</code>
                      </>
                    )}
                    {found.numbers?.map(([old, now], i) => (
                      <p key={i}>
                        Old {old}, new {now}
                      </p>
                    ))}
                    <WhatRan of={found.ran} />
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
      <p className="equivgate-quiet">
        Recordings hold real data, so of the values only plain numbers that differ are shown, here and to agents.
      </p>
    </section>
  );
}

function Differences({ result }: { result: Result }) {
  const web = result.web?.differences ?? [];
  const total = result.training.bugs + result.training.database_row_differences;
  const shown = result.differences.length;
  const real = result.recorded?.some((of) => of.first.length);
  if (!web.length && !shown)
    return result.verdict === 'BUGS' && !real ? (
      <section>
        <h3>What differs</h3>
        <p>
          Only hidden cases showed the difference, so there is no example to show: the given cases miss this behaviour.
        </p>
      </section>
    ) : null;
  const oldName = result.approved_rules?.length ? 'Should be' : 'Old';
  const items = [
    ...web.map((found, at) => (
      <li key={`web-${at}`}>
        <code>{found.where}</code>
        <Values name={`${found.part}: ${found.what}`} old={found.old} now={found.new} />
        {found.sent !== null && (
          <details>
            <summary>Sent</summary>
            <pre>{show(found.sent)}</pre>
          </details>
        )}
        <WhatRan of={found.ran} />
      </li>
    )),
    ...result.differences.map((found, at) => <EngineDifference key={at} of={found} oldName={oldName} />),
  ];
  return (
    <section>
      <h3>What differs</h3>
      <Few items={items} limit={3} className="equivgate-cards" />
      {total > shown && (
        <p className="equivgate-quiet">
          EquivGate keeps the first {shown} of the {total} differences in the code&apos;s results.
        </p>
      )}
    </section>
  );
}

export interface Deciding {
  /** EquivGate's own window is open and waits for the user. */
  deciding: boolean;
  decide?: (rule: string, decision: Ruling) => void;
}

/** Rules and what the user decided. The buttons only make EquivGate ask in its own window. */
function Rules({ check, rules, title, deciding, decide }: { check: Check; rules: Rule[]; title: string } & Deciding) {
  if (!rules.length) return null;
  return (
    <section>
      <h3>{title}</h3>
      <ul className="equivgate-cards">
        {rules.map((rule) => {
          const said = check.rule_decisions?.[rule.id];
          return (
            <li key={rule.id}>
              <p>
                <strong>{rule.title}</strong>
              </p>
              <p className="equivgate-quiet">
                <code>{rule.id}</code>
                {said
                  ? ` · ${said.decision === 'APPROVED' ? 'Approved' : 'Rejected'} by ${said.by}, ${when(said.at)}`
                  : ' · Not decided. Its cases were held and not judged.'}
              </p>
              {said?.reason && <p className="equivgate-quiet">Reason: “{said.reason}”</p>}
              <details open={!said || undefined}>
                <summary>What the rule says</summary>
                <p>{rule.text}</p>
                <p className="equivgate-quiet">Source: {rule.source}</p>
              </details>
              {decide && !said && (
                <div className="row">
                  <button type="button" disabled={deciding} onClick={() => decide(rule.id, 'APPROVED')}>
                    Approve…
                  </button>
                  <button type="button" disabled={deciding} onClick={() => decide(rule.id, 'REJECTED')}>
                    Reject…
                  </button>
                </div>
              )}
              {decide && said && (
                <button
                  type="button"
                  className="equivgate-more"
                  disabled={deciding}
                  onClick={() => decide(rule.id, said.decision === 'APPROVED' ? 'REJECTED' : 'APPROVED')}
                >
                  {said.decision === 'APPROVED' ? 'Reject it instead…' : 'Approve it instead…'}
                </button>
              )}
            </li>
          );
        })}
      </ul>
      {deciding && (
        <p className="equivgate-doubt" role="status">
          EquivGate opened a window on your screen. Write your reason there and confirm.
        </p>
      )}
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
  const took = secondsOf(check);
  const facts: [string, ReactNode][] = [
    ['Folder', check.folder],
    ['Called', result.entry],
    ...(result.web ? [['Web server', result.web.server] as [string, ReactNode]] : []),
    [
      'Code read',
      result.files.map((file) => (
        <div key={file}>
          {file}
          {result.unchanged_legacy_files.includes(file) && (
            <span className="equivgate-quiet"> (same as the old file)</span>
          )}
        </div>
      )),
    ],
    ...Object.entries(result.left_out).map(([why, paths]): [string, ReactNode] => [
      `Left out: ${LEFT_OUT[why] ?? why}`,
      `${paths.slice(0, 8).join(', ')}${paths.length > 8 ? ` and ${paths.length - 8} more` : ''}`,
    ]),
    ['Fingerprint of the code', result.code_sha256.slice(0, 16)],
    ['Check', took === undefined ? check.check_id : `${check.check_id}, ${duration(took)}`],
  ];
  return (
    <details className="equivgate-read">
      <summary>What was checked</summary>
      <dl>
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

export function CheckReport({
  check,
  hasApp,
  apps,
  setApps,
  ...deciding
}: { check: Check; hasApp: boolean; apps?: Apps; setApps: (now: Apps) => void } & Deciding) {
  const { result } = check;
  const problem = check.error ?? result?.error ?? result?.web?.error;
  const ran = result && result.verdict !== 'CANNOT_RUN' ? result : undefined;
  const rules = result?.rules ?? [];
  const open = rules.filter((rule) => !check.rule_decisions?.[rule.id]);
  const decided = rules.filter((rule) => check.rule_decisions?.[rule.id]);
  return (
    <>
      {problem && <Problem text={problem} mild={check.status === 'NOT_CHECKED'} />}
      <Rules
        check={check}
        rules={open}
        title={open.length > 1 ? 'Rules for you to decide' : 'A rule for you to decide'}
        {...deciding}
      />
      {ran && <Differences result={ran} />}
      {ran && <RealUse replays={ran.recorded ?? []} />}
      {ran && <Compared result={ran} hasApp={hasApp} />}
      {apps?.available && <TryApps key={check.check_id} check={check.check_id} apps={apps} setApps={setApps} />}
      <Rules check={check} rules={decided} title={decided.length > 1 ? 'Rules you decided' : 'The rule you decided'} {...deciding} />
      {result && <Read check={check} result={result} />}
    </>
  );
}
