"use client";

import { useState } from "react";
import type { CutoverCertificateResponse } from "@/lib/types";
import { Button, Segmented, StatusIcon } from "./ui";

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

  const signed = Boolean(certificate.json.signature);
  const verified = Boolean(certificate.verification?.ok);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-[2px]" role="dialog" aria-modal="true">
      <div className="flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-line-strong bg-surface shadow-2xl">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-2.5">
          <div className="flex min-w-0 items-center gap-2" title={certificate.verification?.problems?.join("\n") || undefined}>
            <StatusIcon kind={!signed ? "progress" : verified ? "done" : "urgent"} />
            <span className="text-[13px] font-medium text-fg">
              {!signed ? "Unsigned preview" : verified ? "Cutover certificate · verified" : "Cutover certificate · verification failed"}
            </span>
            <span className="truncate font-mono text-[12px] text-fg-3">{certificate.json.run_id}</span>
          </div>
          <div className="flex items-center gap-1.5">
            <Segmented
              label="Format"
              value={format}
              onChange={setFormat}
              options={[
                { value: "markdown", label: "Markdown" },
                { value: "json", label: "JSON" },
              ]}
            />
            <Button variant="primary" onClick={handleDownload}>
              Export .{format === "markdown" ? "md" : "json"}
            </Button>
            <Button variant="ghost" onClick={onClose} aria-label="Close">
              ✕
            </Button>
          </div>
        </div>
        <div className="overflow-auto bg-sidebar p-4">
          <pre className="whitespace-pre-wrap font-mono text-[12px] leading-relaxed text-fg-2">{content}</pre>
        </div>
      </div>
    </div>
  );
}
