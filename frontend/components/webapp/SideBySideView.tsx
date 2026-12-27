"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { errorText, fetchDemoTokens, fetchWorkspaceApp, startWorkspaceApp, stopWorkspaceApp } from "@/lib/api";
import type { WorkspaceAppInfo, WorkspaceAppServer } from "@/lib/types";
import { Button, cx } from "../ui";

function Frame({ label, server, tone }: { label: string; server: WorkspaceAppServer; tone: string }) {
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col border-line first:border-r">
      <div className="flex items-center justify-between gap-2 border-b border-line bg-surface-2 px-3 py-1.5 text-[12px]">
        <span className="flex items-center gap-2">
          <span className={cx("h-1.5 w-1.5 rounded-full", server.alive ? tone : "bg-st-urgent")} />
          <span className="font-medium text-fg">{label}</span>
          <span className="font-mono text-fg-3">:{server.port}</span>
          {!server.alive && <span className="text-st-urgent">stopped</span>}
        </span>
        <a href={server.url} target="_blank" rel="noreferrer" className="text-fg-3 hover:text-fg">
          Open in a tab ↗
        </a>
      </div>
      <iframe title={label} src={server.url} className="min-h-0 w-full flex-1 bg-white" />
    </div>
  );
}

/** Full-tab view of a run's legacy and migrated apps, opened from the console's Web app bar. */
export function SideBySideView() {
  const runId = useSearchParams().get("run");
  const [token, setToken] = useState<string | null>(null);
  const [info, setInfo] = useState<WorkspaceAppInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let stopped = false;
    fetchDemoTokens()
      .then((tokens) => !stopped && setToken(tokens.engineer.token))
      .catch((err) => !stopped && setError(`Backend unreachable: ${errorText(err)}`));
    return () => {
      stopped = true;
    };
  }, []);

  const refresh = useCallback(async () => {
    if (!runId || !token) return;
    try {
      setInfo(await fetchWorkspaceApp(runId, token));
    } catch (err) {
      setError(errorText(err));
    }
  }, [runId, token]);

  useEffect(() => {
    if (!runId || !token) return;
    let stopped = false;
    fetchWorkspaceApp(runId, token)
      .then((next) => !stopped && setInfo(next))
      .catch((err) => !stopped && setError(errorText(err)));
    return () => {
      stopped = true;
    };
  }, [runId, token]);

  useEffect(() => {
    if (!info?.launch) return;
    const timer = setInterval(refresh, 5000); // notice a server that exits
    return () => clearInterval(timer);
  }, [info?.launch, refresh]);

  const act = async (fn: (run: string, auth: string) => Promise<unknown>) => {
    if (!runId || !token) return;
    setBusy(true);
    setError(null);
    try {
      await fn(runId, token);
    } catch (err) {
      setError(errorText(err));
    }
    await refresh();
    setBusy(false);
  };

  const launch = info?.launch ?? null;
  let notice: string | null = null;
  if (!runId) notice = "No run given. Open this page from a run's Web app bar in the console.";
  else if (info && !info.available) notice = info.reason ?? "This run has no web app to run.";
  else if (info && !info.dev && !launch) notice = "Running the app from the console is available in dev only.";

  return (
    <div className="flex h-screen flex-col bg-surface">
      <header className="flex items-center gap-3 border-b border-line px-4 py-2 text-[12.5px]">
        <span className="font-medium text-fg">Legacy and migrated app</span>
        {runId && <span className="font-mono text-fg-3">{runId}</span>}
        <span className="ml-auto flex items-center gap-1.5">
          {runId && (
            <a href={`/?run=${encodeURIComponent(runId)}`} className="px-2 text-fg-3 hover:text-fg">
              Back to the console
            </a>
          )}
          {launch?.running ? (
            <Button size="xs" disabled={busy} onClick={() => act(stopWorkspaceApp)}>
              {busy ? "Stopping…" : "Stop"}
            </Button>
          ) : info?.available && info.dev ? (
            <Button size="xs" variant="primary" disabled={busy} onClick={() => act(startWorkspaceApp)}
                    title="Starts the migrated app from this run's workspace and the legacy app, each on its own copy of the database">
              {busy ? "Starting…" : "Run side by side"}
            </Button>
          ) : null}
        </span>
      </header>
      {error && <div className="border-b border-line px-4 py-2 text-[12px] whitespace-pre-wrap text-st-urgent">{error}</div>}
      {launch ? (
        <div className="flex min-h-0 flex-1">
          <Frame label="Legacy" server={launch.legacy} tone="bg-fg-3" />
          <Frame label={`Migrated · ${info?.modern_module ?? "Python"}`} server={launch.modern} tone="bg-st-done" />
        </div>
      ) : (
        <p className="p-6 text-[13px] text-fg-3">
          {notice ?? (info ? "The apps are not running. Start them with Run side by side." : "Loading…")}
        </p>
      )}
    </div>
  );
}
