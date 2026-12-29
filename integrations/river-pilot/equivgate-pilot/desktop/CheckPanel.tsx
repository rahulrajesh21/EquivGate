import { useEffect, useRef, useState } from 'react';
import { act } from '../api';
import type { ExtensionPanelProps } from '../extensions';
import { RenderFailure } from '../RenderFailure';
import { BADGES, badgeOf, type Badge } from './extension';
import type { Check, CheckSummary, Ruling } from './check';
import { judged, Overview, Tests, type ReportTab } from './CheckReport';
import { Coverage } from './Coverage';
import { Mark, Problem } from './parts';
import { Tabs } from './Tabs';
import { useApps } from './TryApps';
import { ask, capital, duration, secondsOf, when, wordsOf } from './words';
import './checkPanel.css';

// EquivGate's report on a thread's folder, as a view of the side pane. It shows what EquivGate stored about a check
// and judges nothing itself. "Check again" goes through src/checks.rs, so the badge and the card follow.

const CHECKING = 'equivgate-checking';
/** The flag of the agent that writes a mapping (src/mapper.rs). */
const MAPPER = 'equivgate-mapper';
/** How often a running check is read again. */
const POLL_MS = 1_000;
/** How long to wait before trying again when EquivGate gave no answer. */
const RETRY_MS = 5_000;
/** By when a check the user asked for shows, as a badge or in the list. */
const STARTS_WITHIN_MS = 1_500;
/** `for_window` in src/checks.rs reads no more than this many checks of a folder. */
const KEPT = 20;

const badge = (flag: Badge['flag']) => BADGES.find((one) => one.flag === flag)!;

/** The badge that fits a stored check, by the rules of `flag_for` in src/checks.rs. */
function badgeFor({ status, verdict }: CheckSummary): Badge {
  if (status === 'RUNNING') return badge(CHECKING);
  if (status !== 'DONE') return badge('equivgate-not-checked');
  if (verdict === 'PASS') return badge('equivgate-pass');
  if (verdict === 'NEEDS_APPROVAL') return badge('equivgate-decide');
  return badge(verdict ? 'equivgate-bugs' : 'equivgate-not-checked');
}

const TONES: Record<Badge['flag'], string> = {
  'equivgate-checking': 'quiet',
  'equivgate-pass': 'good',
  'equivgate-decide': 'good',
  'equivgate-bugs': 'bad',
  'equivgate-not-checked': 'warn',
  'equivgate-functions-testing': 'quiet',
  'equivgate-functions-match': 'good',
  'equivgate-functions-differ': 'bad',
  'equivgate-functions-untested': 'warn',
};

/** What the verdict means, in a sentence. */
function meaning(check: Check): string {
  if (check.status === 'RUNNING') return 'EquivGate runs the old and the new code on the same cases.';
  const rules = check.result?.approved_rules?.join(', ');
  switch (check.status === 'DONE' && check.verdict) {
    case 'PASS':
      return rules
        ? `The new code follows ${rules} and otherwise behaves the same as the old code.`
        : 'The new code behaves the same as the old code.';
    case 'NEEDS_APPROVAL':
      return check.result?.rules?.every((rule) => check.rule_decisions?.[rule.id])
        ? 'EquivGate found no bugs. You decided the rule after this check, so check again to judge its cases.'
        : 'EquivGate found no bugs, but you must decide on a rule.';
    case 'BUGS':
      return rules
        ? `The new code does not do what the old code and ${rules} ask for.`
        : 'The new code behaves differently from the old code.';
    case 'CANNOT_RUN':
      return 'The new code did not run.';
    default:
      return 'This code could not be checked, so it was not judged.';
  }
}

/** Why the newest stored result may not be about the code as it is now; nothing when it is. */
function doubt(check: Check, flag: Badge['flag'] | undefined, working: boolean): string | undefined {
  if (check.status === 'RUNNING' || flag === CHECKING || flag === badgeFor(check).flag) return undefined;
  if (working) return 'The agent is working, so the code may have changed. EquivGate checks it again when the agent finishes.';
  if (!flag) return 'The code may have changed after this check. Check again to be sure.';
  if (flag === 'equivgate-not-checked')
    return 'EquivGate could not check the code as it is now. This result is from before.';
  return 'The badge is from another check of this folder. Check again to bring them together.';
}

