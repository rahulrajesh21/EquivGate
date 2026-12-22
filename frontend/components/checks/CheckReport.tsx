"use client";

import type { ReactNode } from "react";
import type { CheckCounts, CheckDifference, CheckWeb, FolderCheck, FolderCheckSummary, RuleDecision } from "@/lib/types";
import { Button, Notice, Panel, StatusIcon, type StatusKind } from "../ui";

interface Outcome {
  kind: StatusKind;
  short: string;
  headline: string;
}

export function outcomeOf(check: FolderCheckSummary, approved: string[] = []): Outcome {
  const rules = approved.join(", ");
  if (check.status === "RUNNING") return { kind: "progress", short: "Checking", headline: "Checking…" };
  switch (check.verdict) {
    case "PASS":
      return { kind: "done", short: "Passed", headline: rules ? `The new code follows ${rules} and otherwise behaves the same as the legacy code` : "The new code behaves the same as the legacy code" };
    case "NEEDS_APPROVAL":
      return { kind: "review", short: "No bugs, rule to decide", headline: "No bugs found, but a person must decide on a rule" };
    case "BUGS":
      return { kind: "urgent", short: "Not passed", headline: rules ? `The new code does not do what the legacy code and ${rules} ask for` : "The new code behaves differently" };
    case "CANNOT_RUN":
      return { kind: "urgent", short: "Did not run", headline: "The new code did not run" };
    default:
      return { kind: "canceled", short: "Not checked", headline: "This folder could not be checked" };
  }
}

const LEFT_OUT: Record<string, string> = {
  legacy_program: "copy of the legacy program",
  legacy_folder: "legacy folder",
  tests: "tests",
  links: "links",
  not_importable: "not importable",
};

function show(value: unknown): string {
  if (value === undefined) return "missing";
  return typeof value === "string" ? value : JSON.stringify(value);
}

function CountsRow({ label, counts }: { label: string; counts: CheckCounts }) {
  const cell = "px-2 py-2 text-right tabular-nums";
  return (
    <tr className="border-t border-line">
      <th scope="row" className="py-2 pl-4 pr-2 text-left font-normal text-fg-2">{label}</th>
      <td className={cell}>{counts.cases}</td>
      <td className={cell}>{counts.matched}</td>
      <td className={`${cell} ${counts.bugs ? "text-st-urgent" : ""}`}>{counts.bugs}</td>
      <td className={`${cell} ${counts.database_row_differences ? "text-st-urgent" : ""}`}>
        {counts.database_row_differences}
      </td>
      <td className={`${cell} pr-4`}>{counts.held_for_rules}</td>
    </tr>
  );
}

function Difference({ diff, oldName }: { diff: CheckDifference; oldName: string }) {
  const { expected, actual } = diff;
  const title = diff.table ? `${diff.table} · row ${diff.primary_key}` : diff.case_id;
  const fields = diff.fields?.length
    ? diff.fields
    : Object.keys(expected ?? {}).filter((k) => JSON.stringify(expected?.[k]) !== JSON.stringify(actual?.[k]));
  return (
    <li className="px-4 py-3">
      <div className="font-mono text-[12px] text-fg">{title}</div>
      {!expected || !actual ? (
        <p className="mt-1 text-[12px] text-st-urgent">
          {expected ? "Missing from the new code" : "The legacy code does not produce this"}
        </p>
      ) : (
        fields.map((f) => (
          <dl key={f} className="mt-1.5 grid grid-cols-[48px_minmax(0,1fr)] gap-x-2 text-[12px]">
            <dt className="col-span-2 text-fg-3">{f}</dt>
            <dt className="text-fg-3">{oldName}</dt>
            <dd className="break-words font-mono text-[11.5px] text-fg">{show(expected[f])}</dd>
            <dt className="text-fg-3">New</dt>
            <dd className="break-words font-mono text-[11.5px] text-st-urgent">{show(actual[f])}</dd>
          </dl>
        ))
      )}
      {diff.case && (
        <details className="mt-2 text-[12px] text-fg-3">
          <summary className="cursor-pointer select-none hover:text-fg-2">Input</summary>
          <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md bg-sidebar p-2 font-mono text-[11px] text-fg-2">
            {JSON.stringify(diff.case, null, 2)}
          </pre>
        </details>
      )}
    </li>
  );
}

