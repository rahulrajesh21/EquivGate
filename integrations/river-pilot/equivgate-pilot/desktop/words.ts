import { invoke } from '@tauri-apps/api/core';
import type { CheckSummary } from './check';

// How the report asks EquivGate, and how it says times and problems.

/** One of the calls `for_window` in src/checks.rs allows. */
export const ask = <T>(method: string, params: object) => invoke<T>('extension_call', { method, params });

/** `Gate::call` in src/checks.rs puts the status before EquivGate's own words. */
export const wordsOf = (error: unknown) =>
  (error instanceof Error ? error.message : String(error)).replace(/^EquivGate refused \([^)]*\): /, '');

const daysAgo = (at: Date) => {
  const midnight = (of: Date) => new Date(of.getFullYear(), of.getMonth(), of.getDate()).getTime();
  return Math.round((midnight(new Date()) - midnight(at)) / 86_400_000);
};

export function when(at: string): string {
  const date = new Date(at);
  const time = date.toLocaleTimeString(undefined, { timeStyle: 'short' });
  const days = daysAgo(date);
  if (days === 0) return `today at ${time}`;
  if (days === 1) return `yesterday at ${time}`;
  return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

export const many = (count: number, one: string) => `${count.toLocaleString()} ${one}${count === 1 ? '' : 's'}`;

/** Never 100% or 0% unless it is all or nothing. */
export function percent({ ran, total }: { ran: number; total: number }): string {
  if (!total) return '–';
  const exact = (100 * ran) / total;
  return `${ran === 0 || ran === total ? exact : Math.min(99, Math.max(1, Math.round(exact)))}%`;
}

export const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1);

/** How long a finished check took, from its start to its result. */
export function secondsOf({ created_at, finished_at }: CheckSummary): number | undefined {
  if (!finished_at) return undefined;
  const seconds = (Date.parse(finished_at) - Date.parse(created_at)) / 1000;
  return Number.isFinite(seconds) && seconds >= 0 ? seconds : undefined;
}

export function duration(seconds: number): string {
  const whole = Math.max(1, Math.round(seconds));
  return whole < 60 ? `${whole} s` : `${Math.floor(whole / 60)} min ${whole % 60} s`;
}

/** What went wrong in one line. Of a Python traceback that is its last line, after the sentence it may come with. */
export function gist(problem: string): string {
  const lines = problem.split('\n').filter((line) => line.trim());
  const traced = lines.findIndex((line) => /^\s*(Traceback \(|File ".*", line \d)/.test(line));
  const said = lines[0]?.trim() ?? '';
  if (traced < 0) return said;
  const error = lines.at(-1)!.trim();
  return traced > 0 && /^\w.*:$/.test(said) ? `${said} ${error}` : error; // EquivGate may have cut the start off
}
