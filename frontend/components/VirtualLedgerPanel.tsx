"use client";

import type { RuntimeMode, VirtualWriteRecord } from "@/lib/types";
import { Button, EmptyState, Label, Notice, Panel, StatusIcon } from "./ui";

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
    <Panel
      title="Write ledger"
      actions={<Label color={mode === "PRODUCTION" ? "var(--color-st-urgent)" : "var(--color-st-review)"}>{mode === "PRODUCTION" ? "Production" : "Shadow"}</Label>}
    >
      <div className="max-h-[260px] overflow-auto">
        {entries.length === 0 ? (
          <EmptyState>No privileged tool writes intercepted yet.</EmptyState>
        ) : (
          <ul className="divide-y divide-line">
            {entries.map((entry) => {
              const kind =
                entry.status === "INTERCEPTED_SHADOW" ? "progress" : entry.status === "EXECUTED_PRODUCTION" ? "done" : "urgent";
              return (
                <li key={entry.id} className="flex items-center gap-2.5 px-4 py-2 hover:bg-hover">
                  <StatusIcon kind={kind} size={13} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-mono text-[12px] text-fg">{entry.tool_name}</div>
                    <div className="truncate text-[11.5px] text-fg-3">
                      {entry.actor_role} · {entry.status.toLowerCase().replaceAll("_", " ")}
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="space-y-2 border-t border-line p-3">
        {commitFeedback && <Notice>{<span className="break-all font-mono text-[11.5px]">{commitFeedback}</span>}</Notice>}
        <Button className="w-full" onClick={onTriggerCutoverCommit}>
          Invoke commit_cutover_release
          <span className="text-fg-3">({mode.toLowerCase()})</span>
        </Button>
        <Button variant="primary" className="w-full" disabled={!canOpenCertificate} onClick={onOpenCertificate}>
          View cutover certificate
        </Button>
      </div>
    </Panel>
  );
}
