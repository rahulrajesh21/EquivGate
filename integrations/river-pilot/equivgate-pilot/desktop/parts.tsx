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
