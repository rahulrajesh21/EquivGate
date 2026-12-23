// @vitest-environment jsdom
import { invoke } from '@tauri-apps/api/core';
import { act as settle } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act } from '../src/api';
import { OpenBrowserTab } from '../src/hooks';
import { openLink } from '../src/openLink';
import { CheckPanel } from '../src/equivgate/CheckPanel';
import type { Apps, Check, Counts } from '../src/equivgate/check';
import { duration, gist, when } from '../src/equivgate/words';
import type { Thread } from '../src/types';

vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }));
vi.mock('../src/api', () => ({ act: vi.fn() }));
vi.mock('../src/openLink', () => ({ openLink: vi.fn() }));

const counts = (cases: number, bugs = 0, held = 0): Counts => ({
  cases,
  matched: cases - bugs - held,
  bugs,
  database_row_differences: 0,
  held_for_rules: held,
});

function made(id: string, change: Partial<Check> = {}, result: Partial<Check['result'] & object> = {}): Check {
  return {
    check_id: id,
    created_at: '2026-12-22T10:00:00+00:00',
    finished_at: '2026-12-22T10:00:09+00:00',
    folder: '/work/app',
    status: 'DONE',
    verdict: 'PASS',
    error: null,
    result: {
      code_sha256: '5134f0bbaa4f9f69810f5164e720641996a331eab18376bb2acf26b43997273c',
      entry: 'modern/entrypoint.py:run',
      files: ['modern/entrypoint.py'],
      left_out: {},
      unchanged_legacy_files: [],
      training: { ...counts(36), legacy_code_run_percent: 97 },
      hidden: counts(64),
      differences: [],
      error: null,
      verdict: 'PASS',
      ...result,
    },
    ...change,
  };
}

const thread = (id: string, flag?: string, cwd = '/work/app', activeTurn = false) =>
  ({ id, title: id, cwd, activeTurn, flags: flag ? [flag] : [] }) as unknown as Thread;

