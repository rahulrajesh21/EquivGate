"use client";

import { useState } from "react";
import type { CutoverCertificateResponse } from "@/lib/types";

interface CertificateModalProps {
  certificate: CutoverCertificateResponse | null;
  onClose: () => void;
}

export function CertificateModal({ certificate, onClose }: CertificateModalProps) {
  const [format, setFormat] = useState<"markdown" | "json">("markdown");

  if (!certificate) return null;

  const content =
    format === "markdown"
      ? certificate.markdown
      : JSON.stringify(certificate.json, null, 2);

  function handleDownload() {
    const ext = format === "markdown" ? "md" : "json";
    const mime = format === "markdown" ? "text/markdown" : "application/json";
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `equivgate-certificate-${certificate!.json.run_id}.${ext}`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4">
      <div className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-lg border border-[#1e2638] bg-[#0b0e14]">
        <div className="flex items-center justify-between border-b border-[#1e2638] px-4 py-3">
          <div
            className={`font-mono text-xs font-semibold uppercase ${
              !certificate.json.signature
                ? "text-amber-300"
                : certificate.verification?.ok
                  ? "text-emerald-300"
                  : "text-rose-300"
            }`}
            title={certificate.verification?.problems?.join("\n") || undefined}
          >
            {!certificate.json.signature
              ? "Unsigned Preview"
              : certificate.verification?.ok
                ? "Signed Cutover Certificate · Verified"
                : "Signed Cutover Certificate · Verification Failed"}{" "}
            — {certificate.json.run_id}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setFormat("markdown")}
              className={`rounded px-2 py-1 font-mono text-[11px] ${
                format === "markdown"
                  ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                  : "text-slate-400"
              }`}
            >
              Markdown
            </button>
            <button
              type="button"
              onClick={() => setFormat("json")}
              className={`rounded px-2 py-1 font-mono text-[11px] ${
                format === "json"
                  ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                  : "text-slate-400"
              }`}
            >
              JSON
            </button>
            <button
              type="button"
              onClick={handleDownload}
              className="rounded border border-emerald-500/50 bg-emerald-500/15 px-2.5 py-1 font-mono text-[11px] text-emerald-300 hover:bg-emerald-500/25"
            >
              Export .{format === "markdown" ? "md" : "json"}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-[#1e2638] px-2.5 py-1 font-mono text-[11px] text-slate-300 hover:border-slate-500"
            >
              Close
            </button>
          </div>
        </div>
        <div className="overflow-auto p-4">
          <pre className="whitespace-pre-wrap font-mono text-xs text-slate-200">{content}</pre>
        </div>
      </div>
    </div>
  );
}
