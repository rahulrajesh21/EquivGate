"use client";

import { useState } from "react";
import type { ModernCodeResponse, ProjectInfo, ReplayReport } from "@/lib/types";

interface DiffInspectorProps {
  report: ReplayReport | null;
  modernCode: ModernCodeResponse | null;
  project: ProjectInfo | null;
}

type InspectorTab = "outputs" | "db" | "code";

function show(value: unknown): string {
  return value === undefined || value === null ? "-" : String(value);
}

export function DiffInspector({ report, modernCode, project }: DiffInspectorProps) {
  const [activeTab, setActiveTab] = useState<InspectorTab>("outputs");
  const [chosenFile, setChosenFile] = useState<string | null>(null);
  const files = modernCode?.files ?? [];
  const entry = modernCode?.entry ?? null;
  // The chosen module if the candidate still has it, otherwise its entry module.
  const shownFile =
    files.find((f) => f.path === chosenFile) ?? files.find((f) => f.path === entry) ?? files[0] ?? null;
  const noun = project?.case.noun ?? "case";
  const driftField = project?.comparison.drift_field ?? null;
  const tables = project?.state_tables.join(" and ") ?? "State tables";

  const bugs = report?.migration_bugs ?? [];
  const dbDiffs = report?.db_row_diffs ?? [];

  return (
    <section className="flex flex-col rounded-lg border border-[#1e2638] bg-[#0b0e14] p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-mono text-xs font-semibold tracking-wider text-slate-300 uppercase">
          Deterministic Diff Inspector
        </h2>
        <div className="flex items-center gap-1 rounded-md border border-[#1e2638] bg-[#050608] p-1">
          <button
            type="button"
            onClick={() => setActiveTab("outputs")}
            className={`rounded px-2.5 py-1 font-mono text-[11px] transition ${
              activeTab === "outputs"
                ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Output Diffs ({bugs.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("db")}
            className={`rounded px-2.5 py-1 font-mono text-[11px] transition ${
              activeTab === "db"
                ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Forked DB Row Diffs ({dbDiffs.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("code")}
            className={`rounded px-2.5 py-1 font-mono text-[11px] transition ${
              activeTab === "code"
                ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Generated Code{files.length > 1 ? ` (${files.length} modules)` : ""}
          </button>
        </div>
      </div>

      {report?.status === "SANDBOX_ERROR" && (
        <div className="mb-3 rounded border border-rose-500/40 bg-rose-950/30 p-3 font-mono text-xs text-rose-300">
          <div className="font-semibold uppercase">Sandbox Execution Error</div>
          <pre className="mt-1 overflow-x-auto whitespace-pre-wrap text-[11px]">
            {report.error || "Unknown sandbox failure"}
          </pre>
        </div>
      )}

      {activeTab === "outputs" && (
        <div className="max-h-[340px] overflow-auto rounded-md border border-[#1e2638] bg-[#050608]">
          {bugs.length === 0 ? (
            <div className="p-4 font-mono text-xs text-slate-400">
              {report ? "0 migration output diffs detected." : `Start a proof run to inspect ${noun} output diffs.`}
            </div>
          ) : (
            <table className="w-full text-left font-mono text-xs">
              <thead className="border-b border-[#1e2638] bg-[#0b0e14] text-[11px] text-slate-400">
                <tr>
                  <th className="px-3 py-2">{project?.case.id_field ?? "Case"}</th>
                  <th className="px-3 py-2">Differing fields</th>
                  <th className="px-3 py-2">Expected</th>
                  <th className="px-3 py-2">Candidate</th>
                  <th className="px-3 py-2">{driftField ? `Drift (${driftField})` : "Drift"}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1e2638]">
                {bugs.map((bug) => {
                  const fields = bug.fields && bug.fields.length > 0 ? bug.fields : [bug.reason];
                  return (
                    <tr key={bug.case_id} className="align-top hover:bg-[#0b0e14]/70">
                      <td className="px-3 py-2 text-sky-300">{bug.case_id}</td>
                      <td className="px-3 py-2 text-[11px] text-slate-300">{fields.join(", ")}</td>
                      <td className="px-3 py-2 text-[11px] text-emerald-300">
                        {(bug.fields ?? []).map((f) => (
                          <div key={f}>{f}: {show(bug.expected?.[f])}</div>
                        ))}
                      </td>
                      <td className="px-3 py-2 text-[11px] text-rose-300">
                        {(bug.fields ?? []).map((f) => (
                          <div key={f}>{f}: {show(bug.actual?.[f])}</div>
                        ))}
                      </td>
                      <td className="px-3 py-2 text-amber-300">{bug.drift ?? "0.00"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      )}

      {activeTab === "db" && (
        <div className="max-h-[340px] overflow-auto rounded-md border border-[#1e2638] bg-[#050608]">
          {dbDiffs.length === 0 ? (
            <div className="p-4 font-mono text-xs text-slate-400">
              {report
                ? `${tables} are at 100% row parity.`
                : "Start a proof run to inspect forked SQLite row diffs."}
            </div>
          ) : (
            <table className="w-full text-left font-mono text-xs">
              <thead className="border-b border-[#1e2638] bg-[#0b0e14] text-[11px] text-slate-400">
                <tr>
                  <th className="px-3 py-2">Table</th>
                  <th className="px-3 py-2">Primary Key</th>
                  <th className="px-3 py-2">Legacy Row</th>
                  <th className="px-3 py-2">Modern Row</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1e2638]">
                {dbDiffs.map((d) => (
                  <tr key={`${d.table}-${d.primary_key}`} className="align-top hover:bg-[#0b0e14]/70">
                    <td className="px-3 py-2 text-sky-300">{d.table}</td>
                    <td className="px-3 py-2 text-slate-200">{d.primary_key}</td>
                    <td className="px-3 py-2 text-[11px] text-emerald-300">
                      <pre className="whitespace-pre-wrap">{JSON.stringify(d.expected, null, 2)}</pre>
                    </td>
                    <td className="px-3 py-2 text-[11px] text-rose-300">
                      <pre className="whitespace-pre-wrap">{JSON.stringify(d.actual, null, 2)}</pre>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

      {activeTab === "code" && (
        <div className="flex max-h-[340px] overflow-hidden rounded-md border border-[#1e2638] bg-[#050608]">
          {files.length > 1 && (
            <ul
              aria-label="Candidate modules"
              className="w-48 shrink-0 overflow-auto border-r border-[#1e2638] py-2"
            >
              {files.map((f) => (
                <li key={f.path}>
                  <button
                    type="button"
                    onClick={() => setChosenFile(f.path)}
                    aria-current={shownFile?.path === f.path}
                    className={`block w-full truncate px-3 py-1 text-left font-mono text-[11px] ${
                      shownFile?.path === f.path ? "bg-sky-500/15 text-sky-300" : "text-slate-400 hover:text-slate-200"
                    }`}
                    title={`${f.path} (${f.line_count} lines)`}
                  >
                    {f.path}
                    {f.path === entry ? " (entry)" : ""}
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="min-w-0 flex-1 overflow-auto p-3">
            {shownFile && files.length > 1 && (
              <p className="mb-2 font-mono text-[10px] text-slate-500">
                {shownFile.path} · {shownFile.line_count} lines
              </p>
            )}
            <pre className="font-mono text-[11px] leading-relaxed text-slate-200">
              {shownFile?.code || `# ${project?.candidate.filename ?? "The candidate"} has not been generated yet.`}
            </pre>
          </div>
        </div>
      )}
    </section>
  );
}
