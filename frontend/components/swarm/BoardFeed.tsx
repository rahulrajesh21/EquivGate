"use client";

import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import type { SwarmMessage } from "@/lib/types";
import { clock } from "./model";
import { AgentBadge, MessageDetails, MessageText, Routing, StatusChip, detailLabel, hasDetails } from "./parts";

interface BoardFeedProps {
  messages: SwarmMessage[];
  /** Show one agent's inbox: only the posts that tag it, which is all the router ever gave it. */
  inboxOf: string | null;
  onClearInbox: () => void;
  onShowInGraph: (messageId: number) => void;
}

export function BoardFeed({ messages, inboxOf, onClearInbox, onShowInGraph }: BoardFeedProps) {
  const [query, setQuery] = useState("");
  const [follow, setFollow] = useState(true);
  const feedRef = useRef<HTMLDivElement>(null);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return messages.filter((m) => {
      if (inboxOf && !m.mentions.includes(inboxOf)) return false;
      if (!q) return true;
      return [m.text, m.author, m.task_id ?? "", m.status ?? "", ...m.mentions].some((s) => s.toLowerCase().includes(q));
    });
  }, [messages, inboxOf, query]);

  useEffect(() => {
    if (follow && feedRef.current) feedRef.current.scrollTop = feedRef.current.scrollHeight;
  }, [visible, follow]);

  return (
    <div className="flex flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2">
        <div className="flex h-7 min-w-[220px] flex-1 items-center gap-2 rounded-md border border-line bg-sidebar px-2.5 focus-within:border-line-strong">
          <span className="text-fg-3">⌕</span>
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search posts, agents, tasks"
            aria-label="Search the board"
            className="w-full bg-transparent text-[13px] text-fg placeholder:text-fg-4 focus:outline-none"
          />
        </div>
        {inboxOf && (
          <span className="inline-flex h-7 items-center gap-1.5 rounded-md border border-accent/40 bg-accent-soft px-2 text-[12px] text-fg">
            Inbox of <span className="font-medium">{inboxOf}</span><span className="text-fg-3">· {visible.length} post(s), all it ever received</span>
            <button type="button" onClick={onClearInbox} aria-label="Show all posts" className="ml-0.5 text-fg-3 hover:text-fg">
              ✕
            </button>
          </span>
        )}
        <label className="flex items-center gap-1.5 text-[12px] text-fg-3">
          <input type="checkbox" className="accent-[#7079e0]" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
          Follow new posts
        </label>
      </div>
      <div ref={feedRef} className="h-[560px] overflow-y-auto">
        {visible.length === 0 ? (
          <p className="p-6 text-center text-[12.5px] text-fg-3">{messages.length ? "No posts match." : "No posts yet."}</p>
        ) : (
          visible.map((m) => (
            <Fragment key={m.id}>
              {m.kind === "rule_round" && <RoundDivider message={m} />}
              <Post message={m} onShowInGraph={() => onShowInGraph(m.id)} />
            </Fragment>
          ))
        )}
      </div>
    </div>
  );
}

/** Loop 2 starts here: the rules compliance approved, applied by the same team on the same board. */
function RoundDivider({ message }: { message: SwarmMessage }) {
  const rules = (message.payload?.rules ?? []) as { id: string }[];
  return (
    <div className="flex items-center gap-3 border-b border-line bg-surface-2 px-4 py-1.5 text-[11.5px] text-fg-3">
      <span className="h-px flex-1 bg-line-strong" />
      <span>
        Rule round · <span className="font-mono text-fg-2">{rules.map((r) => r.id).join(", ")}</span> approved
      </span>
      <span className="h-px flex-1 bg-line-strong" />
    </div>
  );
}

function Post({ message, onShowInGraph }: { message: SwarmMessage; onShowInGraph: () => void }) {
  const [open, setOpen] = useState(
    message.kind === "critique" || message.kind === "escalation" ||
      (message.kind === "triage" && message.payload?.affected === true) ||
      (message.kind === "review_note" && message.payload?.outcome === "diverges")
  );
  const escalated = message.status === "ESCALATED";
  return (
    <div
      className={`group flex gap-3 border-b border-l-2 border-b-line px-4 py-2.5 hover:bg-hover ${
        escalated ? "border-l-st-urgent bg-st-urgent/[0.06]" : "border-l-transparent"
      }`}
    >
      <AgentBadge name={message.author} size={24} />
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-3">
          <Routing message={message} />
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={onShowInGraph}
              className="rounded px-1.5 text-[11.5px] text-fg-3 opacity-0 transition hover:bg-surface-3 hover:text-fg group-hover:opacity-100 focus:opacity-100"
            >
              show in graph
            </button>
            <span className="text-[11.5px] tabular-nums text-fg-3">
              #{message.id} · {clock(message.ts)}
            </span>
          </div>
        </div>
        <div className="mt-0.5 flex items-start gap-2">
          <MessageText text={message.text} className="min-w-0 flex-1" />
          <div className="flex shrink-0 items-center gap-1.5 pt-0.5">
            {message.task_id && <span className="font-mono text-[11px] text-fg-3">{message.task_id}</span>}
            {message.status && <StatusChip status={message.status} />}
          </div>
        </div>
        {hasDetails(message) && (
          <div className="mt-1">
            <button
              type="button"
              onClick={() => setOpen((v) => !v)}
              className="text-[12px] text-fg-3 hover:text-fg"
            >
              {open ? "▾ Hide" : `▸ ${detailLabel(message)}`}
            </button>
            {open && (
              <div className="mt-1.5">
                <MessageDetails message={message} />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
