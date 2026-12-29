import type { ExtensionThreadBadge, FrontendExtension, ThreadBadgeInput } from '../extensions';

// The window's half of src/checks.rs: draws the flag EquivGate's check left on a thread. A click opens the report
// (CheckPanel.tsx). build-app.sh copies this folder into the window's source as src/equivgate.

const CIRCLE = 'M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1Zm0 1.5a5.5 5.5 0 1 1 0 11 5.5 5.5 0 0 1 0-11Z';
/** For single functions, so that they are not taken for a check of the app. */
const SQUARE = 'M2 2h12v12H2ZM3.5 3.5v9h9v-9Z';
const TICK = 'm4.7 8.2 1-1 1.6 1.6 3-3.2 1 1-4 4.2Z';

export const BADGES = [
  {
    flag: 'equivgate-checking',
    label: 'Checking…',
    tooltip: 'EquivGate is comparing this code with the legacy code',
    color: 'var(--muted)',
    paths: [CIRCLE, 'M7.3 4.5h1.4v3.2l2.2 1.3-.7 1.2-2.9-1.7Z'],
  },
  {
    flag: 'equivgate-pass',
    label: 'Passed',
    tooltip: 'EquivGate: when the agent finished, this code did what the legacy code and your approved rules ask for',
    color: 'var(--success)',
    paths: [CIRCLE, TICK],
  },
  {
    flag: 'equivgate-decide',
    label: 'No bugs, rule to decide',
    tooltip: 'EquivGate: no bugs found, but you must approve or reject a rule',
    color: 'var(--success)',
    paths: [CIRCLE, 'M7.2 4.2h1.6v4.6H7.2ZM7.2 10h1.6v1.6H7.2Z'],
  },
  {
    flag: 'equivgate-bugs',
    label: 'Not passed',
    tooltip: 'EquivGate: this code crashes, or does not do what the legacy code and your approved rules ask for',
    color: 'var(--error)',
    paths: [CIRCLE, 'm5.8 4.8 2.2 2.2 2.2-2.2 1 1L9 8l2.2 2.2-1 1L8 9l-2.2 2.2-1-1L7 8 4.8 5.8Z'],
  },
  {
    flag: 'equivgate-not-checked',
    label: 'Not checked',
    tooltip: 'EquivGate could not check this code, so it was not judged',
    color: 'var(--warning)',
    paths: [CIRCLE, 'M4.8 7.2h6.4v1.6H4.8Z'],
  },
  // On the thread of the agent that writes the mapping (src/mapper.rs).
  {
    flag: 'equivgate-functions-testing',
    label: 'Testing functions…',
    tooltip: 'EquivGate is testing single functions with the mapping of this agent',
    color: 'var(--muted)',
    paths: [SQUARE, 'M7.3 4.5h1.4v3.2l2.2 1.3-.7 1.2-2.9-1.7Z'],
  },
  {
    flag: 'equivgate-functions-match',
    label: 'Functions match',
    tooltip: 'EquivGate: every function it could test answers as the old one did. Only a check of the whole app can pass it',
    color: 'var(--success)',
    paths: [SQUARE, TICK],
  },
  {
    flag: 'equivgate-functions-differ',
    label: 'Functions differ',
    tooltip: 'EquivGate: a new function does not answer as the old one did, or the mapping is wrong',
    color: 'var(--error)',
    paths: [SQUARE, 'm5.8 4.8 2.2 2.2 2.2-2.2 1 1L9 8l2.2 2.2-1 1L8 9l-2.2 2.2-1-1L7 8 4.8 5.8Z'],
  },
  {
    flag: 'equivgate-functions-untested',
    label: 'Functions not tested',
    tooltip: 'EquivGate could not test the functions: no mapping fits, the new code did not run, or there is no result',
    color: 'var(--warning)',
    paths: [SQUARE, 'M4.8 7.2h6.4v1.6H4.8Z'],
  },
] as const;

export type Badge = (typeof BADGES)[number];

export function badgeOf(thread: Pick<ThreadBadgeInput, 'flags'> | undefined): Badge | undefined {
  return BADGES.find(({ flag }) => thread?.flags?.includes(flag));
}

function threadBadges(thread: ThreadBadgeInput): readonly ExtensionThreadBadge[] {
  const badge = badgeOf(thread);
  if (!badge) return [];
  return [
    {
      id: badge.flag,
      label: badge.label,
      tooltip: badge.tooltip,
      color: badge.color,
      icon: { viewBox: '0 0 16 16', paths: badge.paths },
      opensPanel: true,
    },
  ];
}

export const registeredExtensions: readonly FrontendExtension[] = [
  { id: 'equivgate-checks', label: 'EquivGate checks', badge: 'EquivGate', urlScheme: 'equivgate-pilot', threadBadges },
];
