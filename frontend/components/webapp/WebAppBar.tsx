"use client";

import { useEffect, useState } from "react";
import { fetchWorkspaceApp } from "@/lib/api";

/** Shown when a run's new code is a web app: opens the old and the new app next to each other in a new tab. */
export function WebAppBar({ runId, token }: { runId: string; token: string }) {
  const [available, setAvailable] = useState(false);

  useEffect(() => {
    let stopped = false;
    fetchWorkspaceApp(runId, token)
      .then((info) => !stopped && setAvailable(info.available))
      .catch(() => !stopped && setAvailable(false));
    return () => {
      stopped = true;
    };
  }, [runId, token]);

  if (!available) return null;
  return (
    <div className="flex items-center justify-between rounded-lg border border-line bg-surface px-4 py-2 text-[12.5px]">
      <span className="font-medium text-fg">Web app</span>
      <a href={`/side-by-side?run=${encodeURIComponent(runId)}`} target="_blank" rel="noreferrer"
         className="inline-flex h-6 items-center rounded-md border border-line-strong bg-surface-2 px-2 text-[12px] font-medium whitespace-nowrap text-fg transition-colors hover:bg-surface-3">
        Old and new app side by side ↗
      </a>
    </div>
  );
}
