"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { SwarmMessage, SwarmSample } from "@/lib/types";
import { cx, EmptyState } from "../ui";
import { StatusChip } from "./parts";
import type { SwarmSnapshot } from "./model";

interface ContractFunction {
  name: string;
  legacy_name?: string;
  signature?: string;
  legacy_signature?: string;
}

interface TaskCode {
  id: string;
  title: string;
  status: string;
  legacyFile: string;
  legacySource: string;
  modernFile: string;
  modernSource: string | null;
  modernFrom: string; // which board message the modern code comes from
  functions: ContractFunction[];
  isEntry: boolean;
  isApp: boolean;
}

/** Lines [start, end] (1-based, inclusive) of a function's definition, or null when it cannot be found. */
export function findFunction(source: string, name: string, language: string): [number, number] | null {
  if (!name) return null;
  const lines = source.split("\n");
  const esc = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  if (language === "python") {
    const head = new RegExp(`^(\\s*)(async\\s+)?def\\s+${esc}\\s*\\(`);
    const start = lines.findIndex((l) => head.test(l));
    if (start < 0) return null;
    const indent = (lines[start].match(/^\s*/) ?? [""])[0].length;
    let end = start;
    let open = 0; // brackets of a multi-line signature
    for (let i = start; i < lines.length; i++) {
      const line = lines[i];
      if (i > start && open === 0 && line.trim() && (line.match(/^\s*/) ?? [""])[0].length <= indent) break;
      for (const ch of line) open += ch === "(" || ch === "[" || ch === "{" ? 1 : ch === ")" || ch === "]" || ch === "}" ? -1 : 0;
      open = Math.max(0, open);
      if (line.trim()) end = i;
    }
    return [start + 1, end + 1];
  }
  const heads = [
    new RegExp(`\\bfunction\\s*\\*?\\s*${esc}\\s*\\(`),
    new RegExp(`\\b${esc}\\s*[:=]\\s*(async\\s*)?(function\\b|\\([^)]*\\)\\s*=>|\\w+\\s*=>)`),
    new RegExp(`^\\s*(?:(?:public|private|protected|static|final|synchronized|abstract)\\s+)*[\\w<>\\[\\],.?\\s]+\\s+${esc}\\s*\\([^;]*$`),
    new RegExp(`^\\s*(async\\s+)?${esc}\\s*\\([^)]*\\)\\s*\\{`),
  ];
  const start = lines.findIndex((l) => !/^\s*(\/\/|\*|return\b)/.test(l) && heads.some((re) => re.test(l)));
  if (start < 0) return null;
  let depth = 0;
  let opened = false;
  for (let i = start; i < lines.length; i++) {
    const code = lines[i].replace(/(["'`])(?:\\.|(?!\1).)*\1/g, '""').replace(/\/\/.*$/, "");
    for (const ch of code) {
      if (ch === "{") {
        depth += 1;
        opened = true;
      } else if (ch === "}") {
        depth -= 1;
      }
    }
    if (opened && depth <= 0) return [start + 1, i + 1];
    if (!opened && i > start + 3) break; // an arrow function without a body block: just its first lines
  }
  return [start + 1, Math.min(lines.length, start + 1)];
}

function languageOf(path: string): string {
  if (path.endsWith(".py")) return "python";
  if (path.endsWith(".java")) return "java";
  return "javascript";
}

function tasksWithCode(messages: SwarmMessage[], snapshot: SwarmSnapshot): TaskCode[] {
  const out: TaskCode[] = [];
  for (const t of snapshot.tasks) {
    let assignment: SwarmMessage | undefined;
    let modern: SwarmMessage | undefined;
    for (const m of messages) {
      if (m.task_id !== t.id) continue;
      if (m.kind === "assignment") assignment = m;
      // The DONE files win; until there are some, the latest submission.
      if (m.kind === "verdict" && m.payload.files) modern = m;
      else if ((m.kind === "submission" || m.kind === "escalation") && m.payload.files && modern?.kind !== "verdict") modern = m;
    }
    if (!assignment) continue;
    const task = assignment.payload.task as {
      legacy_files: string[];
      owned_files: string[];
      is_entry: boolean;
      contract: Record<string, unknown>;
    };
    const sources = (assignment.payload.legacy_sources ?? {}) as Record<string, string>;
    const legacyFile = task.legacy_files[0] ?? Object.keys(sources)[0] ?? "";
    const modernFile = task.owned_files[0] ?? "";
    const contract = task.contract ?? {};
    const isApp = Boolean(contract.app);
    let functions = (contract.functions ?? []) as ContractFunction[];
    if (task.is_entry && contract.entrypoint) {
      functions = [{
        name: String(contract.entrypoint),
        legacy_name: String(contract.legacy_entrypoint ?? ""),
        signature: String(contract.signature ?? ""),
      }];
    } else if (isApp) {
      functions = [{ name: "handle_request", legacy_name: "createServer" }, { name: "serve", legacy_name: "" }];
    }
    const files = (modern?.payload.files ?? {}) as Record<string, string>;
    out.push({
      id: t.id, title: t.title, status: t.status, legacyFile, legacySource: sources[legacyFile] ?? "",
      modernFile, modernSource: files[modernFile] ?? null,
      modernFrom: modern ? (modern.kind === "verdict" ? "verified (DONE)" : `attempt ${modern.payload.attempt ?? "?"}, not verified`) : "",
      functions, isEntry: task.is_entry, isApp,
    });
  }
  return out;
}

function latestSamples(messages: SwarmMessage[]): { samples: Record<string, SwarmSample[]>; entryCases: number | null; webRequests: number | null } {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m.kind === "reference") {
      const p = m.payload as { samples?: Record<string, SwarmSample[]>; entry_cases?: number; cases?: number; web_requests?: number };
      return { samples: p.samples ?? {}, entryCases: p.entry_cases ?? p.cases ?? null, webRequests: p.web_requests ?? null };
    }
  }
  return { samples: {}, entryCases: null, webRequests: null };
}

function CodePane({ title, subtitle, source, language, range }: {
  title: string;
  subtitle?: string;
  source: string | null;
  language: string;
  range: [number, number] | null;
}) {
  const box = useRef<HTMLDivElement>(null);
  const lines = useMemo(() => (source ?? "").split("\n"), [source]);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const first = el.querySelector<HTMLElement>("[data-hit='1']");
    el.scrollTop = first ? Math.max(0, first.offsetTop - 12) : 0;
  }, [range, source]);
  return (
    <div className="flex min-w-0 flex-1 flex-col border-line first:border-r">
      <div className="flex items-baseline justify-between gap-2 border-b border-line bg-surface-2 px-3 py-1.5">
        <span className="truncate font-mono text-[12px] text-fg">{title}</span>
        <span className="shrink-0 text-[11px] text-fg-3">
          {language}
          {subtitle ? ` · ${subtitle}` : ""}
          {range ? ` · lines ${range[0]}–${range[1]}` : ""}
        </span>
      </div>
      {source === null ? (
        <EmptyState>No submission yet.</EmptyState>
      ) : (
        <div ref={box} className="relative h-[460px] overflow-auto bg-sidebar font-mono text-[11.5px] leading-[18px]">
          {lines.map((line, i) => {
            const n = i + 1;
            const hit = range !== null && n >= range[0] && n <= range[1];
            return (
              <div key={n} data-hit={hit && n === range?.[0] ? "1" : undefined} className={cx("flex", hit && "bg-accent-soft")}>
                <span className={cx("w-10 shrink-0 select-none pr-2 text-right", hit ? "text-fg-2" : "text-fg-4")}>{n}</span>
                <span className={cx("whitespace-pre pr-4", hit ? "text-fg" : range ? "text-fg-3" : "text-fg-2")}>{line || " "}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** Legacy and modern code of one task side by side, a function highlighted in both, with its recorded calls. */
export function CodeCompare({ messages, snapshot }: { messages: SwarmMessage[]; snapshot: SwarmSnapshot }) {
  const tasks = useMemo(() => tasksWithCode(messages, snapshot), [messages, snapshot]);
  const { samples, entryCases, webRequests } = useMemo(() => latestSamples(messages), [messages]);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [fnName, setFnName] = useState<string | null>(null);
  const task = tasks.find((t) => t.id === taskId) ?? tasks[0];
  const fn = task?.functions.find((f) => f.name === fnName) ?? task?.functions[0] ?? null;

  if (!task) return <EmptyState>No tasks have been assigned yet.</EmptyState>;

  const legacyLanguage = languageOf(task.legacyFile);
  const legacyRange = fn ? findFunction(task.legacySource, fn.legacy_name || fn.name, legacyLanguage) : null;
  const modernRange = fn && task.modernSource ? findFunction(task.modernSource, fn.name, "python") : null;
  const calls = (samples[task.legacyFile] ?? []).filter((s) => !fn || s.function === fn.name);
  const fileSamples = samples[task.legacyFile] ?? [];

  return (
    <div className="flex max-h-[760px] flex-col">
      <div className="flex flex-wrap items-center gap-1 border-b border-line px-3 py-2">
        {tasks.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => {
              setTaskId(t.id);
              setFnName(null);
            }}
            className={cx(
              "inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-[12px]",
              t.id === task.id ? "bg-surface-3 text-fg" : "text-fg-3 hover:bg-hover hover:text-fg-2"
            )}
            title={t.title}
          >
            <StatusChip status={t.status} withLabel={false} />
            <span className="font-mono">{t.id}</span>
            <span className="max-w-[180px] truncate font-mono text-[11.5px]">{t.modernFile}</span>
          </button>
        ))}
      </div>

      {task.functions.length > 0 && (
        <div className="flex flex-wrap items-center gap-1 border-b border-line px-3 py-1.5">
          <span className="mr-1 text-[11.5px] text-fg-3">Function</span>
          {task.functions.map((f) => {
            const recorded = fileSamples.filter((s) => s.function === f.name).length;
            return (
              <button
                key={f.name}
                type="button"
                onClick={() => setFnName(f.name)}
                className={cx(
                  "inline-flex h-6 items-center gap-1.5 rounded px-2 font-mono text-[11.5px]",
                  f.name === fn?.name ? "bg-accent-soft text-fg" : "text-fg-3 hover:bg-hover hover:text-fg-2"
                )}
                title={f.legacy_name ? `legacy ${f.legacy_name} → ${f.name}` : f.name}
              >
                {f.name}
                {recorded > 0 && <span className="font-sans text-[10.5px] text-fg-4">{recorded}</span>}
              </button>
            );
          })}
        </div>
      )}

      <div className="flex min-h-0">
        <CodePane title={`legacy/${task.legacyFile}`} source={task.legacySource} language={legacyLanguage}
                  range={legacyRange} />
        <CodePane title={task.modernFile} subtitle={task.modernFrom} source={task.modernSource} language="python"
                  range={modernRange} />
      </div>

      <div className="max-h-[220px] overflow-y-auto border-t border-line">
        <div className="sticky top-0 border-b border-line bg-surface-2 px-3 py-1.5 text-[12px] font-medium text-fg-2">
          Recorded legacy calls{fn ? <span className="font-mono font-normal text-fg-3"> · {fn.name}</span> : null}
        </div>
        {task.isApp ? (
          <EmptyState>
            The server is checked by replaying {webRequests ?? "the"} recorded browser requests: same status, headers,
            JSON body and database rows as the legacy server.
          </EmptyState>
        ) : task.isEntry ? (
          <EmptyState>
            The entry point is checked by replaying {entryCases ?? "the"} training cases with every other module
            stubbed from the legacy recording.
          </EmptyState>
        ) : calls.length === 0 ? (
          <EmptyState>
            {fileSamples.length === 0
              ? "No recorded calls for this file (or this run was recorded before samples were kept)."
              : "The training cases never call this function directly."}
          </EmptyState>
        ) : (
          <ul className="divide-y divide-line">
            {calls.map((s, i) => (
              <li key={i} className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-start gap-2 px-3 py-1.5 font-mono text-[11.5px]">
                <span className="break-all text-fg-2">{s.call}</span>
                <span className="text-fg-4">→</span>
                <span className="break-all text-fg">
                  {s.result}
                  {s.state && <span className="ml-2 font-sans text-[10.5px] text-fg-3">+ database rows</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
