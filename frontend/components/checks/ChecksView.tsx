"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { decideRule, fetchCheck, fetchCheckProjects, fetchChecks, fetchDemoTokens, startCheck } from "@/lib/api";
import type { CheckProject, FolderCheck, FolderCheckSummary, RuleDecision } from "@/lib/types";
import { ago } from "../Shell";
import { errorText } from "../swarm/LiveAppBar";
import { Button, EmptyState, Notice, Panel, StatusIcon, cx } from "../ui";
import { CheckReport, outcomeOf } from "./CheckReport";

const FIELD =
  "h-8 w-full rounded-md border border-line-strong bg-sidebar px-2.5 text-[12.5px] text-fg placeholder:text-fg-4";

const folderName = (path: string) => path.split("/").filter(Boolean).pop() ?? path;

/** Move to another check without a page load; useSearchParams follows. */
function openCheck(checkId: string) {
  window.history.pushState(null, "", `/checks?check=${encodeURIComponent(checkId)}`);
}

export function ChecksView() {
  const params = useSearchParams();
  const checkId = params.get("check");
  const latest = params.get("latest"); // a folder: show its newest check (our River Pilot build links here)
  const [token, setToken] = useState<string | null>(null);
  const [officer, setOfficer] = useState<string | null>(null);
  const [deciding, setDeciding] = useState(false);
  const [projects, setProjects] = useState<CheckProject[]>([]);
  const [history, setHistory] = useState<FolderCheckSummary[] | null>(null);
  const [check, setCheck] = useState<FolderCheck | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  // A link can fill the form in (?folder=…&project=…), but only a click starts a check.
  const [folder, setFolder] = useState(params.get("folder") ?? "");
  const [project, setProject] = useState(params.get("project") ?? "");
  const [entry, setEntry] = useState(params.get("entry") ?? "");
  const [legacy, setLegacy] = useState(params.get("legacy") ?? "");

  useEffect(() => {
    let stopped = false;
    fetchDemoTokens()
      .then(async (tokens) => {
        const auth = tokens.engineer.token;
        const [found, past] = await Promise.all([fetchCheckProjects(auth), fetchChecks(auth)]);
        if (stopped) return;
        setToken(auth);
        setOfficer(tokens.compliance_officer.token);
        setProjects(found);
        setHistory(past);
        setProject((chosen) => chosen || (found.find((p) => p.active) ?? found[0])?.id || "");
      })
      .catch((err) => !stopped && setError(`Could not reach EquivGate's API: ${errorText(err)}`));
    return () => {
      stopped = true;
    };
  }, []);

  useEffect(() => {
    if (!token || !latest || checkId) return;
    let stopped = false;
    fetchChecks(token, 1, latest)
      .then(([newest]) => {
        if (stopped) return;
        if (newest) window.history.replaceState(null, "", `/checks?check=${encodeURIComponent(newest.check_id)}`);
        else setError(`${latest} has not been checked yet.`);
      })
      .catch((err) => !stopped && setError(errorText(err)));
    return () => {
      stopped = true;
    };
  }, [token, latest, checkId]);

  // Load the check in the address, and keep asking while it runs.
  useEffect(() => {
    if (!token || !checkId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      try {
        const next = await fetchCheck(checkId, token);
        if (stopped) return;
        setCheck(next);
        setError(null);
        if (next.status === "RUNNING") timer = setTimeout(load, 1000);
        else {
          const past = await fetchChecks(token);
          if (!stopped) setHistory(past);
        }
      } catch (err) {
        if (stopped) return;
        setError(errorText(err));
        timer = setTimeout(load, 5000);
      }
    };
    load();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [token, checkId]);

  const start = useCallback(
    async (body: { folder: string; project: string; entry?: string | null; legacy?: string | null }) => {
      if (!token) return;
      setStarting(true);
      setError(null);
      try {
        const started = await startCheck(token, {
          folder: body.folder,
          project: body.project,
          ...(body.entry ? { entry: body.entry } : {}),
          ...(body.legacy ? { legacy: body.legacy } : {}),
        });
        setCheck(started);
        setHistory((past) => [started, ...(past ?? [])]);
        openCheck(started.check_id);
      } catch (err) {
        setError(errorText(err));
      } finally {
        setStarting(false);
      }
    },
    [token]
  );

  const decide = async (ruleId: string, decision: RuleDecision) => {
    if (!officer || !check) return;
    setDeciding(true);
    setError(null);
    try {
      await decideRule(check.check_id, ruleId, decision, officer);
      await start(check); // judge the code by it
    } catch (err) {
      setError(errorText(err));
    } finally {
      setDeciding(false);
    }
  };

  const shown = check && check.check_id === checkId ? check : null;
  const running = shown?.status === "RUNNING";

  return (
    <div className="min-h-screen bg-app text-fg">
      <header className="sticky top-0 z-20 flex h-11 items-center gap-2 border-b border-line bg-app/90 px-4 backdrop-blur">
        <span className="flex h-5 w-5 items-center justify-center rounded-[5px] bg-accent text-[11px] font-bold text-white">E</span>
        <span className="text-[13px] font-semibold">EquivGate</span>
        <span className="text-fg-4">›</span>
        <h1 className="text-[13px]">Folder checks</h1>
        <Link href="/" className="ml-auto text-[12px] text-fg-3 hover:text-fg">
          Runs
        </Link>
      </header>

      <main className="mx-auto flex max-w-3xl flex-col gap-3 p-3">
        {error && <Notice tone="warn">{error}</Notice>}

        <Panel title="Check a folder">
          <form
            className="flex flex-col gap-3 p-4"
            onSubmit={(e) => {
              e.preventDefault();
              start({ folder: folder.trim(), project, entry: entry.trim(), legacy: legacy.trim() });
            }}
          >
            <label className="flex flex-col gap-1 text-[12px] text-fg-3">
              Folder with the new code
              <input className={cx(FIELD, "font-mono")} value={folder} onChange={(e) => setFolder(e.target.value)}
                     placeholder="/full/path/to/folder" spellCheck={false} required />
            </label>
            <label className="flex flex-col gap-1 text-[12px] text-fg-3">
              Legacy project to compare with
              <select className={FIELD} value={project} onChange={(e) => setProject(e.target.value)}>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.title}
                  </option>
                ))}
              </select>
            </label>
            <details className="text-[12px] text-fg-3" open={Boolean(entry || legacy) || undefined}>
              <summary className="cursor-pointer select-none hover:text-fg-2">Options</summary>
              <div className="mt-2 flex flex-col gap-3">
                <label className="flex flex-col gap-1">
                  Function to call (found by name if left empty)
                  <input className={cx(FIELD, "font-mono")} value={entry} onChange={(e) => setEntry(e.target.value)}
                         placeholder="modern/entrypoint.py:run" spellCheck={false} />
                </label>
                <label className="flex flex-col gap-1">
                  Old code inside that folder, to leave out
                  <input className={cx(FIELD, "font-mono")} value={legacy} onChange={(e) => setLegacy(e.target.value)}
                         placeholder="legacy" spellCheck={false} />
                </label>
              </div>
            </details>
            <div>
              <Button type="submit" variant="primary" disabled={!token || !project || starting || running}>
                {starting || running ? "Checking…" : "Check"}
              </Button>
            </div>
          </form>
        </Panel>

        {checkId && !shown && !error && <EmptyState>Loading {checkId}…</EmptyState>}
        {shown && (
          <CheckReport
            check={shown}
            deciding={deciding}
            onDecide={decide}
            actions={
              !running && (
                <Button size="xs" disabled={starting} onClick={() => start(shown)}
                        title="Checks the folder as it is now, with new hidden cases">
                  Check again
                </Button>
              )
            }
          />
        )}

        <Panel title="Earlier checks">
          {history === null ? (
            <EmptyState>{error ? "Not available." : "Loading…"}</EmptyState>
          ) : history.length === 0 ? (
            <EmptyState>No checks yet.</EmptyState>
          ) : (
            <ul className="divide-y divide-line">
              {history.map((h) => {
                const outcome = outcomeOf(h);
                return (
                  <li key={h.check_id}>
                    <button
                      type="button"
                      onClick={() => openCheck(h.check_id)}
                      aria-current={h.check_id === checkId ? "true" : undefined}
                      title={h.folder}
                      className={cx(
                        "flex w-full items-center gap-2.5 px-4 py-2 text-left hover:bg-hover",
                        h.check_id === checkId && "bg-surface-3"
                      )}
                    >
                      <StatusIcon kind={outcome.kind} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12.5px] text-fg">{folderName(h.folder)}</span>
                        <span className="block truncate text-[11.5px] text-fg-3">
                          {outcome.short} · {projects.find((p) => p.id === h.project)?.title ?? h.project}
                        </span>
                      </span>
                      <span className="shrink-0 text-[11px] text-fg-3">{ago(h.created_at)}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </Panel>
      </main>
    </div>
  );
}