let host: HTMLElement;
let root: Root;
/** What EquivGate answers: checks by folder, newest first; or an error. */
let stored: Record<string, Check[]> | Error;
/** What EquivGate answers about the folder's web app, by method. */
let apps: Record<string, Apps | string>;
const asked: { method: string; params: Record<string, string> }[] = [];

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.useFakeTimers();
  asked.length = 0;
  apps = { apps: { available: false, running: null } };
  vi.mocked(act).mockReset().mockResolvedValue({});
  vi.mocked(invoke).mockImplementation((command, given) => {
    expect(command).toBe('extension_call');
    const { method, params } = given as (typeof asked)[number];
    asked.push({ method, params });
    if (stored instanceof Error) return Promise.reject(stored);
    if (method in apps) return typeof apps[method] === 'string' ? Promise.reject(apps[method]) : Promise.resolve(apps[method]);
    if (method === 'checks') return Promise.resolve({ checks: stored[params.folder] ?? [] });
    return Promise.resolve(Object.values(stored).flat().find((one) => one.check_id === params.check));
  });
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
});
afterEach(async () => {
  await settle(async () => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const draw = (of?: Thread, visible = true) =>
  settle(async () => root.render(<CheckPanel thread={of} visible={visible} />));
const wait = (ms: number) => settle(() => vi.advanceTimersByTimeAsync(ms));
const text = () => host.textContent ?? '';
const button = (name: string) => [...host.querySelectorAll('button')].find((one) => one.textContent?.includes(name));
const press = (name: string) => settle(async () => button(name)!.click());

it('shows the newest check of the folder with its numbers, and stops asking once it is finished', async () => {
  stored = { '/work/app': [made('check-2'), made('check-1', { verdict: 'BUGS' })] };
  await draw(thread('t', 'equivgate-pass'));
  expect(text()).toContain('The new code behaves the same as the old code');
  expect([...host.querySelectorAll('tbody tr')].map((row) => row.textContent)).toEqual([
    'Results of the code36 of 36 the same64 of 64 the same',
    'Database rowsAll the sameAll the same',
  ]);
  const reads = asked.length;
  await wait(10_000);
  expect(asked).toHaveLength(reads);
});

it('starts both web apps on the first click and opens the one that was clicked', async () => {
  stored = { '/work/app': [made('check-1')] };
  const running = { legacy: 'http://127.0.0.1:5001', modernized: 'http://127.0.0.1:5002', code_sha256: 'a' };
  apps = {
    apps: { available: true, running: null },
    start_apps: 'EquivGate refused (409 Conflict): The modernized app did not start',
    stop_apps: { available: true, running: null },
  };
  const tab = vi.fn();
  await settle(async () =>
    root.render(
      <OpenBrowserTab value={tab}>
        <CheckPanel thread={thread('t', 'equivgate-pass')} visible />
      </OpenBrowserTab>,
    ),
  );
  const links = () => [...host.querySelectorAll<HTMLButtonElement>('.equivgate-apps button')];
  const under = () => links().map((one) => one.querySelector('.equivgate-quiet')?.textContent);
  expect(asked.some((one) => one.method === 'start_apps')).toBe(false);
  await settle(async () => links()[1].click());
  expect(host.querySelector('[role="alert"]')?.textContent).toBe('The modernized app did not start');
  expect(openLink).not.toHaveBeenCalled();

  apps.start_apps = { available: true, running };
  await settle(async () => links()[1].click());
  expect(openLink).toHaveBeenLastCalledWith(running.modernized, { openBrowserTab: tab });
  expect(host.querySelector('[role="alert"]')).toBeNull();
  expect(under()).toEqual(['127.0.0.1:5001', '127.0.0.1:5002']);
  await settle(async () => links()[0].click());
  expect(openLink).toHaveBeenLastCalledWith(running.legacy, { openBrowserTab: tab });
  await press('Stop both');
  expect(under()).toEqual(['Start and open', 'Start and open']);
});

it('offers no web app where the project has none', async () => {
  stored = { '/work/app': [made('check-1')] };
  await draw(thread('t', 'equivgate-pass'));
  expect(text()).toContain('behaves the same');
  expect(text()).not.toContain('Try both apps');
  expect(text()).not.toContain('Not compared');
});

it('asks nothing while it is out of sight', async () => {
  stored = { '/work/app': [made('check-1')] };
  await draw(thread('t', 'equivgate-pass'), false);
  await wait(5_000);
  expect(asked).toEqual([]);
});

it('follows a running check to its end', async () => {
  stored = { '/work/app': [made('check-1', { status: 'RUNNING', verdict: null, result: null, finished_at: null })] };
  await draw(thread('t', 'equivgate-checking'));
  expect(host.querySelector('h2')?.textContent).toBe('Checking…');
  expect(host.querySelector('[role="progressbar"]')).not.toBeNull();
  expect(button('Check again')).toBeUndefined();
  stored = { '/work/app': [made('check-1')] };
  await wait(1_100);
  expect(host.querySelector('h2')?.textContent).toBe('Passed');
  expect(button('Checking…')?.disabled).toBe(true); // until the badge follows
  await draw(thread('t', 'equivgate-pass'));
  expect(button('Check again')?.disabled).toBe(false);
});

it('never shows one thread the report of another', async () => {
  stored = { '/work/app': [made('check-1')] };
  await draw(thread('t', 'equivgate-pass'));
  await draw(thread('u', undefined, '/work/other'));
  expect(text()).not.toContain('behaves the same');
  expect(text()).toContain('No check yet');
});

it('shows what differs in the engine, the server and the page', async () => {
  const part = (cases: number, different = 0) => ({ cases, different, same: cases - different });
  stored = {
    '/work/app': [
      made('check-1', { verdict: 'BUGS' }, {
        verdict: 'BUGS',
        training: { ...counts(36, 1), legacy_code_run_percent: null },
        differences: [{ case_id: 'case-7', case: { n: 1 }, expected: { total: 5, tax: 1 }, actual: { total: 6, tax: 1 } }],
        web: {
          server: 'modern/server.py',
          requests: { training: part(49, 2), hidden: part(80) },
          page: { training: part(5, 1), hidden: part(0) },
          differences: [{ part: 'server', where: 'GET /x', sent: null, what: 'status', old: 404, new: 500 }],
          error: null,
        },
      }),
    ],
  };
  await draw(thread('t', 'equivgate-bugs'));
  expect(host.querySelector('h2')?.textContent).toBe('Not passed');
  expect(text()).toContain('behaves differently');
  expect(text()).toContain('47 of 49 the same2 differ');
  expect(text()).toContain('4 of 5 the same1 differs');
  expect(text()).toContain('Not reached');
  const [server, engine] = [...host.querySelectorAll('.equivgate-cards > li')].map((one) => one.textContent);
  expect(engine).toContain('case-7totalOld5New6');
  expect(engine).not.toContain('tax');
  expect(server).toContain('GET /xserver: statusOld404New500');
});

it('shows the replay of real use by counts and places, without values', async () => {
  const replay = { name: 'monday', actions: 8, held_for_rules: 0, error: null };
  const good = { ...replay, same: 8, different: 0, database_row_differences: 0, first: [] };
  stored = { '/work/app': [made('check-1', {}, { recorded: [good] })] };
  await draw(thread('t', 'equivgate-pass'));
  expect(text()).toContain('monday8 of 8 the same');
  const bad = { ...replay, same: 6, different: 2, database_row_differences: 1, first: [{ action: 3, part: 'result', what: 'total' }] };
  stored = { '/work/app': [made('check-2', { verdict: 'BUGS' }, { verdict: 'BUGS', recorded: [bad] })] };
  await draw(thread('u', 'equivgate-bugs'));
  expect(text()).toContain('6 of 8 the same2 differ');
  expect(text()).toContain('Database rows: 1 differs');
  expect(text()).toContain('Action 3: result, total');
  expect(text()).toContain('only plain numbers that differ are shown');
  expect(text()).not.toContain('Functions that ran');
  const line = { function: 'update_profile', file: 'app.py', calls: ['get_name', 'get_age'], more: 2 };
  const traced = { action: 3, part: 'server', what: 'answer', asked: 'POST /profile/…', numbers: [['0.5', '3.5'] as [string, string]], ran: { new: [line], old: [] } };
  stored = { '/work/app': [made('check-3', { verdict: 'BUGS' }, { verdict: 'BUGS', recorded: [{ ...bad, first: [traced] }] })] };
  await draw(thread('v', 'equivgate-bugs'));
  expect(text()).toContain('Action 3: server, answer POST /profile/…');
  expect(text()).toContain('Old 0.5, new 3.5');
  expect(text()).toContain('update_profile app.py → get_name, get_age and 2 more');
  expect(text()).not.toContain('Only hidden cases showed the difference');
});

it('shows values of another type that read the same, and never a difference without them', async () => {
  const row = { table: 'notes', primary_key: 'n1', expected: { pins: 1, title: 'a' }, actual: { pins: '1', title: 'a' } };
  stored = { '/work/app': [made('check-1', { verdict: 'BUGS' }, { verdict: 'BUGS', differences: [row] })] };
  await draw(thread('t', 'equivgate-bugs'));
  expect(host.querySelector('.equivgate-cards > li')?.textContent).toBe('notes, row n1pinsOld1New"1"');
});

it('never calls an unfinished, unknown or failed check a pass', async () => {
  for (const change of [
    { status: 'NOT_CHECKED', verdict: 'PASS', result: null, error: 'no Chrome here' },
    { status: 'DONE', verdict: null, result: null },
  ] as Partial<Check>[]) {
    stored = { '/work/app': [made('check-1', change)] };
    await draw(thread(String(change.status), 'equivgate-not-checked'));
    expect(host.querySelector('h2')?.textContent).toBe('Not checked');
    expect(text()).toContain('was not judged');
  }
  stored = new Error('EquivGate is not reachable: refused');
  await draw(thread('v', 'equivgate-pass'));
  expect(host.querySelector('[role="alert"]')?.textContent).toContain('EquivGate is not running on this Mac');
  expect(text()).not.toContain('behaves the same');
  stored = { '/work/app': [made('check-1')] };
  await wait(5_100);
  expect(text()).toContain('behaves the same');
  expect(host.querySelector('[role="alert"]')).toBeNull();
});

it('warns when the newest result is not about the code as it is now', async () => {
  stored = { '/work/app': [made('check-1')] };
  const warning = async (flag?: string) => {
    await draw(thread(`t-${flag}`, flag));
    expect(text()).toContain('behaves the same');
    return host.querySelector('.equivgate-doubt')?.textContent;
  };
  expect(await warning('equivgate-pass')).toBeUndefined();
  expect(await warning()).toContain('may have changed after this check');
  expect(await warning('equivgate-not-checked')).toContain('could not check the code as it is now');
  expect(await warning('equivgate-bugs')).toContain('another check');
});

it('asks the background program for a new check, and says when it refuses', async () => {
  stored = { '/work/app': [made('check-2'), made('check-1', { verdict: 'BUGS' })] };
  await draw(thread('t', 'equivgate-pass'));
  host.querySelector('.equivgate-panel')!.scrollTop = 500;
  await press('Not passed');
  expect(text()).toContain('This is an earlier check');
  expect(host.querySelector('.equivgate-panel')!.scrollTop).toBe(0);
  expect(button('Check again')).toBeUndefined();
  await press('Show the newest');
  expect(text()).not.toContain('This is an earlier check');
  vi.mocked(act).mockRejectedValueOnce('EquivGate refused (409 Conflict): Wait for the current turn.');
  await press('Check again');
  expect(host.querySelector('[role="alert"]')?.textContent).toBe('Wait for the current turn.');
  await press('Check again');
  expect(act).toHaveBeenLastCalledWith({ action: 'set_flag', id: 't', flag: 'equivgate-checking', enabled: true });
  expect(host.querySelector('[role="alert"]')).toBeNull();
});

it('offers a check after a turn the user stopped, but not while the agent works', async () => {
  stored = { '/work/app': [made('check-1')] };
  await draw(thread('t', undefined, '/work/app', true));
  expect(button('Check again')?.disabled).toBe(true);
  expect(text()).toContain('The agent is working');
  await draw(thread('t'));
  expect(button('Check again')?.disabled).toBe(false);
});

it('says so when the check the user asked for was not made', async () => {
  stored = { '/work/app': [made('check-1')] };
  await draw(thread('t'));
  await press('Check again');
  expect(text()).not.toContain('started no check');
  await wait(1_600);
  expect(text()).toContain('EquivGate started no check here');
  await press('Check again');
  stored = { '/work/app': [made('check-2'), made('check-1')] };
  await wait(1_600);
  expect(text()).not.toContain('started no check');
});

it('can start the first check of a folder', async () => {
  stored = {};
  await draw(thread('t'));
  await press('Check now');
  expect(act).toHaveBeenLastCalledWith({ action: 'set_flag', id: 't', flag: 'equivgate-checking', enabled: true });
  await wait(1_600);
  expect(text()).toContain('EquivGate started no check here');
  stored = { '/work/app': [made('check-1')] };
  await draw(thread('t', 'equivgate-pass'));
  expect(host.querySelector('h2')?.textContent).toBe('Passed');
});

it('says what was not compared', async () => {
  stored = { '/work/app': [made('check-2'), made('check-1', { created_at: '2026-12-20T10:00:00+00:00' })] };
  apps = { apps: { available: true, running: null } };
  const lastRow = () => [...host.querySelectorAll('tbody tr')].at(-1)?.textContent;
  await draw(thread('t', 'equivgate-pass'));
  expect(lastRow()).toBe('Web server and pageNot compared');
  await settle(async () => host.querySelectorAll<HTMLElement>('.equivgate-history button')[1].click());
  expect(text()).toContain('This is an earlier check');
  expect(lastRow()).toBe('Web server and pageNot compared');
  expect(text()).not.toContain('Try both apps'); // they run the code as it is now
});

it('shows five checks of a long list until the user asks for all', async () => {
  stored = { '/work/app': Array.from({ length: 12 }, (_, at) => made(`check-${at}`)) };
  await draw(thread('t', 'equivgate-pass'));
  const listed = () => host.querySelectorAll('.equivgate-history li').length;
  expect(listed()).toBe(5);
  await press('Show all 12');
  expect(listed()).toBe(12);
  await press('Show fewer');
  expect(listed()).toBe(5);
});

it('keeps the window alive when a result cannot be drawn', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  stored = { '/work/app': [made('check-1', {}, { files: undefined })] };
  await draw(thread('t', 'equivgate-pass'));
  expect(text()).toContain('The EquivGate report stopped working.');
  stored = { '/work/other': [made('check-2')] };
  await draw(thread('u', 'equivgate-pass', '/work/other'));
  expect(host.querySelector('h2')?.textContent).toBe('Passed');
});

it('says a problem in one line and a time in words', () => {
  expect(gist('no Chrome here')).toBe('no Chrome here');
  const trace = 'Traceback (most recent call last):\n  File "a.py", line 3, in <module>\nImportError: no x\n';
  expect(gist(trace)).toBe('ImportError: no x');
  expect(gist(`The modernized app did not start:\n${trace}`)).toBe('The modernized app did not start: ImportError: no x');
  expect(gist('…  File "a.py", line 3\n    x()\n  File "b.py", line 1\nKeyError: 1')).toBe('KeyError: 1');
  expect([0.2, 59.4, 59.7, 119.7, 125].map(duration)).toEqual(['1 s', '59 s', '1 min 0 s', '2 min 0 s', '2 min 5 s']);
  vi.setSystemTime(new Date(2026, 11, 22, 0, 5));
  expect(when(new Date(2026, 11, 22, 0, 1).toISOString())).toMatch(/^today at /);
  expect(when(new Date(2026, 11, 21, 23, 59).toISOString())).toMatch(/^yesterday at /);
  expect(when(new Date(2026, 11, 20, 23, 59).toISOString())).toContain('2026');
});

it('lets the user open the question about a rule, only on the newest check', async () => {
  const rule = { id: 'R1', title: 'Round up', text: 'Round up.', source: 'law' };
  const held: Partial<Check['result'] & object> = { verdict: 'NEEDS_APPROVAL', rules: [rule], hidden: counts(64, 0, 3) };
  stored = {
    '/work/app': [made('check-2', { verdict: 'NEEDS_APPROVAL' }, held), made('check-1', { verdict: 'NEEDS_APPROVAL', created_at: '2026-12-21T10:00:00+00:00' }, held)],
  };
  await draw(thread('t', 'equivgate-decide'));
  await press('Approve…');
  expect(asked).toContainEqual({ method: 'rule', params: { check: 'check-2', rule: 'R1', decision: 'APPROVED' } });
  expect(act).toHaveBeenCalledOnce();
  await settle(async () => host.querySelectorAll<HTMLButtonElement>('.equivgate-history button')[1].click());
  expect(text()).toContain('This is an earlier check');
  expect(button('Approve…')).toBeUndefined();
});

it('does not ask again for a rule that was decided after the check', async () => {
  const rule = { id: 'R1', title: 'Round up', text: 'Round up.', source: 'law' };
  const said = { decision: 'APPROVED', by: 'sam', reason: 'Legal agreed', at: '2026-12-22T11:00:00+00:00' } as const;
  stored = {
    '/work/app': [
      made('check-1', { verdict: 'NEEDS_APPROVAL', rule_decisions: { R1: said } }, { verdict: 'NEEDS_APPROVAL', rules: [rule] }),
    ],
  };
  await draw(thread('t', 'equivgate-decide'));
  expect(text()).toContain('You decided the rule after this check');
  expect(text()).toContain('Reason: “Legal agreed”');
  await press('Reject it instead…');
  expect(asked).toContainEqual({ method: 'rule', params: { check: 'check-1', rule: 'R1', decision: 'REJECTED' } });
});
