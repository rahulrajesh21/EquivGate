import { useEffect, useState } from 'react';
import type { ExtensionPanelProps } from '../extensions';
import { Values } from './CheckReport';
import { badgeOf } from './extension';
import type { FunctionResult, MappingJob } from './check';
import { Few, Mark, Problem } from './parts';
import { ask, wordsOf } from './words';

// What EquivGate found with the mapping of one agent, function by function. src/mapper.rs keeps it when the badge is set.

const name = (of: FunctionResult) => (
  <>
    <code>{of.legacy}</code> → <code>{of.modern ?? 'nothing'}</code>
  </>
);
const counted = (of: FunctionResult) => `${of.calls - of.different} of ${of.calls} calls the same`;

function Notes({ of }: { of: FunctionResult }) {
  const notes = [
    ...(of.not_compared.length ? [`Not compared: ${of.not_compared.join(', ')}`] : []),
    ...(of.converted.length ? [`Compared after converting with ${of.converted.join(', ')}`] : []),
    ...of.notes,
  ];
  if (!notes.length) return null;
  return (
    <details>
      <summary>Notes</summary>
      <ul>
        {notes.map((note) => (
          <li key={note}>{note}</li>
        ))}
      </ul>
    </details>
  );
}

function Different({ of }: { of: FunctionResult }) {
  return (
    <li>
      <p>{name(of)}</p>
      <p className="equivgate-bad">{counted(of)}</p>
      {of.written_by && (
        <p>Written by: {of.written_by.map(({ title }) => title).join(' or ') || 'not known'}</p>
      )}
      {of.differences.map((found, at) => (
        <div key={at}>
          {Object.entries(found.fields).map(([field, { old, new: now }]) => (
            <Values key={field} name={field} old={old} now={now} />
          ))}
          <details open={at === 0}>
            <summary>Called with</summary>
            <pre>{`Old  ${found.old_call}\nNew  ${found.new_call}`}</pre>
          </details>
        </div>
      ))}
      <Notes of={of} />
    </li>
  );
}

/** Who hears of the bugs. */
function Told({ told }: Pick<MappingJob, 'told'>) {
  if (told === undefined) return null;
  if (!told) return <p>No captain of the agents that wrote this code was found, so no agent was told.</p>;
  if (told.failed)
    return <Problem text={`The captain ${told.title} was not told, because sending failed: ${told.failed}`} mild />;
  return (
    <p>
      Sent to <strong>{told.title}</strong>,{' '}
      {told.last ? 'who was asked to turn to you: the team tried three times.' : 'who decides which agent fixes it.'}
    </p>
  );
}

function Functions({ job }: { job: MappingJob }) {
  const all = job.result?.functions ?? [];
  const different = all.filter((of) => of.status === 'different');
  const same = all.filter((of) => of.status === 'same');
  const untested = [
    ...all.filter((of) => of.status !== 'different' && of.status !== 'same').map((of) => [of.legacy, of.reason ?? ''] as const),
    ...Object.entries(job.result?.not_comparable ?? {}),
  ];
  return (
    <>
      <Told told={job.told} />
      {different.length > 0 && (
        <section>
          <h3>Different ({different.length})</h3>
          <ul className="equivgate-cards">
            {different.map((of) => (
              <Different key={of.legacy} of={of} />
            ))}
          </ul>
          <p className="equivgate-quiet">
            Look at the inputs first: the mapping can be wrong instead of the code.
          </p>
        </section>
      )}
      {same.length > 0 && (
        <section>
          <h3>The same ({same.length})</h3>
          <ul className="equivgate-cards">
            {same.map((of) => (
              <li key={of.legacy}>
                <p>{name(of)}</p>
                <p className="equivgate-quiet">{counted(of)}</p>
                <Notes of={of} />
              </li>
            ))}
          </ul>
        </section>
      )}
      {untested.length > 0 && (
        <section>
          <h3>Not tested ({untested.length})</h3>
          <Few
            className="equivgate-cards"
            limit={3}
            items={untested.map(([legacy, why]) => (
              <li key={legacy}>
                <p>
                  <code>{legacy}</code>
                </p>
                <p className="equivgate-quiet">{why}</p>
              </li>
            ))}
          />
        </section>
      )}
    </>
  );
}

const TONES = {
  'equivgate-functions-match': 'equivgate-good',
  'equivgate-functions-differ': 'equivgate-bad',
  'equivgate-functions-untested': 'equivgate-warn',
} as Record<string, string | undefined>;

export function MappingReport({ thread, visible }: ExtensionPanelProps) {
  const id = thread?.id;
  const badge = badgeOf(thread);
  const flag = badge?.flag;
  const finished = flag !== undefined && flag !== 'equivgate-functions-testing';
  const [job, setJob] = useState<MappingJob | null>();
  const [failed, setFailed] = useState<string>();

  useEffect(() => {
    if (!visible || !id || !finished) return;
    let stopped = false;
    const show = (kept: MappingJob | null | undefined, problem?: string) => {
      if (stopped) return;
      setJob(kept);
      setFailed(problem);
    };
    ask<MappingJob | null>('mapping', { thread: id }).then(
      (kept) => show(kept),
      (error: unknown) => show(undefined, wordsOf(error)),
    );
    return () => {
      stopped = true;
    };
  }, [visible, id, flag, finished]);

  return (
    <div className="equivgate-panel">
      <header className={flag && TONES[flag]}>
        {badge && <Mark of={badge} size={20} />}
        <div>
          <h2>{badge?.label ?? 'No result yet'}</h2>
          <p>{badge ? `${badge.tooltip}.` : 'EquivGate tests the functions when this agent has sent its mapping.'}</p>
          {job?.folder && (
            <p className="equivgate-quiet">
              <code>{job.folder}</code>
            </p>
          )}
        </div>
      </header>
      {failed && <Problem text={failed} />}
      {job?.error && <Problem text={job.error} mild />}
      {job && <Functions job={job} />}
      {job === null && <p className="equivgate-quiet">No details of this run were kept.</p>}
      <p className="equivgate-quiet">The agent that matched the functions never sees this.</p>
    </div>
  );
}
