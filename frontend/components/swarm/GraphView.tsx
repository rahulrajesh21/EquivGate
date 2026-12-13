"use client";

import { useEffect, useMemo, useState, useSyncExternalStore } from "react";
import type { SwarmMessage } from "@/lib/types";
import { HiveGraph } from "./HiveGraph";
import { clock, elapsed, parseTs, snapshotAt } from "./model";
import { AgentBadge, MessageDetails, MessageText, Routing, StatusChip, detailLabel, hasDetails } from "./parts";

type Pacing = "even" | "real";
const SPEEDS = [1, 2, 4, 8];
const EVEN_MS = 900;
const TRAIL = 3; // posts drawn in the graph: the current one and the two before it

function subscribeReducedMotion(cb: () => void) {
  const q = window.matchMedia("(prefers-reduced-motion: reduce)");
  q.addEventListener("change", cb);
  return () => q.removeEventListener("change", cb);
}

function useReducedMotion(): boolean {
  return useSyncExternalStore(
    subscribeReducedMotion,
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    () => false
  );
}

interface GraphViewProps {
  messages: SwarmMessage[];
  live: boolean;
  selectedAgent: string | null;
  onSelectAgent: (name: string) => void;
  /** Ask to show a post: the Board tab jumps here with a post selected. */
  focus: { id: number; seq: number } | null;
}

