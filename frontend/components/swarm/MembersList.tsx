"use client";

import { ProgressRing } from "../ui";
import type { AgentState, SwarmSnapshot } from "./model";
import { ACTIVITY, AgentBadge, StatusChip } from "./parts";

const ROLE_LABEL = {
  coordinator: "Plans the work, assigns tasks, handles escalations",
  worker: "Ports its tasks on its own branch",
  verifier: "Checks submissions against legacy behaviour (no LLM)",
  board: "",
};

const GROUPS: { role: AgentState["role"]; title: string }[] = [
  { role: "coordinator", title: "Coordinator" },
  { role: "worker", title: "Workers" },
  { role: "verifier", title: "Verifiers" },
];

interface MembersListProps {
  snapshot: SwarmSnapshot;
  onOpenInbox: (name: string) => void;
}

/** Members as a grouped list: one row per agent, its tasks underneath. */
export function MembersList({ snapshot, onOpenInbox }: MembersListProps) {
  const pairing = snapshot.plan?.pairing ?? {};
  return (
    <div className="max-h-[640px] overflow-y-auto">
      {GROUPS.map(({ role, title }) => {
        const agents = snapshot.agents.filter((a) => a.role === role);
        if (agents.length === 0) return null;
        return (
          <section key={role}>
            <h3 className="sticky top-0 z-10 flex items-center gap-2 border-b border-line bg-surface-2 px-4 py-1.5 text-[12px] font-medium text-fg-2">
              {title}
              <span className="font-normal text-fg-3">{agents.length}</span>
            </h3>
            {agents.map((agent) => {
              const tasks = snapshot.tasks.filter((t) => agent.tasks.includes(t.id));
              const done = tasks.filter((t) => t.status === "DONE").length;
              const reviews = Object.entries(pairing)
                .filter(([, v]) => v === agent.name)
                .map(([w]) => w);
              const activity = ACTIVITY[agent.activity];
              return (
                <div key={agent.name} className="group border-b border-line last:border-0">
                  <div className="flex items-center gap-3 px-4 py-2 hover:bg-hover">
                    <AgentBadge name={agent.name} size={22} activity={agent.activity} />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="text-[13px] font-medium text-fg">{agent.name}</span>
                        {agent.pod !== null && <span className="text-[12px] text-fg-3">Pod {agent.pod}</span>}
                      </div>
                      <p className="truncate text-[12px] text-fg-3">
                        {ROLE_LABEL[agent.role]}
                        {reviews.length > 0 && ` · reviews ${reviews.join(", ")}`}
                      </p>
                    </div>
                    <span className="hidden items-center gap-1.5 text-[12px] text-fg-2 sm:inline-flex">
                      <span className="h-1.5 w-1.5 rounded-full" style={{ background: activity.color }} />
                      {activity.label}
                    </span>
                    {tasks.length > 0 && (
                      <span className="hidden items-center gap-1.5 text-[12px] tabular-nums text-fg-3 md:inline-flex" title={`${done} of ${tasks.length} tasks done`}>
                        <ProgressRing value={done / tasks.length} size={14} />
                        {done}/{tasks.length}
                      </span>
                    )}
                    <span className="hidden w-28 text-right text-[12px] tabular-nums text-fg-3 lg:inline">
                      {agent.sent} sent · {agent.received} in
                    </span>
                    <button
                      type="button"
                      onClick={() => onOpenInbox(agent.name)}
                      className="rounded-md px-2 py-0.5 text-[12px] text-fg-3 hover:bg-surface-3 hover:text-fg"
                    >
                      Inbox →
                    </button>
                  </div>
                  {tasks.map((t) => (
                    <div key={t.id} className="flex items-center gap-3 py-1 pl-[50px] pr-4 text-[12px] hover:bg-hover">
                      <StatusChip status={t.status} />
                      <span className="font-mono text-fg-3">{t.id}</span>
                      <span className="min-w-0 flex-1 truncate font-mono text-[11.5px] text-fg-2" title={t.ownedFiles.join(", ")}>
                        {t.ownedFiles.join(", ")}
                      </span>
                      <span className="tabular-nums text-fg-3">
                        attempt {t.attempts}/{snapshot.maxAttempts}
                      </span>
                    </div>
                  ))}
                </div>
              );
            })}
          </section>
        );
      })}
    </div>
  );
}
