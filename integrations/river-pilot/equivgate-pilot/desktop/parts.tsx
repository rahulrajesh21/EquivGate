import { useState, type ReactNode } from 'react';
import type { Badge } from './extension';
import { gist } from './words';

// Small pieces the sections of the report share.

export function Mark({ of, size = 14 }: { of: Badge; size?: number }) {
  return (
    <svg viewBox="0 0 16 16" width={size} height={size} style={{ color: of.color }} aria-hidden="true">
      {of.paths.map((path) => (
        <path key={path} d={path} fill="currentColor" fillRule="evenodd" />
      ))}
    </svg>
  );
}

/** What went wrong in one line, with the whole text behind a click when there is more. */
export function Problem({ text, mild, children }: { text: string; mild?: boolean; children?: ReactNode }) {
  const short = children ? '' : gist(text);
  return (
    <div className={mild ? 'equivgate-doubt' : 'equivgate-problem'} role="alert">
      {children ?? short}
      {text.trim() !== short && (
        <details>
          <summary>Details</summary>
          <pre>{text}</pre>
        </details>
      )}
    </div>
  );
}

/** How much of a whole. The words next to it say the numbers. */
export function Meter({ part, of, label }: { part: number; of: number; label: string }) {
  return (
    <span className="equivgate-meter" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={of} aria-valuenow={part}>
      <span style={{ width: `${of ? (100 * part) / of : 0}%` }} />
    </span>
  );
}

/** One of a few, as River Pilot shows such a choice. */
export function Choice<T extends string>({
  label,
  value,
  change,
  options,
}: {
  label: string;
  value: T;
  change: (to: T) => void;
  options: Record<T, string>;
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {(Object.keys(options) as T[]).map((one) => (
        <button key={one} type="button" aria-pressed={one === value} className={one === value ? 'active' : ''} onClick={() => change(one)}>
          {options[one]}
        </button>
      ))}
    </div>
  );
}

/** A list that starts short. */
export function Few({ items, limit, className }: { items: ReactNode[]; limit: number; className: string }) {
  const [all, setAll] = useState(false);
  return (
    <>
      <ul className={className}>{all ? items : items.slice(0, limit)}</ul>
      {items.length > limit && (
        <button type="button" className="equivgate-more" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `Show all ${items.length}`}
        </button>
      )}
    </>
  );
}
