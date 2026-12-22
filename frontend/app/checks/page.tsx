import type { Metadata } from "next";
import { Suspense } from "react";
import { ChecksView } from "@/components/checks/ChecksView";

export const metadata: Metadata = {
  title: "Folder checks | EquivGate",
};

/** Check a finished folder against the legacy code. Narrow enough to sit beside a chat, e.g. in River Pilot's browser tab. */
export default function ChecksPage() {
  return (
    <Suspense fallback={<p className="p-6 text-[13px] text-fg-3">Loading…</p>}>
      <ChecksView />
    </Suspense>
  );
}
