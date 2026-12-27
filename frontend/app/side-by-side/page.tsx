import type { Metadata } from "next";
import { Suspense } from "react";
import { SideBySideView } from "@/components/webapp/SideBySideView";

export const metadata: Metadata = {
  title: "Side by side | EquivGate",
};

/** The legacy and migrated apps of one run (?run=<id>), filling the whole tab. */
export default function SideBySidePage() {
  return (
    <Suspense fallback={<p className="p-6 text-[13px] text-fg-3">Loading…</p>}>
      <SideBySideView />
    </Suspense>
  );
}