/** How long the running check has taken, next to what is usual for this folder. */
function Progress({ check, checks }: { check: CheckSummary; checks: CheckSummary[] }) {
  const took = checks.filter((one) => one.status === 'DONE').flatMap((one) => secondsOf(one) ?? []);
  const usual = took.sort((a, b) => a - b)[Math.floor(took.length / 2)];
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const clock = setInterval(() => setNow(Date.now()), 1_000);
    return () => clearInterval(clock);
  }, []);
  const sofar = Math.max(0, (now - Date.parse(check.created_at)) / 1000);
  return (
    <>
      <div className="equivgate-progress" role="progressbar" aria-label="Checking" />
      <p className="equivgate-quiet">
        {duration(sofar)} so far{usual !== undefined && ` · usually about ${duration(usual)}`}
      </p>
    </>
  );
}

export function CheckPanel({ thread, visible }: ExtensionPanelProps) {
  // Another thread is another report: nothing of the last one may stay on the screen.
  const which = `${thread?.id} ${thread?.cwd}`;
  return (
    <RenderFailure part="EquivGate report" resetKey={which}>
      {thread?.flags?.includes(MAPPER) ? (
        <MappingNote thread={thread} />
      ) : (
        <FolderReport key={which} thread={thread} visible={visible} />
      )}
    </RenderFailure>
  );
}

/** The agent's folder is empty, so there is no check to report: only what its badge means. */
function MappingNote({ thread }: Pick<ExtensionPanelProps, 'thread'>) {
  const found = badgeOf(thread);
  return (
    <div className="equivgate-panel">
      <h2>{found?.label ?? 'No result yet'}</h2>
      <p>{found ? `${found.tooltip}.` : 'EquivGate tests the functions when this agent has sent its mapping.'}</p>
      <p className="equivgate-quiet">
        The command that started this agent shows the result of each function. The agent never sees it.
      </p>
    </div>
  );
}

