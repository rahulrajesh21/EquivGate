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

const thread = (id: string, flag?: string, cwd = '/work/app') =>
  ({ id, title: id, cwd, flags: flag ? [flag] : [] }) as unknown as Thread;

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
  expect([...host.querySelectorAll('tbody tr')].map((row) => row.textContent)).toEqual(['Given3636000', 'Hidden6464000']);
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
  const links = () => [...host.querySelectorAll<HTMLButtonElement>('.equivgate-link')];
  expect(asked.some((one) => one.method === 'start_apps')).toBe(false);
  await settle(async () => links()[1].click());
  expect(host.querySelector('[role="alert"]')?.textContent).toBe('The modernized app did not start');
  expect(openLink).not.toHaveBeenCalled();

  apps.start_apps = { available: true, running };
  await settle(async () => links()[1].click());
  expect(openLink).toHaveBeenLastCalledWith(running.modernized, { openBrowserTab: tab });
  expect(host.querySelector('[role="alert"]')).toBeNull();
  expect(links().map((one) => one.textContent)).toEqual([running.legacy, running.modernized]);
  await settle(async () => links()[0].click());
  expect(openLink).toHaveBeenLastCalledWith(running.legacy, { openBrowserTab: tab });
  await press('Stop both');
  expect(links().map((one) => one.textContent)).toEqual(['Open', 'Open']);
});

it('offers no web app where the project has none', async () => {
  stored = { '/work/app': [made('check-1')] };
  await draw(thread('t', 'equivgate-pass'));
  expect(text()).toContain('behaves the same');
  expect(text()).not.toContain('Try both apps');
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
  expect(button('Checking…')?.disabled).toBe(true);
  stored = { '/work/app': [made('check-1')] };
  await wait(1_100);
  expect(host.querySelector('h2')?.textContent).toContain('behaves the same');
});

it('never shows one thread the report of another', async () => {
  stored = { '/work/app': [made('check-1')] };
  await draw(thread('t', 'equivgate-pass'));
  await draw(thread('u', undefined, '/work/other'));
  expect(text()).not.toContain('behaves the same');
  expect(text()).toContain('has not checked this folder yet');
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
  expect(host.querySelector('h2')?.textContent).toContain('behaves differently');
  expect(text()).toContain('47 of 49');
  expect(text()).toContain('4 of 5');
  const [engine, server] = [...host.querySelectorAll('.equivgate-list > li')].map((one) => one.textContent);
  expect(engine).toContain('case-7totalOld5New6');
  expect(engine).not.toContain('tax');
  expect(server).toContain('GET /xserver: statusOld404New500');
});

it('never calls an unfinished, unknown or failed check a pass', async () => {
  for (const change of [
    { status: 'NOT_CHECKED', verdict: 'PASS', result: null, error: 'no Chrome here' },
    { status: 'DONE', verdict: null, result: null },
  ] as Partial<Check>[]) {
    stored = { '/work/app': [made('check-1', change)] };
    await draw(thread(String(change.status), 'equivgate-not-checked'));
    expect(host.querySelector('h2')?.textContent).toBe('This code could not be checked');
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
  expect(await warning()).toContain('may have changed the code');
  expect(await warning('equivgate-not-checked')).toContain('could not check the code as it is now');
  expect(await warning('equivgate-bugs')).toContain('another check');
});

it('asks the background program for a new check, and says when it refuses', async () => {
  stored = { '/work/app': [made('check-2'), made('check-1', { verdict: 'BUGS' })] };
  await draw(thread('t', 'equivgate-pass'));
  await press('Not passed');
  expect(text()).toContain('an earlier check');
  vi.mocked(act).mockRejectedValueOnce('EquivGate refused (409 Conflict): Wait for the current turn.');
  await press('Check again');
  expect(host.querySelector('[role="alert"]')?.textContent).toBe('Wait for the current turn.');
  await press('Check again');
  expect(act).toHaveBeenLastCalledWith({ action: 'set_flag', id: 't', flag: 'equivgate-checking', enabled: true });
  expect(text()).not.toContain('an earlier check');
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
  expect(text()).toContain('an earlier check');
  expect(button('Approve…')).toBeUndefined();
});
