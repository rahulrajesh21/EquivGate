import type { ExtensionPanel } from '../extensions';
import { CheckPanel } from './CheckPanel';

// What only the window loads (extension.ts is also read by its workers). River Pilot looks for this file name.
export const registeredPalettes = [] as const;

export const registeredPanel: ExtensionPanel = {
  label: 'EquivGate',
  path: 'M10 3a7 7 0 1 0 0 14a7 7 0 1 0 0-14 M6.8 10.2l2.2 2.2 4.2-4.6',
  Component: CheckPanel,
};