export function GraphView({ messages, live, selectedAgent, onSelectAgent, focus }: GraphViewProps) {
  // null = follow the newest post.
  const [cursor, setCursor] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [pacing, setPacing] = useState<Pacing>("even");
  const [speed, setSpeed] = useState(1);
  const [focusSeen, setFocusSeen] = useState<number | null>(null);
  const reducedMotion = useReducedMotion();

  // A post picked on the Board tab: show the graph as it was right after it.
  if (focus && focus.seq !== focusSeen) {
    setFocusSeen(focus.seq);
    const i = messages.findIndex((m) => m.id === focus.id);
    if (i >= 0) {
      setCursor(i);
      setPlaying(false);
    }
  }

  const last = messages.length - 1;
  const index = cursor === null ? last : Math.min(cursor, last);
  const following = cursor === null;

  useEffect(() => {
    if (!playing || following) return;
    if (index >= last) {
      // Caught up: keep following if the run is still going, else stop.
      const t = setTimeout(() => {
        setPlaying(false);
        if (live) setCursor(null);
      }, 0);
      return () => clearTimeout(t);
    }
    const gap =
      pacing === "even"
        ? EVEN_MS
        : Math.min(4000, Math.max(120, parseTs(messages[index + 1].ts) - parseTs(messages[index].ts)));
    const t = setTimeout(() => setCursor(index + 1), gap / speed);
    return () => clearTimeout(t);
  }, [playing, following, index, last, pacing, speed, messages, live]);

  const snapshot = useMemo(() => snapshotAt(messages, index), [messages, index]);
  const recent = useMemo(() => messages.slice(Math.max(0, index - TRAIL + 1), index + 1), [messages, index]);
  const current = messages[index];
  const start = messages[0] ? parseTs(messages[0].ts) : 0;

  const step = (to: number) => {
    setPlaying(false);
    setCursor(Math.max(0, Math.min(last, to)));
  };

  return (
    <div className="flex flex-col">
      {/* Playback */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2">
        <div className="flex items-center gap-1">
          <IconButton label="First post" onClick={() => step(0)} disabled={index <= 0}>
            ⏮
          </IconButton>
          <IconButton label="Previous post" onClick={() => step(index - 1)} disabled={index <= 0}>
            ‹
          </IconButton>
          <IconButton
            label={playing ? "Pause" : "Play from here"}
            onClick={() => {
              if (playing) return setPlaying(false);
              setCursor(index >= last ? 0 : index);
              setPlaying(true);
            }}
            disabled={messages.length < 2}
            wide
          >
            {playing ? "❚❚" : "▶"}
          </IconButton>
          <IconButton label="Next post" onClick={() => step(index + 1)} disabled={index >= last}>
            ›
          </IconButton>
          <IconButton
            label="Jump to the newest post and follow"
            onClick={() => {
              setPlaying(false);
              setCursor(null);
            }}
            disabled={following}
          >
            ⏭
          </IconButton>
          <span className="ml-2 text-[12.5px] tabular-nums text-fg">
            {messages.length ? (
              <>
                {index + 1} <span className="text-fg-3">of {messages.length}</span>
                {current && (
                  <span className="text-fg-3">
                    {" "}
                    · #{current.id} at {clock(current.ts)} ({elapsed(parseTs(current.ts) - start)})
                  </span>
                )}
              </>
            ) : (
              <span className="text-fg-3">No posts yet</span>
            )}
          </span>
        </div>
        <div className="flex items-center gap-1.5 text-[12px] text-fg-2">
          <button
            type="button"
            onClick={() => {
              setPlaying(false);
              setCursor(null);
            }}
            className={`inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 ${
              following ? "border-line-strong bg-surface-3 text-fg" : "border-line text-fg-3 hover:bg-hover hover:text-fg-2"
            }`}
          >
            <span className={`h-1.5 w-1.5 rounded-full ${following && live ? "soft-pulse bg-st-progress" : following ? "bg-st-done" : "bg-fg-4"}`} />
            {live ? "Live" : "Latest"}
          </button>
          <select
            aria-label="Pacing"
            value={pacing}
            onChange={(e) => setPacing(e.target.value as Pacing)}
            className="h-7 rounded-md border border-line bg-sidebar px-1.5 text-[12px] text-fg-2 focus:outline-none"
          >
            <option value="even">Even pacing</option>
            <option value="real">Real time</option>
          </select>
          <select
            aria-label="Speed"
            value={speed}
            onChange={(e) => setSpeed(Number(e.target.value))}
            className="h-7 rounded-md border border-line bg-sidebar px-1.5 text-[12px] text-fg-2 focus:outline-none"
          >
            {SPEEDS.map((s) => (
              <option key={s} value={s}>
                {s}×
              </option>
            ))}
          </select>
        </div>
      </div>
      <input
        type="range"
        aria-label="Scrub through the board"
        min={0}
        max={Math.max(0, last)}
        value={Math.max(0, index)}
        onChange={(e) => step(Number(e.target.value))}
        disabled={messages.length < 2}
        className="mx-4 mt-2.5 h-1 accent-[#7079e0]"
      />

      <div className="grid grid-cols-1 gap-3 p-3 2xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="relative">
          <div className="mx-auto flex w-full justify-center">
            <HiveGraph
              snapshot={snapshot}
              recent={recent}
              selectedAgent={selectedAgent}
              onSelectAgent={onSelectAgent}
              animate={!reducedMotion}
            />
          </div>
          <Legend />
        </div>

        <div className="flex min-w-0 flex-col gap-3">
          <CurrentPost message={current} />
          <TaskStrip snapshot={snapshot} />
        </div>
      </div>
    </div>
  );
}

function IconButton({
  children,
  label,
  onClick,
  disabled,
  wide,
}: {
  children: React.ReactNode;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  wide?: boolean;
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={onClick}
      disabled={disabled}
      className={`flex h-7 ${wide ? "w-9 border border-line-strong bg-surface-2" : "w-7"} items-center justify-center rounded-md text-[13px] text-fg-2 transition-colors hover:bg-surface-3 hover:text-fg disabled:opacity-35 disabled:hover:bg-transparent`}
    >
      {children}
    </button>
  );
}

function Legend() {
  return (
    <div className="mt-1 flex flex-wrap items-center gap-x-5 gap-y-1 px-2 text-[12px] text-fg-3">
      <span className="flex items-center gap-1.5">
        <span className="h-0 w-5 border-t-2 border-st-done" /> All pod tasks done
      </span>
      <span className="flex items-center gap-1.5">
        <span className="h-0 w-5 border-t-2 border-fg-2" /> Post just sent (author&apos;s colour)
      </span>
      <span className="flex items-center gap-1.5">
        <span className="h-0 w-5 border-t-2 border-dashed border-st-progress" /> Waiting on
      </span>
      <span className="flex items-center gap-1.5">
        <span className="h-0 w-5 border-t-2 border-st-urgent" /> Escalated
      </span>
    </div>
  );
}

function CurrentPost({ message }: { message: SwarmMessage | undefined }) {
  if (!message) {
    return (
      <div className="rounded-md border border-line bg-surface-2 p-3 text-[12.5px] text-fg-3">
        Waiting for the Coordinator&apos;s plan...
      </div>
    );
  }
  return (
    <div
      className={`rounded-md border bg-surface-2 p-3 ${
        message.status === "ESCALATED" ? "border-st-urgent/50" : "border-line"
      }`}
    >
      <div className="flex items-start gap-2.5">
        <AgentBadge name={message.author} size={24} />
        <div className="min-w-0 flex-1">
          <div className="flex items-start justify-between gap-2">
            <Routing message={message} />
            <span className="shrink-0 text-[11.5px] tabular-nums text-fg-3">
              #{message.id} · {clock(message.ts)}
            </span>
          </div>
          <div className="mt-1 flex items-center gap-1.5">
            {message.task_id && <span className="font-mono text-[11px] text-fg-3">{message.task_id}</span>}
            {message.status && <StatusChip status={message.status} />}
          </div>
          <MessageText text={message.text} className="mt-1.5" />
        </div>
      </div>
      {hasDetails(message) && (
        <details className="mt-2" open={Boolean(message.payload?.critique) || message.kind === "submission"}>
          <summary className="cursor-pointer text-[12px] text-fg-3 hover:text-fg">
            {detailLabel(message)}
          </summary>
          <div className="mt-1.5 max-h-80 overflow-auto">
            <MessageDetails message={message} />
          </div>
        </details>
      )}
    </div>
  );
}

function TaskStrip({ snapshot }: { snapshot: ReturnType<typeof snapshotAt> }) {
  if (snapshot.tasks.length === 0) return null;
  return (
    <div className="rounded-md border border-line bg-surface-2">
      <div className="flex justify-between border-b border-line px-3 py-1.5 text-[12px] text-fg-3">
        <span className="font-medium text-fg-2">Tasks</span>
        <span>reviews used of {snapshot.maxAttempts}</span>
      </div>
      <div className="py-1">
        {snapshot.tasks.map((t) => (
          <div key={t.id} className="flex items-center gap-2.5 px-3 py-1 text-[12px] hover:bg-hover">
            <StatusChip status={t.status} withLabel={false} />
            <span className="w-6 font-mono text-fg-3">{t.id}</span>
            <span className="min-w-0 flex-1 truncate font-mono text-[11.5px] text-fg-2" title={t.ownedFiles.join(", ")}>
              {t.ownedFiles.join(", ")}
            </span>
            <span className="flex gap-0.5">
              {Array.from({ length: snapshot.maxAttempts }).map((_, i) => (
                <span
                  key={i}
                  className={`h-1.5 w-2.5 rounded-full ${
                    i >= t.attempts
                      ? "bg-surface-3"
                      : t.status === "ESCALATED"
                        ? "bg-st-urgent"
                        : t.status === "DONE" && i === t.attempts - 1
                          ? "bg-st-done"
                          : i === t.attempts - 1 && t.status === "IN_REVIEW"
                            ? "bg-st-review"
                            : "bg-st-progress"
                  }`}
                />
              ))}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
