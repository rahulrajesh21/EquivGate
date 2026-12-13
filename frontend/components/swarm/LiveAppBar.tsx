"use client";

import { useCallback, useEffect, useState } from "react";
import { ApiError, fetchWorkspaceApp, startWorkspaceApp, stopWorkspaceApp } from "@/lib/api";
import type { SmokeReport, SwarmMessage, WorkspaceAppInfo, WorkspaceAppServer } from "@/lib/types";
import { Button, cx } from "../ui";

const SMOKE_STYLE: Record<SmokeReport["status"], { label: string; dot: string }> = {
  passed: { label: "Browser smoke check passed", dot: "bg-st-done" },
  failed: { label: "Browser smoke check failed", dot: "bg-st-urgent" },
  script_broken: { label: "Browser smoke check inconclusive", dot: "bg-st-progress" },
  skipped: { label: "Browser smoke check skipped", dot: "bg-fg-4" },
};

export function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    try {
      return String(JSON.parse(err.body).detail ?? err.body);
    } catch {
      return err.body;
    }
  }
  return err instanceof Error ? err.message : String(err);
}

export function Frame({ label, server, tone, fill }: {
  label: string;
  server: WorkspaceAppServer;
  tone: string;
  fill: boolean;
}) {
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
      {/* Only the height changes when going full screen, so the iframe keeps its page and state. */}
      <iframe title={label} src={server.url} className={cx("w-full bg-white", fill ? "min-h-0 flex-1" : "h-[620px]")} />
    </div>
  );
}

/** Opens /side-by-side for this run in a new tab: both apps, filling the whole tab. */
function NewTabLink({ runId }: { runId: string }) {
  return (
    <a href={`/side-by-side?run=${encodeURIComponent(runId)}`} target="_blank" rel="noreferrer"
       title="Open both apps side by side in a new tab, filling the whole tab"
       className="inline-flex h-6 items-center rounded-md border border-line-strong bg-surface-2 px-2 text-[12px] font-medium whitespace-nowrap text-fg transition-colors hover:bg-surface-3">
      Open in new tab ↗
    </a>
  );
}

/** Run the migrated web app from the run workspace next to the legacy app (dev only), plus the smoke result. */
export function LiveAppBar({ runId, token, messages, live }: {
  runId: string;
  token: string;
  messages: SwarmMessage[];
  live: boolean;
}) {
  const [info, setInfo] = useState<WorkspaceAppInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fullScreen, setFullScreen] = useState(false);
  const smokeMessage = [...messages].reverse().find((m) => m.kind === "smoke");
  const smoke = (smokeMessage?.payload as { smoke?: SmokeReport } | undefined)?.smoke ?? null;
  const integrated = messages.some((m) => m.kind === "integration");

  const refresh = useCallback(async () => {
    try {
      setInfo(await fetchWorkspaceApp(runId, token));
    } catch (err) {
      setError(errorText(err));
    }
  }, [runId, token]);

  useEffect(() => {
    if (!integrated) return;
    let stopped = false;
    fetchWorkspaceApp(runId, token)
      .then((next) => !stopped && setInfo(next))
      .catch((err) => !stopped && setError(errorText(err)));
    return () => {
      stopped = true;
    };
  }, [integrated, live, runId, token]);

  const running = info?.launch?.running ?? false;
  const launched = Boolean(info?.launch);
  const expanded = fullScreen && launched;

  useEffect(() => {
    if (!expanded) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setFullScreen(false);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden"; // the page behind must not scroll under the overlay
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
    };
  }, [expanded]);
  useEffect(() => {
    if (!info?.launch) return;
    const timer = setInterval(refresh, 5000); // notice a server that exits
    return () => clearInterval(timer);
  }, [info?.launch, refresh]);

  if (!integrated || !info || (!info.available && !smoke)) return null;

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(errorText(err));
    }
    await refresh();
    setBusy(false);
  };

  return (
    <div className="border-b border-line">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-2 text-[12.5px]">
        <span className="font-medium text-fg">Web app</span>
        {smoke && (
          <span className="flex min-w-0 items-center gap-1.5 text-fg-2" title={smokeMessage?.text}>
            <span className={cx("h-1.5 w-1.5 shrink-0 rounded-full", SMOKE_STYLE[smoke.status].dot)} />
            {SMOKE_STYLE[smoke.status].label}
            {smoke.status === "passed" && smoke.steps ? (
              <span className="text-fg-3">· {smoke.steps} steps, same text as legacy</span>
            ) : smoke.reason ? (
              <span className="truncate text-fg-3">· {smoke.reason}</span>
            ) : null}
          </span>
        )}
        <span className="ml-auto flex items-center gap-1.5">
          {!info.available ? (
            <span className="text-fg-3">{info.reason}</span>
          ) : !info.dev ? (
            <span className="text-fg-3">Running the app from the console is available in dev only.</span>
          ) : running ? (
            <>
              <NewTabLink runId={runId} />
              <Button size="xs" onClick={() => setFullScreen(true)} title="Show both apps across the whole window">
                Full screen
              </Button>
              <Button size="xs" disabled={busy} onClick={() => act(() => stopWorkspaceApp(runId, token))}>
                Stop
              </Button>
            </>
          ) : (
            <Button size="xs" variant="primary" disabled={busy}
                    onClick={() => act(() => startWorkspaceApp(runId, token))}
                    title="Starts the migrated app from this run's workspace and the legacy app, each on its own copy of the database">
              {busy ? "Starting…" : "Run side by side"}
            </Button>
          )}
        </span>
      </div>
      {error && <div className="px-4 pb-2 text-[12px] whitespace-pre-wrap text-st-urgent">{error}</div>}
      {info.launch && (
        // One element in both modes (only its classes change), so React keeps the iframes and their state.
        <div
          className={cx("flex flex-col", expanded ? "fixed inset-0 z-50 bg-surface" : "border-t border-line")}
          role={expanded ? "dialog" : undefined}
          aria-modal={expanded ? true : undefined}
          aria-label={expanded ? "Legacy and migrated app side by side" : undefined}
        >
          {expanded && (
            <div className="flex items-center gap-3 border-b border-line px-4 py-2 text-[12.5px]">
              <span className="font-medium text-fg">Legacy and migrated app</span>
              <span className="font-mono text-fg-3">{runId}</span>
              <span className="ml-auto flex items-center gap-1.5">
                <span className="text-fg-3">Esc to exit</span>
                <Button size="xs" onClick={() => setFullScreen(false)}>Exit full screen</Button>
                <Button size="xs" disabled={busy} onClick={() => {
                  setFullScreen(false);
                  void act(() => stopWorkspaceApp(runId, token));
                }}>
                  Stop
                </Button>
              </span>
            </div>
          )}
          <div className={cx("flex", expanded && "min-h-0 flex-1")}>
            <Frame label="Legacy" server={info.launch.legacy} tone="bg-fg-3" fill={expanded} />
            <Frame label={`Migrated · ${info.modern_module ?? "Python"}`} server={info.launch.modern}
                   tone="bg-st-done" fill={expanded} />
          </div>
          {!expanded && (
            <p className="border-t border-line px-4 py-1.5 text-[11.5px] text-fg-3">
              Each app has its own copy of the baseline database, so changes in one never show in the other. Stop
              frees both ports and deletes the copies.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