/** The new web server and page next to the old ones. */
function WebApp({ web }: { web: CheckWeb }) {
  const cell = "px-2 py-2 text-right tabular-nums";
  const rows = [["Requests to the server", web.requests], ["Steps on the page", web.page]] as const;
  const stopped = web.page && web.page.training.different + web.page.hidden.different > 0;
  return (
    <div className="border-t border-line">
      <h3 className="px-4 pt-3 text-[12.5px] font-medium text-fg">Web server and page</h3>
      <div className="overflow-x-auto">
        <table className="w-full text-[12.5px]">
          <thead className="text-[11.5px] text-fg-3">
            <tr>
              <th className="py-2 pl-4 pr-2 text-left font-medium">Old and new side by side</th>
              <th className="px-2 py-2 text-right font-medium">Given, same</th>
              <th className="py-2 pl-2 pr-4 text-right font-medium">Hidden, same</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, part]) => part && (
              <tr key={label} className="border-t border-line">
                <th scope="row" className="py-2 pl-4 pr-2 text-left font-normal text-fg-2">{label}</th>
                <td className={`${cell} ${part.training.different ? "text-st-urgent" : ""}`}>{part.training.same} of {part.training.cases}</td>
                <td className={`${cell} pr-4 ${part.hidden.different ? "text-st-urgent" : ""}`}>{part.hidden.same} of {part.hidden.cases}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="border-t border-line px-4 py-2 text-[11.5px] text-fg-3">
        The same clicks go to the old and the new page, and the text and the picture are compared after each one.
        {stopped && " The steps stop at the first difference."}
      </p>
      {web.differences.length > 0 && (
        <ul className="divide-y divide-line border-t border-line">
          {web.differences.map((diff, i) => (
            <li key={i} className="px-4 py-3">
              <div className="break-words font-mono text-[12px] text-fg">{diff.where}</div>
              <dl className="mt-1.5 grid grid-cols-[48px_minmax(0,1fr)] gap-x-2 text-[12px]">
                <dt className="col-span-2 text-fg-3">{diff.part}: {diff.what}</dt>
                {diff.sent !== null && (
                  <>
                    <dt className="text-fg-3">Sent</dt>
                    <dd className="break-words font-mono text-[11.5px] text-fg-2">{show(diff.sent)}</dd>
                  </>
                )}
                <dt className="text-fg-3">Old</dt>
                <dd className="break-words font-mono text-[11.5px] text-fg">{show(diff.old)}</dd>
                <dt className="text-fg-3">New</dt>
                <dd className="break-words font-mono text-[11.5px] text-st-urgent">{show(diff.new)}</dd>
              </dl>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The rules behind a check, and what a person decided. The buttons only make EquivGate ask in its own window. */
function Rules({ check, deciding, onDecide }: {
  check: FolderCheck;
  deciding: boolean;
  onDecide: (ruleId: string, decision: RuleDecision) => void;
}) {
  const result = check.result!;
  const decided = check.rule_decisions ?? {};
  const rules = result.rules ?? [];
  const stale = rules.some(({ id }) =>
    decided[id] && !(decided[id].decision === "APPROVED" ? result.approved_rules : result.rejected_rules)?.includes(id));
  return (
    <div className="border-t border-line px-4 py-3">
      <h3 className="text-[12.5px] font-medium text-fg">Rules</h3>
      <ul className="mt-1 space-y-3">
        {rules.map((rule) => {
          const said = decided[rule.id];
          return (
            <li key={rule.id} className="text-[12px] text-fg-2">
              <p>
                <span className="font-mono text-[11.5px] text-fg">{rule.id}</span> {rule.title}
              </p>
              <details className="mt-1 text-fg-3">
                <summary className="cursor-pointer select-none hover:text-fg-2">What the rule says</summary>
                <p className="mt-1 break-words">{rule.text}</p>
                <p className="mt-1 break-words font-mono text-[11px]">{rule.applies_when}</p>
                <p className="mt-1 break-all">{rule.source}</p>
              </details>
              <p className="mt-1">
                {said
                  ? `${said.decision === "APPROVED" ? "Approved" : "Rejected"} by ${said.by} on ${new Date(said.at).toLocaleString()}: ${said.reason}`
                  : "Not decided. Its cases were held and not judged, and no code change settles them."}
              </p>
              <div className="mt-1.5 flex flex-wrap gap-2">
                {said?.decision !== "APPROVED" && (
                  <Button size="xs" disabled={deciding} onClick={() => onDecide(rule.id, "APPROVED")}>
                    {said ? "Approve instead…" : "Approve…"}
                  </Button>
                )}
                {said?.decision !== "REJECTED" && (
                  <Button size="xs" disabled={deciding} onClick={() => onDecide(rule.id, "REJECTED")}>
                    {said ? "Reject instead…" : "Reject…"}
                  </Button>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      {deciding && (
        <p className="mt-2 text-[12px] text-fg" role="status">
          EquivGate opened a window on your screen. Write your reason there and confirm.
        </p>
      )}
      {stale && !deciding && (
        <p className="mt-2 text-[11.5px] text-fg-3">A rule was decided after this check. Check again to judge the code by it.</p>
      )}
    </div>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[96px_minmax(0,1fr)] gap-2 px-4 py-1.5 text-[12px]">
      <dt className="text-fg-3">{label}</dt>
      <dd className="min-w-0 break-words text-fg-2">{children}</dd>
    </div>
  );
}

/** One check: the verdict first, then the counts, what differs, and what was read. */
export function CheckReport({ check, deciding, onDecide, actions }: {
  check: FolderCheck;
  deciding: boolean;
  onDecide: (ruleId: string, decision: RuleDecision) => void;
  actions?: ReactNode;
}) {
  const outcome = outcomeOf(check, check.result?.approved_rules);
  const result = check.result;
  const judged = result && result.verdict !== "CANNOT_RUN";
  const problem = check.error ?? result?.error;
  const total = result ? result.training.bugs + result.training.database_row_differences : 0;
  return (
    <Panel title="Result" actions={actions}>
      <div className="flex items-start gap-2.5 px-4 py-3" role="status">
        <span className="pt-0.5">
          <StatusIcon kind={outcome.kind} size={16} />
        </span>
        <div className="min-w-0">
          <p className="text-[14px] font-medium text-fg">{outcome.headline}</p>
          <p className="mt-0.5 break-all font-mono text-[11.5px] text-fg-3">{check.folder}</p>
        </div>
      </div>

      {problem && (
        <div className="px-4 pb-3">
          <Notice tone={result ? "danger" : "warn"}>
            <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words font-mono text-[11.5px]">{problem}</pre>
          </Notice>
        </div>
      )}

      {judged && (
        <>
          <div className="overflow-x-auto border-t border-line">
            <table className="w-full text-[12.5px]">
              <thead className="text-[11.5px] text-fg-3">
                <tr>
                  <th className="py-2 pl-4 pr-2 text-left font-medium">Cases</th>
                  <th className="px-2 py-2 text-right font-medium">Run</th>
                  <th className="px-2 py-2 text-right font-medium">Same</th>
                  <th className="px-2 py-2 text-right font-medium">Bugs</th>
                  <th className="px-2 py-2 text-right font-medium">Rows differ</th>
                  <th className="py-2 pl-2 pr-4 text-right font-medium">Held</th>
                </tr>
              </thead>
              <tbody>
                <CountsRow label="Training" counts={result.training} />
                <CountsRow label="Hidden" counts={result.hidden} />
              </tbody>
            </table>
          </div>
          <p className="border-t border-line px-4 py-2 text-[11.5px] text-fg-3">
            Hidden cases are new on every check, and only their counts are shown.
            {result.training.legacy_code_run_percent !== null &&
              ` The training cases ran ${result.training.legacy_code_run_percent}% of the legacy lines.`}
          </p>
        </>
      )}

      {result?.web && !result.web.error && <WebApp web={result.web} />}

      {result && (result.rules?.length ?? 0) > 0 && <Rules check={check} deciding={deciding} onDecide={onDecide} />}
      {result && !result.rules && result.rules_to_approve.length > 0 && (
        <p className="border-t border-line px-4 py-3 text-[12px] text-fg-2">
          Waiting for a decision on {result.rules_to_approve.join(", ")}. Check again to decide it here.
        </p>
      )}

      {result?.verdict === "BUGS" && result.differences.length === 0 && !result.web?.differences.length && (
        <p className="border-t border-line px-4 py-3 text-[12px] text-fg-2">
          Only hidden cases showed the difference, so there is no example to show: the training cases miss this behaviour.
        </p>
      )}

      {result && result.differences.length > 0 && (
        <div className="border-t border-line">
          <h3 className="px-4 pt-3 text-[12.5px] font-medium text-fg">
            Differences on training cases
            {total > result.differences.length && (
              <span className="font-normal text-fg-3"> · first {result.differences.length} of {total}</span>
            )}
          </h3>
          <ul className="divide-y divide-line">
            {result.differences.map((diff, i) => (
              <Difference key={i} diff={diff} oldName={result.approved_rules?.length ? "Due" : "Old"} />
            ))}
          </ul>
        </div>
      )}

      {result && (
        <dl className="border-t border-line py-2">
          <Fact label="Called">
            <span className="font-mono text-[11.5px]">{result.entry}</span>
          </Fact>
          {result.web && (
            <Fact label="Web server">
              <span className="font-mono text-[11.5px]">{result.web.server}</span>
            </Fact>
          )}
          <Fact label="Code read">
            <details>
              <summary className="cursor-pointer select-none">{result.files.length} files</summary>
              <ul className="mt-1 font-mono text-[11.5px]">
                {result.files.map((f) => (
                  <li key={f} className="break-all">
                    {f}
                    {result.unchanged_legacy_files.includes(f) && (
                      <span className="font-sans text-fg-3"> · same as the legacy file</span>
                    )}
                  </li>
                ))}
              </ul>
            </details>
          </Fact>
          {Object.entries(result.left_out).map(([why, paths]) => (
            <Fact key={why} label="Left out">
              {LEFT_OUT[why] ?? why}: <span className="break-all font-mono text-[11.5px]">{paths.slice(0, 8).join(", ")}</span>
              {paths.length > 8 && ` and ${paths.length - 8} more`}
            </Fact>
          ))}
          <Fact label="Checked">{new Date(check.finished_at ?? check.created_at).toLocaleString()}</Fact>
        </dl>
      )}
    </Panel>
  );
}
