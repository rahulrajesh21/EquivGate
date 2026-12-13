"use client";

import type { RuntimeMode, VirtualWriteRecord } from "@/lib/types";

interface VirtualLedgerPanelProps {
  entries: VirtualWriteRecord[];
  mode: RuntimeMode;
  canOpenCertificate: boolean;
  onTriggerCutoverCommit: () => void;
  onOpenCertificate: () => void;
  commitFeedback: string | null;
}

export function VirtualLedgerPanel({
  entries,
  mode,
  canOpenCertificate,
  onTriggerCutoverCommit,
  onOpenCertificate,
  commitFeedback,
}: VirtualLedgerPanelProps) {
  return (
    <section className="flex flex-col gap-4 rounded-lg border border-[#1e2638] bg-[#0b0e14] p-4">
      <div className="flex items-center justify-between">
        <h2 className="font-mono text-xs font-semibold tracking-wider text-slate-300 uppercase">
          Virtual Write Ledger
        </h2>
        <span className="rounded border border-[#1e2638] bg-[#050608] px-2 py-0.5 font-mono text-[11px] text-slate-400">
          {mode} MODE
        </span>
      </div>

      <div className="max-h-[300px] overflow-auto rounded-md border border-[#1e2638] bg-[#050608]">
        {entries.length === 0 ? (
          <div className="p-4 font-mono text-xs text-slate-400">
            No privileged tool writes intercepted yet.
          </div>
        ) : (
          <table className="w-full text-left font-mono text-xs">
            <thead className="border-b border-[#1e2638] bg-[#0b0e14] text-[11px] text-slate-400">
              <tr>
                <th className="px-2.5 py-2">Tool</th>
                <th className="px-2.5 py-2">Role</th>
                <th className="px-2.5 py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1e2638]">
              {entries.map((entry) => (
                <tr key={entry.id}>
                  <td className="px-2.5 py-2 text-sky-300">{entry.tool_name}</td>
                  <td className="px-2.5 py-2 text-slate-300">{entry.actor_role}</td>
                  <td className="px-2.5 py-2">
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] ${
                        entry.status === "INTERCEPTED_SHADOW"
                          ? "bg-amber-500/20 text-amber-300"
                          : entry.status === "EXECUTED_PRODUCTION"
                            ? "bg-emerald-500/20 text-emerald-300"
                            : "bg-rose-500/20 text-rose-300"
                      }`}
                    >
                      {entry.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {commitFeedback && (
        <div className="rounded border border-[#1e2638] bg-[#050608] p-2.5 font-mono text-[11px] text-slate-300">
          {commitFeedback}
        </div>
      )}

      <div className="flex flex-col gap-2">
        <button
          type="button"
          onClick={onTriggerCutoverCommit}
          className="w-full rounded-md border border-[#1e2638] bg-[#050608] px-3 py-2 font-mono text-xs text-slate-200 transition hover:border-sky-500/50 hover:text-sky-300"
        >
          Invoke commit_cutover_release ({mode})
        </button>
        <button
          type="button"
          disabled={!canOpenCertificate}
          onClick={onOpenCertificate}
          className="w-full rounded-md border border-emerald-500/50 bg-emerald-500/15 px-3 py-2 font-mono text-xs font-medium text-emerald-300 transition hover:bg-emerald-500/25 disabled:cursor-not-allowed disabled:opacity-40"
        >
          View & Export Cutover Certificate
        </button>
      </div>
    </section>
  );
}
