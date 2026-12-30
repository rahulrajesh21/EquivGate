import { useContext, useEffect, useState } from 'react';
import { OpenBrowserTab } from '../hooks';
import { openLink } from '../openLink';
import type { Apps } from './check';
import { Problem } from './parts';
import { ask, wordsOf } from './words';

const SIDES = { legacy: 'Legacy app', modernized: 'Modernized app' } as const;
type Side = keyof typeof SIDES;

/** The folder's web app as EquivGate knows it, read again whenever the report comes into sight. */
export function useApps(check: string | undefined, visible: boolean) {
  const [known, setKnown] = useState<{ check: string; apps: Apps }>();
  useEffect(() => {
    if (!check || !visible) return;
    let stopped = false;
    ask<Apps>('apps', { check }).then(
      (apps) => !stopped && setKnown({ check, apps }),
      () => {}, // the report already says when EquivGate does not answer
    );
    return () => {
      stopped = true;
    };
  }, [check, visible]);
  const apps = known && known.check === check ? known.apps : undefined;
  return [apps, (now: Apps) => check && setKnown({ check, apps: now })] as const;
}

/** Links to the old and the new web app, which EquivGate runs from the first click until they are stopped. */
export function TryApps({ check, apps, setApps }: { check: string; apps: Apps; setApps: (now: Apps) => void }) {
  const openBrowserTab = useContext(OpenBrowserTab);
  const [busy, setBusy] = useState<Side | 'stop'>();
  const [problem, setProblem] = useState<string>();
  const { running } = apps;

  const tell = async (what: Side | 'stop') => {
    setBusy(what);
    setProblem(undefined);
    try {
      // Asking to start is also right while they run: EquivGate then only says where, or starts them with newer code.
      const now = await ask<Apps>(what === 'stop' ? 'stop_apps' : 'start_apps', { check });
      setApps(now);
      if (what !== 'stop' && now.running) await openLink(now.running[what], { openBrowserTab });
    } catch (error) {
      setProblem(wordsOf(error));
    } finally {
      setBusy(undefined);
    }
  };
  const under = (side: Side) => {
    if (running) return running[side].replace(/^https?:\/\//, '');
    return busy === side ? 'Starting…' : 'Start and open';
  };
  return (
    <section>
      <div className="equivgate-title">
        <h3>Try both apps</h3>
        {running && (
          <>
            <span className="equivgate-live">Running</span>
            <button type="button" className="equivgate-more" disabled={!!busy} onClick={() => void tell('stop')}>
              Stop both
            </button>
          </>
        )}
      </div>
      <div className="equivgate-apps">
        {(Object.keys(SIDES) as Side[]).map((side) => (
          <button key={side} type="button" disabled={!!busy} title={running?.[side]} onClick={() => void tell(side)}>
            <span>
              <strong>{SIDES[side]}</strong>
              <span className="equivgate-quiet">{under(side)}</span>
            </span>
            <svg viewBox="0 0 16 16" width={14} height={14} aria-hidden="true">
              <path d="M5.5 4.5h6v6M11.2 4.8 4.5 11.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
            </svg>
          </button>
        ))}
      </div>
      {problem && <Problem text={problem} />}
      <p className="equivgate-quiet">
        They run on this computer with the code as it is now. Each has its own copy of the sample data, and your changes are
        gone when they stop.
      </p>
    </section>
  );
}
