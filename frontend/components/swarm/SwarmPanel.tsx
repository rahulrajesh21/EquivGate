"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { fetchSwarmBoard } from "@/lib/api";
import type { SwarmMessage } from "@/lib/types";
import { BoardFeed } from "./BoardFeed";
import { CodeCompare } from "./CodeCompare";
import { CostView } from "./CostView";
import { GraphView } from "./GraphView";
import { LiveAppBar } from "./LiveAppBar";
import { MembersList } from "./MembersList";
import { snapshotAt } from "./model";
import { Panel, Tabs } from "../ui";

const POLL_MS = 1000;

type Tab = "graph" | "board" | "code" | "cost" | "members";

/** Mount with key={runId}: a new run starts a new panel. */
interface SwarmPanelProps {
  runId: string;
  token: string | null;
  /** Keep polling while the run is still generating. */
  live: boolean;
}

export function SwarmPanel({ runId, token, live }: SwarmPanelProps) {
  const [messages, setMessages] = useState<SwarmMessage[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("graph");
  const [inboxOf, setInboxOf] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ id: number; seq: number } | null>(null);
  const lastId = useRef(0);

  useEffect(() => {
    if (!token) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      try {
        const board = await fetchSwarmBoard(runId, token, lastId.current);
        if (stopped) return;
        if (board.messages.length > 0) {
          lastId.current = board.last_id;
          setMessages((prev) => {
            const seen = new Set(prev.map((m) => m.id));
            return [...prev, ...board.messages.filter((m) => !seen.has(m.id))];
          });
        }
        setError(null);
      } catch (err) {
        if (!stopped) setError(err instanceof Error ? err.message : String(err));
      }
      if (!stopped && live) timer = setTimeout(tick, POLL_MS);
    };
    tick();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [runId, token, live]);

  const latest = useMemo(() => snapshotAt(messages, messages.length - 1), [messages]);
  const done = latest.tasks.filter((t) => t.status === "DONE").length;
  const language = latest.plan?.language;
  const languageLabel = language && language !== "python" ? `${language} → Python · ` : "";
  const title = latest.plan
    ? `${languageLabel}${latest.plan.tasks.length} tasks · ${latest.plan.workers.length} workers · ${latest.plan.verifiers.length} verifiers`
    : "planning";

  const openInbox = (name: string) => {
    setInboxOf(name);
    setTab("board");
  };

  return (
    <Panel
      title={
        <>
          Migration swarm
          <span className="inline-flex items-center gap-1.5 rounded-full border border-line-strong px-2 py-0.5 text-[11.5px] font-normal text-fg-2">
            <span className={`h-1.5 w-1.5 rounded-full ${live ? "soft-pulse bg-st-progress" : "bg-st-done"}`} />
            {live ? "Live" : "Finished"}
          </span>
          <span className="hidden text-[12px] font-normal text-fg-3 md:inline">
            {title}
            {latest.tasks.length > 0 && ` · ${done}/${latest.tasks.length} done`}
            {latest.escalated.length > 0 && <span className="text-st-urgent"> · {latest.escalated.length} escalated</span>}
            {latest.round === "rule" && <span className="text-fg-2"> · rule round</span>}
          </span>
        </>
      }
      actions={
        <Tabs
          value={tab}
          onChange={setTab}
          tabs={[
            { value: "graph", label: "Graph" },
            { value: "board", label: "Board", count: messages.length },
            { value: "code", label: "Code" },
            { value: "cost", label: "Cost" },
            { value: "members", label: "Members", count: latest.agents.length },
          ]}
        />
      }
    >
      {error && <div className="border-b border-line px-4 py-1.5 text-[12px] text-st-progress">{error}</div>}
      {token && <LiveAppBar runId={runId} token={token} messages={messages} live={live} />}

      {/* Keep the graph mounted so its playback position survives a look at the Board. */}
      <div hidden={tab !== "graph"}>
        <GraphView messages={messages} live={live} selectedAgent={inboxOf} onSelectAgent={openInbox} focus={focus} />
      </div>
      {tab === "board" && (
        <BoardFeed
          messages={messages}
          inboxOf={inboxOf}
          onClearInbox={() => setInboxOf(null)}
          onShowInGraph={(id) => {
            setFocus((f) => ({ id, seq: (f?.seq ?? 0) + 1 }));
            setTab("graph");
          }}
        />
      )}
      {tab === "code" && <CodeCompare messages={messages} snapshot={latest} />}
      {tab === "cost" && <CostView messages={messages} snapshot={latest} />}
      {tab === "members" && <MembersList snapshot={latest} onOpenInbox={openInbox} />}
    </Panel>
  );
}
