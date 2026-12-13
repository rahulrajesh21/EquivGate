"use client";

import { useState } from "react";
import type { ModernCodeResponse, ProjectInfo, ReplayReport } from "@/lib/types";
import { EmptyState, Notice, Panel, Tabs } from "./ui";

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

  const tableHead = "sticky top-0 z-10 border-b border-line bg-surface text-[11.5px] font-medium text-fg-3";
  return (
    <Panel
      title="Diffs"
      icon={<span className="text-fg-3">⇄</span>}
      actions={
        <Tabs
          value={activeTab}
          onChange={setActiveTab}
          tabs={[
            { value: "outputs", label: "Outputs", count: bugs.length },
            { value: "db", label: "State rows", count: dbDiffs.length },
            { value: "code", label: "Generated code", count: files.length > 1 ? files.length : undefined },
          ]}
        />
      }
    >
      {report?.status === "SANDBOX_ERROR" && (
        <div className="px-4 pt-3">
          <Notice tone="danger" title="Sandbox execution error">
            <pre className="mt-1 overflow-x-auto whitespace-pre-wrap font-mono text-[11.5px]">
              {report.error || "Unknown sandbox failure"}
            </pre>
          </Notice>
        </div>
      )}

      {activeTab === "outputs" && (
        <div className="max-h-[360px] overflow-auto">
          {bugs.length === 0 ? (
            <EmptyState>
              {report ? "No output differences from the legacy system." : `Start a proof run to inspect ${noun} output differences.`}
            </EmptyState>
          ) : (
            <table className="w-full text-left text-[12.5px]">
              <thead className={tableHead}>
                <tr>
                  <th className="px-4 py-2 font-medium">{project?.case.id_field ?? "Case"}</th>
                  <th className="px-3 py-2 font-medium">Fields</th>
                  <th className="px-3 py-2 font-medium">Legacy</th>
                  <th className="px-3 py-2 font-medium">Candidate</th>
                  <th className="px-4 py-2 font-medium">{driftField ? `Drift (${driftField})` : "Drift"}</th>
                </tr>
              </thead>
              <tbody>
                {bugs.map((bug) => {
                  const fields = bug.fields && bug.fields.length > 0 ? bug.fields : [bug.reason];
                  return (
                    <tr key={bug.case_id} className="border-b border-line align-top last:border-0 hover:bg-hover">
                      <td className="px-4 py-2 font-mono text-[12px] text-fg">{bug.case_id}</td>
                      <td className="px-3 py-2 text-fg-2">{fields.join(", ")}</td>
                      <td className="px-3 py-2 font-mono text-[11.5px] text-fg-2">
                        {(bug.fields ?? []).map((f) => (
                          <div key={f}>
                            <span className="text-fg-3">{f}</span> {show(bug.expected?.[f])}
                          </div>
                        ))}
                      </td>
                      <td className="px-3 py-2 font-mono text-[11.5px] text-st-urgent">
                        {(bug.fields ?? []).map((f) => (
                          <div key={f}>
                            <span className="text-fg-3">{f}</span> {show(bug.actual?.[f])}
                          </div>
                        ))}
                      </td>
                      <td className="px-4 py-2 font-mono text-[12px] text-st-progress">{bug.drift ?? "0.00"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      )}

      {activeTab === "db" && (
        <div className="max-h-[360px] overflow-auto">
          {dbDiffs.length === 0 ? (
            <EmptyState>
              {report ? `${tables} match the legacy system row for row.` : "Start a proof run to inspect state row differences."}
            </EmptyState>
          ) : (
            <table className="w-full text-left text-[12.5px]">
              <thead className={tableHead}>
                <tr>
                  <th className="px-4 py-2 font-medium">Table</th>
                  <th className="px-3 py-2 font-medium">Primary key</th>
                  <th className="px-3 py-2 font-medium">Legacy row</th>
                  <th className="px-4 py-2 font-medium">Candidate row</th>
                </tr>
              </thead>
              <tbody>
                {dbDiffs.map((d) => (
                  <tr key={`${d.table}-${d.primary_key}`} className="border-b border-line align-top last:border-0 hover:bg-hover">
                    <td className="px-4 py-2 font-mono text-[12px] text-fg">{d.table}</td>
                    <td className="px-3 py-2 font-mono text-[12px] text-fg-2">{d.primary_key}</td>
                    <td className="px-3 py-2 font-mono text-[11px] text-fg-2">
                      <pre className="whitespace-pre-wrap">{JSON.stringify(d.expected, null, 2)}</pre>
                    </td>
                    <td className="px-4 py-2 font-mono text-[11px] text-st-urgent">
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
        <div className="flex max-h-[420px] overflow-hidden">
          {files.length > 1 && (
            <ul aria-label="Candidate modules" className="w-56 shrink-0 overflow-auto border-r border-line p-1.5">
              {files.map((f) => (
                <li key={f.path}>
                  <button
                    type="button"
                    onClick={() => setChosenFile(f.path)}
                    aria-current={shownFile?.path === f.path}
                    className={`flex h-7 w-full items-center gap-2 rounded-md px-2 text-left text-[12px] ${
                      shownFile?.path === f.path ? "bg-surface-3 text-fg" : "text-fg-2 hover:bg-hover"
                    }`}
                    title={`${f.path} (${f.line_count} lines)`}
                  >
                    <span className="truncate font-mono text-[11.5px]">{f.path}</span>
                    {f.path === entry && <span className="ml-auto shrink-0 text-[10.5px] text-fg-3">entry</span>}
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="min-w-0 flex-1 overflow-auto">
            {shownFile && files.length > 1 && (
              <div className="sticky top-0 border-b border-line bg-surface px-4 py-1.5 text-[11.5px] text-fg-3">
                <span className="font-mono text-fg-2">{shownFile.path}</span> · {shownFile.line_count} lines
              </div>
            )}
            <pre className="px-4 py-3 font-mono text-[11.5px] leading-relaxed text-fg-2">
              {shownFile?.code || `# ${project?.candidate.filename ?? "The candidate"} has not been generated yet.`}
            </pre>
          </div>
        </div>
      )}
    </Panel>
  );
}
