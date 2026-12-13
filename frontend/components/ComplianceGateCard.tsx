"use client";

import type { ProjectInfo, RegulatoryConflict, RoleKey } from "@/lib/types";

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

  return (
    <section className="rounded-lg border border-rose-500/50 bg-[#140a0e] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="h-2.5 w-2.5 rounded-full bg-rose-500" />
          <h3 className="font-mono text-xs font-semibold tracking-wider text-rose-300 uppercase">
            Rule Approval Gate — {approver}
          </h3>
        </div>
        <span className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 font-mono text-[11px] text-rose-200">
          {pendingIds.length === 0
            ? `APPROVED (${approvedRules.join(", ")})`
            : `${conflicts.length} ${project?.case.noun_plural ?? "cases"} awaiting ${pendingIds.length} rule(s)`}
        </span>
      </div>

      {pendingIds.map((id) => {
        const rule = rules.find((r) => r.id === id);
        return (
          <p key={id} className="mt-2 font-mono text-xs text-slate-300">
            <code className="text-amber-300">{id}</code> {rule?.title ?? ""}
            {rule?.applies_when ? (
              <>
                {" "}
                (applies when <code className="text-rose-300">{rule.applies_when}</code>)
              </>
            ) : null}
            {rule?.source ? <span className="text-slate-500"> — {rule.source}</span> : null}. Requires the{" "}
            <code className="text-amber-300">{rule?.approver_role ?? "approver"}</code> role.
          </p>
        );
      })}

      {conflicts.length > 0 && (
        <div className="mt-3 overflow-hidden rounded border border-rose-500/30 bg-[#050608]">
          <table className="w-full text-left font-mono text-xs">
            <thead className="border-b border-rose-500/20 bg-[#0b0e14] text-[11px] text-slate-400">
              <tr>
                <th className="px-3 py-1.5">{caseLabel}</th>
                <th className="px-3 py-1.5">Rule</th>
                <th className="px-3 py-1.5">Why it waits</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-rose-500/20">
              {conflicts.map((c) => (
                <tr key={`${c.rule_id}-${c.case_id}`}>
                  <td className="px-3 py-1.5 text-rose-300">{c.case_id}</td>
                  <td className="px-3 py-1.5 text-amber-300">{c.rule_id}</td>
                  <td className="px-3 py-1.5 text-slate-400">{c.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {rbacError && (
        <div className="mt-3 rounded border border-rose-500 bg-rose-950/60 p-3 font-mono text-xs text-rose-200">
          <div className="font-semibold uppercase">Approval refused by the server</div>
          <div className="mt-1">{rbacError}</div>
        </div>
      )}

      {pendingIds.length > 0 && !canApprove && (
        <p className="mt-3 font-mono text-[11px] text-slate-400">
          The run is not waiting for approval, so these rules cannot be approved for it.
        </p>
      )}

      {pendingIds.length > 0 && canApprove && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
          <span className="font-mono text-[11px] text-slate-400">
            Active Role: <strong className="text-slate-200">{activeRole}</strong>
          </span>
          <div className="flex flex-wrap gap-2">
            {pendingIds.map((id) => (
              <button
                key={id}
                type="button"
                disabled={submitting}
                onClick={() => onApprove(id)}
                className="rounded-md border border-rose-400/60 bg-rose-500/20 px-3.5 py-1.5 font-mono text-xs font-medium text-rose-200 transition hover:bg-rose-500/30 disabled:opacity-50"
              >
                {submitting ? "Submitting approval..." : `Approve rule ${id}`}
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
