"use client";

import type { RegulatoryConflict, RoleKey } from "@/lib/types";

interface ComplianceGateCardProps {
  conflicts: RegulatoryConflict[];
  activeRole: RoleKey;
  submitting: boolean;
  rbacError: string | null;
  approved: boolean;
  onApprove: () => void;
}

export function ComplianceGateCard({
  conflicts,
  activeRole,
  submitting,
  rbacError,
  approved,
  onApprove,
}: ComplianceGateCardProps) {
  if (conflicts.length === 0 && !approved) {
    return null;
  }

  return (
    <section className="rounded-lg border border-rose-500/50 bg-[#140a0e] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="h-2.5 w-2.5 rounded-full bg-rose-500" />
          <h3 className="font-mono text-xs font-semibold tracking-wider text-rose-300 uppercase">
            Compliance Conflict Gate — Bulletin 2026-04 Sec 4.2
          </h3>
        </div>
        <span className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 font-mono text-[11px] text-rose-200">
          {approved ? "APPROVED (ENFORCE_2026_30D)" : `${conflicts.length} Statutory Conflicts`}
        </span>
      </div>

      <p className="mt-2 font-mono text-xs text-slate-300">
        Legacy enforces a 15-day filing cutoff (<code className="text-rose-300">LATE_FILING_15D</code>),
        whereas Bulletin 2026-04 Sec 4.2 mandates a 30-day window. Requires{" "}
        <code className="text-amber-300">compliance:approve</code> scope to authorize Loop 2.
      </p>

      {conflicts.length > 0 && (
        <div className="mt-3 overflow-hidden rounded border border-rose-500/30 bg-[#050608]">
          <table className="w-full text-left font-mono text-xs">
            <thead className="border-b border-rose-500/20 bg-[#0b0e14] text-[11px] text-slate-400">
              <tr>
                <th className="px-3 py-1.5">Claim ID</th>
                <th className="px-3 py-1.5">Policy</th>
                <th className="px-3 py-1.5">Lag (Days)</th>
                <th className="px-3 py-1.5">Clause</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-rose-500/20">
              {conflicts.map((c) => (
                <tr key={c.claim_id}>
                  <td className="px-3 py-1.5 text-rose-300">{c.claim_id}</td>
                  <td className="px-3 py-1.5 text-slate-300">{c.policy_id}</td>
                  <td className="px-3 py-1.5 text-amber-300">{c.filing_lag_days}d</td>
                  <td className="px-3 py-1.5 text-slate-400">{c.clause}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {rbacError && (
        <div className="mt-3 rounded border border-rose-500 bg-rose-950/60 p-3 font-mono text-xs text-rose-200">
          <div className="font-semibold uppercase">RBAC Enforcement Blocked (AuthMiddleware)</div>
          <div className="mt-1">{rbacError}</div>
        </div>
      )}

      {!approved && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
          <span className="font-mono text-[11px] text-slate-400">
            Active Role: <strong className="text-slate-200">{activeRole}</strong>
          </span>
          <button
            type="button"
            disabled={submitting}
            onClick={onApprove}
            className="rounded-md border border-rose-400/60 bg-rose-500/20 px-3.5 py-1.5 font-mono text-xs font-medium text-rose-200 transition hover:bg-rose-500/30 disabled:opacity-50"
          >
            {submitting ? "Submitting Ruling..." : "Approve: Enforce 2026 30-Day Rule"}
          </button>
        </div>
      )}
    </section>
  );
}