function FolderReport({ thread, visible }: ExtensionPanelProps) {
  const folder = thread?.cwd;
  const flag = badgeOf(thread)?.flag;
  const working = Boolean(thread?.activeTurn);
  const [checks, setChecks] = useState<CheckSummary[]>();
  const [check, setCheck] = useState<Check>();
  /** An earlier check the user opened; otherwise the newest is shown. */
  const [chosen, setChosen] = useState<string>();
  const [tab, setTab] = useState<ReportTab>('overview');
  const [unreachable, setUnreachable] = useState<string>();
  const [refused, setRefused] = useState<string>();
  const [deciding, setDeciding] = useState(false);
  const [asked, setAsked] = useState(0);
  /** The newest check when the user last asked for another: if it still is afterwards, none was made. */
  const before = useRef<{ newest?: string; at: number }>(undefined);
  const panel = useRef<HTMLDivElement>(null);
  const [apps, setApps] = useApps(check?.result ? check.check_id : undefined, visible);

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
        else if (before.current && flag !== CHECKING && Date.now() - before.current.at >= STARTS_WITHIN_MS) {
          if (before.current.newest === found[0]?.check_id && !working)
            setRefused(
              'EquivGate started no check here. The project needs the file .github/equivgate.json on its main branch, ' +
                'and only the thread that leads the work is checked, once its team is done.',
            );
          before.current = undefined;
        }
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
  }, [visible, folder, chosen, flag, working, asked]);

  if (!thread || !folder)
    return (
      <div className="equivgate-panel">
        <div className="equivgate-empty">Open a thread to see its check.</div>
      </div>
    );

  const newest = checks?.[0];
  const running = flag === CHECKING || newest?.status === 'RUNNING';
  const older = check !== undefined && check.check_id !== newest?.check_id;
  const doubtful = check && !older && doubt(check, flag, working);
  const look = check && badgeFor(check);

  const ran = check && judged(check);
  const tabs: { id: ReportTab; label: string }[] = [
    { id: 'overview', label: 'Overview' },
    ...(ran ? ([{ id: 'coverage', label: 'Coverage' }, { id: 'tests', label: 'Tests' }] as const) : []),
    ...(checks && checks.length > 1 ? ([{ id: 'history', label: 'History' }] as const) : []),
  ];
  // A tab the check on the screen does not have is kept in mind: the next one may have it again.
  const active = tabs.some((one) => one.id === tab) ? tab : 'overview';

  const show = (next: ReportTab) => {
    setTab(next);
    if (panel.current) panel.current.scrollTop = 0;
  };
  /** Undefined for the newest. */
  const open = (id?: string) => {
    setChosen(id);
    setTab('overview');
    if (panel.current) panel.current.scrollTop = 0;
  };
  const checkAgain = async () => {
    setRefused(undefined);
    try {
      await act({ action: 'set_flag', id: thread.id, flag: CHECKING, enabled: true });
      before.current = { newest: newest?.check_id, at: Date.now() };
      setChosen(undefined);
      setTimeout(() => setAsked((count) => count + 1), STARTS_WITHIN_MS);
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

  const took = check && secondsOf(check);
  return (
    <div className="equivgate-panel" ref={panel}>
      {check && look && (
        <header className={`equivgate-${TONES[look.flag]}`}>
          <Mark of={look} size={20} />
          <div>
            <div role="status">
              <h2>{look.label}</h2>
              <p>{meaning(check)}</p>
            </div>
            {check.status === 'RUNNING' ? (
              <Progress check={check} checks={checks ?? []} />
            ) : (
              <p className="equivgate-quiet">
                {capital(when(check.finished_at ?? check.created_at))}
                {took !== undefined && ` · took ${duration(took)}`}
              </p>
            )}
          </div>
          {!older && check.status !== 'RUNNING' && (
            <button
              type="button"
              disabled={running || deciding || working || !!unreachable}
              title={
                working
                  ? 'The agent is working. EquivGate checks the code when it finishes.'
                  : 'Checks the code as it is now, with new hidden cases'
              }
              onClick={() => void checkAgain()}
            >
              {running ? 'Checking…' : 'Check again'}
            </button>
          )}
        </header>
      )}
      {older && (
        <div className="equivgate-doubt equivgate-bar">
          <span>This is an earlier check, not the newest one.</span>
          <button type="button" onClick={() => open()}>
            Show the newest
          </button>
        </div>
      )}
      {unreachable && (
        <Problem text={unreachable}>
          {unreachable.startsWith('EquivGate is not reachable')
            ? 'EquivGate is not running on this Mac, so there is no newer result to show. Trying again every few seconds.'
            : 'EquivGate could not answer. Trying again every few seconds.'}
        </Problem>
      )}
      {refused && <Problem text={refused} />}
      {doubtful && <p className="equivgate-doubt">{doubtful}</p>}
      {check && (
        <Tabs tabs={tabs} active={active} change={show}>
          {active === 'overview' && (
            <Overview
              check={check}
              apps={older ? undefined : apps}
              setApps={setApps}
              open={show}
              deciding={deciding}
              decide={older || running || working || unreachable ? undefined : (rule, said) => void decide(rule, said)}
            />
          )}
          {active === 'coverage' && ran && <Coverage key={check.check_id} result={ran} />}
          {active === 'tests' && ran && <Tests key={check.check_id} check={check} result={ran} hasApp={!!apps?.available} />}
          {active === 'history' && <History checks={checks ?? []} current={check.check_id} open={open} />}
        </Tabs>
      )}
      {!check && !unreachable && (
        <div className="equivgate-empty">
          {checks ? (
            <>
              <strong>No check yet</strong>
              <p>EquivGate checks this folder when an agent finishes work in it.</p>
              <button type="button" disabled={running || working} onClick={() => void checkAgain()}>
                {running ? 'Checking…' : 'Check now'}
              </button>
            </>
          ) : (
            'Loading…'
          )}
        </div>
      )}
    </div>
  );
}

function History({ checks, current, open }: { checks: CheckSummary[]; current: string; open: (id?: string) => void }) {
  return (
    <section>
      <h3>{checks.length < KEPT ? 'Checks of this folder' : `The last ${KEPT} checks of this folder`}</h3>
      <ul className="equivgate-history">
        {checks.map((one, at) => {
          const its = badgeFor(one);
          const took = secondsOf(one);
          return (
            <li key={one.check_id}>
              <button type="button" aria-current={one.check_id === current} onClick={() => open(at ? one.check_id : undefined)}>
                <Mark of={its} />
                <span>{its.label}</span>
                {took !== undefined && <small>{duration(took)}</small>}
                <time dateTime={one.created_at}>{capital(when(one.created_at))}</time>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
