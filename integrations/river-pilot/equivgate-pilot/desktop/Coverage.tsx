import { useState } from 'react';
import type { CodeFunction, Coverage as Counted, Result, Side } from './check';
import { Choice, Meter } from './parts';
import { many, percent } from './words';

// Which functions of both apps ran during the check, and which did not. A function that ran is not proved right: what
// it led to was compared, and the words here must not say more.

const SIDES = { new: 'New code', old: 'Old code' } as const;
type Which = keyof typeof SIDES;
const BY = { given: 'given', hidden: 'hidden', recorded: 'recorded use' } as const;

const WANTED = {
  all: () => true,
  not: (of: CodeFunction) => !of.ran,
  partly: (of: CodeFunction) => of.ran > 0 && of.ran < of.lines,
};
type Wanted = keyof typeof WANTED;

/** Why there are no numbers. Undefined: the check is from before they were counted. */
export function notCounted(coverage: Counted | null | undefined): string {
  return coverage === undefined
    ? 'This check is from before EquivGate counted functions. Check again to see them.'
    : 'EquivGate counts functions of Python and JavaScript code. For this check there was nothing it could count.';
}

function Line({ of }: { of: CodeFunction }) {
  const state = !of.ran ? 'not' : of.ran < of.lines ? 'partly' : 'all';
  return (
    <li className={`equivgate-function equivgate-${state}`}>
      <span>
        <code>{of.name}</code> <small>line {of.line}</small>
      </span>
      <small>
        {state === 'not' && 'Not checked'}
        {state === 'partly' && `${of.ran} of ${many(of.lines, 'line')}`}
        {state === 'all' && 'All lines'}
        {of.by.length > 0 && ` · ${of.by.map((one) => BY[one]).join(', ')}`}
      </small>
    </li>
  );
}

function Files({ side }: { side: Side }) {
  const [wanted, setWanted] = useState<Wanted>('all');
  const [search, setSearch] = useState('');
  const every = side.files.flatMap((file) => file.functions);
  const count = (which: Wanted) => every.filter(WANTED[which]).length.toLocaleString();
  const words = search.trim().toLowerCase();
  const files = side.files
    .map((file) => ({
      ...file,
      ran: file.functions.filter((one) => one.ran).length,
      shown: file.functions.filter(
        (one) => WANTED[wanted](one) && `${file.file} ${one.name}`.toLowerCase().includes(words),
      ),
    }))
    .filter((file) => file.shown.length)
    .sort((a, b) => b.functions.length - b.ran - (a.functions.length - a.ran));
  return (
    <section>
      <div className="equivgate-filter">
        <Choice
          label="Which functions"
          value={wanted}
          change={setWanted}
          options={{ all: `All ${count('all')}`, not: `Not checked ${count('not')}`, partly: `Partly ${count('partly')}` }}
        />
        <input
          type="search"
          placeholder="Find a function or file"
          aria-label="Find a function or file"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </div>
      {files.map((file) => (
        // Another key opens or closes it when a search begins or ends; in between the user's own clicks count.
        <details key={`${file.file} ${words !== ''}`} className="equivgate-file" open={words !== '' || undefined}>
          <summary>
            <code>{file.file}</code>
            <Meter part={file.ran} of={file.functions.length} label={`${file.file}: functions checked`} />
            <span>
              {file.ran} of {file.functions.length}
            </span>
          </summary>
          <ul>
            {file.shown.map((one) => (
              <Line key={`${one.line} ${one.name}`} of={one} />
            ))}
          </ul>
        </details>
      ))}
      {!files.length && <p className="equivgate-empty">No function fits.</p>}
    </section>
  );
}

export function Coverage({ result }: { result: Result }) {
  const { coverage } = result;
  const [chosen, setChosen] = useState<Which>('new');
  if (!coverage) return <p className="equivgate-empty">{notCounted(coverage)}</p>;
  const which = coverage[chosen] ? chosen : chosen === 'new' ? 'old' : 'new';
  const side = coverage[which];
  if (!side) return <p className="equivgate-empty">{notCounted(null)}</p>;
  const { functions, lines, not_loaded: unused } = side;
  return (
    <>
      <section>
        {coverage.old && coverage.new && <Choice label="Which code" value={which} change={setChosen} options={SIDES} />}
        <div className="equivgate-sum">
          <strong>{percent(functions ?? lines)}</strong>
          <div>
            {functions && (
              <p>
                {functions.ran.toLocaleString()} of {functions.total.toLocaleString()} functions checked,{' '}
                {(functions.total - functions.ran).toLocaleString()} not checked
              </p>
            )}
            <p className={functions ? 'equivgate-quiet' : undefined}>
              {lines.ran.toLocaleString()} of {lines.total.toLocaleString()} lines ran ({percent(lines)})
            </p>
          </div>
          <Meter {...(functions ?? lines)} part={(functions ?? lines).ran} of={(functions ?? lines).total} label={`${SIDES[which]} checked`} />
        </div>
        <p className="equivgate-quiet">
          Checked means: the function ran while EquivGate compared both apps. It does not prove that every case of it is
          right.
          {!functions && ' For this language only lines are counted.'}
          {!coverage.complete && ' A part of the check could not be counted, so some functions may have run and not be shown so.'}
        </p>
      </section>
      {functions && <Files key={which} side={side} />}
      {unused.length > 0 && (
        <section>
          <details>
            <summary>{many(unused.length, 'file')} never loaded, not counted</summary>
            <p className="equivgate-quiet">
              The app did not use these files during the check: tools, scripts that run in the browser, or code that no
              test reaches.
            </p>
            <ul className="equivgate-unused">
              {unused.map((one) => (
                <li key={one.file}>
                  <code>{one.file}</code> <small>{many(one.functions, 'function')}</small>
                </li>
              ))}
            </ul>
          </details>
        </section>
      )}
    </>
  );
}
