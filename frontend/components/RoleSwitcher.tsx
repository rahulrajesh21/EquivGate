"use client";

import type { DemoTokensResponse, RoleKey, RunGenerator, RuntimeMode } from "@/lib/types";

interface RoleSwitcherProps {
  tokens: DemoTokensResponse | null;
  activeRole: RoleKey;
  onRoleChange: (role: RoleKey) => void;
  mode: RuntimeMode;
  onModeChange: (mode: RuntimeMode) => void;
  generator: RunGenerator;
  onGeneratorChange: (generator: RunGenerator) => void;
  maxWorkers: number;
  onMaxWorkersChange: (n: number) => void;
  isRunning: boolean;
  onStartRun: () => void;
  onResetDemo: () => void;
  runId: string | null;
}

export function RoleSwitcher({
  tokens,
  activeRole,
  onRoleChange,
  mode,
  onModeChange,
  generator,
  onGeneratorChange,
  maxWorkers,
  onMaxWorkersChange,
  isRunning,
  onStartRun,
  onResetDemo,
  runId,
}: RoleSwitcherProps) {
  const activeScopes = tokens ? tokens[activeRole].scopes : [];

  return (
    <header className="border-b border-[#1e2638] bg-[#0b0e14] px-5 py-3">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-4">
          <div>
            <div className="flex items-center gap-2.5">
              <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" />
              <h1 className="font-mono text-sm font-semibold tracking-wider text-white uppercase">
                EquivGate Control Plane
              </h1>
              <span className="rounded border border-[#1e2638] bg-[#050608] px-2 py-0.5 font-mono text-[11px] text-slate-400">
                Agno 3.3 AgentOS
              </span>
            </div>
            <p className="mt-0.5 font-mono text-[11px] text-slate-400">
              {runId ? `Active Run: ${runId}` : "Two-Plane Deterministic Equivalence Engine"}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {/* Role Switcher */}
          <div className="flex items-center gap-2 rounded-md border border-[#1e2638] bg-[#050608] p-1">
            <button
              type="button"
              onClick={() => onRoleChange("engineer")}
              className={`rounded px-2.5 py-1 font-mono text-xs transition ${
                activeRole === "engineer"
                  ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Engineer
            </button>
            <button
              type="button"
              onClick={() => onRoleChange("compliance_officer")}
              className={`rounded px-2.5 py-1 font-mono text-xs transition ${
                activeRole === "compliance_officer"
                  ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Compliance Officer
            </button>
          </div>

          {/* Active Scopes */}
          <div className="hidden xl:flex items-center gap-1.5 rounded-md border border-[#1e2638] bg-[#050608] px-2.5 py-1.5">
            <span className="font-mono text-[10px] uppercase text-slate-500">Scopes:</span>
            <span className="font-mono text-[11px] text-slate-300">
              {activeScopes.length > 0 ? activeScopes.join(", ") : "loading..."}
            </span>
          </div>

          {/* Runtime Mode Toggle */}
          <div className="flex items-center gap-1 rounded-md border border-[#1e2638] bg-[#050608] p-1">
            <button
              type="button"
              onClick={() => onModeChange("SHADOW")}
              className={`rounded px-2.5 py-1 font-mono text-xs transition ${
                mode === "SHADOW"
                  ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              SHADOW
            </button>
            <button
              type="button"
              onClick={() => onModeChange("PRODUCTION")}
              className={`rounded px-2.5 py-1 font-mono text-xs transition ${
                mode === "PRODUCTION"
                  ? "bg-rose-500/20 text-rose-300 border border-rose-500/40"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              PRODUCTION
            </button>
          </div>

          {/* Generator: one modernizer agent, or the Coordinator / Worker / Verifier swarm */}
          <div className="flex items-center gap-1 rounded-md border border-[#1e2638] bg-[#050608] p-1">
            {(["agent", "swarm"] as const).map((g) => (
              <button
                key={g}
                type="button"
                onClick={() => onGeneratorChange(g)}
                title={g === "agent" ? "One modernizer agent writes the candidate" : "A Coordinator splits the work across parallel Workers, each paired with a Verifier"}
                className={`rounded px-2.5 py-1 font-mono text-xs transition ${
                  generator === g
                    ? "bg-violet-500/20 text-violet-300 border border-violet-500/40"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {g === "agent" ? "Single agent" : "Swarm"}
              </button>
            ))}
            {generator === "swarm" && (
              <label className="flex items-center gap-1 pl-1 font-mono text-[11px] text-slate-400">
                max workers
                <select
                  value={maxWorkers}
                  onChange={(e) => onMaxWorkersChange(Number(e.target.value))}
                  className="rounded border border-[#1e2638] bg-[#0b0e14] px-1 py-0.5 text-slate-200"
                >
                  {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>

          {/* Actions */}
          <button
            type="button"
            disabled={isRunning || !tokens}
            onClick={onStartRun}
            className="rounded-md border border-emerald-500/50 bg-emerald-500/15 px-3.5 py-1.5 font-mono text-xs font-medium text-emerald-300 transition hover:bg-emerald-500/25 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isRunning ? "Running Proof..." : "Run Modernization & Equivalence Proof"}
          </button>

          <button
            type="button"
            disabled={!tokens}
            onClick={onResetDemo}
            className="rounded-md border border-[#1e2638] bg-[#050608] px-3 py-1.5 font-mono text-xs text-slate-300 transition hover:border-slate-500 disabled:opacity-50"
          >
            Reset Demo
          </button>

          <a
            href="https://os.agno.com/?endpoint=http%3A%2F%2Flocalhost%3A7777"
            target="_blank"
            rel="noreferrer"
            className="rounded-md border border-[#1e2638] bg-[#050608] px-2.5 py-1.5 font-mono text-[11px] text-slate-300 transition hover:border-sky-500/50 hover:text-sky-300"
          >
            os.agno.com (localhost:7777)
          </a>
        </div>
      </div>
    </header>
  );
}
