"use client";

import type { ProjectInfo, RegulatoryConflict, RoleKey } from "@/lib/types";
import { Button, Label, Notice, Panel, StatusIcon } from "./ui";

interface ComplianceGateCardProps {
  project: ProjectInfo | null;
  conflicts: RegulatoryConflict[];
  approvedRules: string[];
  activeRole: RoleKey;
  submitting: boolean;
  rbacError: string | null;
  /** Approvals are only accepted while the run is AWAITING_APPROVAL. */
  canApprove: boolean;
  onApprove: (ruleId: string) => void;
}

/** Rule approval gate: cases waiting on rules from the project's registry, one approval per rule. */
export function ComplianceGateCard({
  project,
  conflicts,
  approvedRules,
  activeRole,
  submitting,
  rbacError,
  canApprove,
  onApprove,
}: ComplianceGateCardProps) {
  if (conflicts.length === 0 && approvedRules.length === 0) {
    return null;
  }
  const rules = project?.rules ?? [];
  const pendingIds = Array.from(new Set(conflicts.map((c) => c.rule_id))).filter((id) => !approvedRules.includes(id));
  const caseLabel = project?.case.id_field ?? "case";
  const approver = project?.approver_label ?? "Approver";

  const pending = pendingIds.length > 0;
  return (
    <Panel
      className={pending ? "border-st-progress/30" : undefined}
      title={pending ? "Waiting for rule approval" : "Rules approved"}
      icon={<StatusIcon kind={pending ? "review" : "done"} />}
      actions={
        <span className="text-[12px] text-fg-3">
          {pending
            ? `${conflicts.length} ${project?.case.noun_plural ?? "cases"} · ${pendingIds.length} rule(s) · ${approver}`
            : approvedRules.join(", ")}
        </span>
      }
    >
      <div className="divide-y divide-line">
        {pendingIds.map((id) => {
          const rule = rules.find((r) => r.id === id);
          return (
            <div key={id} className="flex flex-wrap items-start justify-between gap-3 px-4 py-3">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-[12px] text-fg-3">{id}</span>
                  <span className="text-[13px] font-medium text-fg">{rule?.title ?? ""}</span>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-1.5">
                  {rule?.applies_when && (
                    <Label color="var(--color-st-progress)" title="Applies when">
                      <span className="font-mono text-[11px]">{rule.applies_when}</span>
                    </Label>
                  )}
                  <Label color="var(--color-st-done)">{rule?.approver_role ?? "approver"}</Label>
                  {rule?.source && <span className="truncate text-[11.5px] text-fg-3">{rule.source}</span>}
                </div>
              </div>
              {canApprove && (
                <Button variant="primary" disabled={submitting} onClick={() => onApprove(id)}>
                  {submitting ? "Submitting…" : `Approve rule ${id}`}
                </Button>
              )}
            </div>
          );
        })}
      </div>

      {conflicts.length > 0 && (
        <div className="max-h-[220px] overflow-auto border-t border-line">
          <table className="w-full text-left text-[12.5px]">
            <thead className="sticky top-0 border-b border-line bg-surface text-[11.5px] text-fg-3">
              <tr>
                <th className="px-4 py-1.5 font-medium">{caseLabel}</th>
                <th className="px-3 py-1.5 font-medium">Rule</th>
                <th className="px-4 py-1.5 font-medium">Why it waits</th>
              </tr>
            </thead>
            <tbody>
              {conflicts.map((c) => (
                <tr key={`${c.rule_id}-${c.case_id}`} className="border-b border-line last:border-0 hover:bg-hover">
                  <td className="px-4 py-1.5 font-mono text-[12px] text-fg">{c.case_id}</td>
                  <td className="px-3 py-1.5 font-mono text-[12px] text-fg-2">{c.rule_id}</td>
                  <td className="px-4 py-1.5 text-fg-3">{c.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {(rbacError || (pending && !canApprove) || (pending && canApprove)) && (
        <div className="space-y-2 border-t border-line px-4 py-3">
          {rbacError && (
            <Notice tone="danger" title="Approval refused by the server">
              {rbacError}
            </Notice>
          )}
          {pending && !canApprove && (
            <p className="text-[12px] text-fg-3">The run is not waiting for approval, so these rules cannot be approved for it.</p>
          )}
          {pending && canApprove && (
            <p className="text-[12px] text-fg-3">
              Acting as <span className="text-fg-2">{activeRole.replace("_", " ")}</span>. Only the rule&apos;s approver role can approve it.
            </p>
          )}
        </div>
      )}
    </Panel>
  );
}
