"use client";

import { useMemo, useState } from "react";
import { Check, Copy, FileCode2, FileText, Terminal, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { EvidenceSnapshotRecord } from "@/lib/types";
import { cn, formatShortDate } from "@/lib/utils";

interface EvidenceDrawerProps {
  open: boolean;
  evidenceId: string | null;
  evidenceMap: Record<string, EvidenceSnapshotRecord>;
  onSelectEvidence: (evidenceId: string) => void;
  onClose: () => void;
}

function renderJsonLine(line: string, idx: number) {
  // Highlight JSON key-value pairs cleanly without unsafe HTML injection.
  const keyMatch = /^(\s*)("[^"]+")(: )(.*)$/.exec(line);
  if (!keyMatch) {
    return (
      <div key={idx} className="leading-5 text-slate-300">
        {line}
      </div>
    );
  }
  const [, indent, key, colon, rawVal] = keyMatch;
  let valueClass = "text-slate-200";
  if (rawVal.startsWith('"')) valueClass = "text-emerald-300";
  else if (/^-?\d/.test(rawVal)) valueClass = "text-cyan-300";
  else if (rawVal.startsWith("true") || rawVal.startsWith("false")) valueClass = "text-amber-300";
  else if (rawVal.startsWith("null")) valueClass = "text-rose-300";

  return (
    <div key={idx} className="leading-5">
      <span>{indent}</span>
      <span className="text-sky-300">{key}</span>
      <span className="text-slate-500">{colon}</span>
      <span className={valueClass}>{rawVal}</span>
    </div>
  );
}

function AirflowLogViewer({ logText }: { logText: string }) {
  const lines = logText.split(/\r?\n/);
  return (
    <div className="overflow-hidden rounded-lg border border-[#1E293B] bg-[#070B13]">
      <div className="flex items-center justify-between border-b border-[#1E293B] bg-[#0D1321] px-3 py-2">
        <span className="flex items-center gap-1.5 font-mono text-[11px] font-medium text-rose-300">
          <Terminal className="h-3.5 w-3.5" />
          Sanitized Airflow Task Log Excerpt ({lines.length} lines)
        </span>
        <Badge variant="emerald" className="font-mono text-[10px]">
          PII SANITIZED
        </Badge>
      </div>
      <div className="max-h-72 overflow-auto p-3 font-mono text-[11px]">
        {lines.map((line, i) => {
          const upper = line.toUpperCase();
          const isError =
            upper.includes("ERROR") ||
            upper.includes("EXCEPTION") ||
            upper.includes("FATAL") ||
            upper.includes("TIMEOUT") ||
            upper.includes("DATA_QUALITY_ERROR") ||
            upper.includes("FAILED");
          const isWarn = !isError && (upper.includes("WARN") || upper.includes("RETRY"));
          return (
            <div
              key={i}
              className={cn(
                "flex gap-3 rounded px-1.5 py-0.5 leading-5",
                isError && "bg-rose-500/10 text-rose-200",
                isWarn && "bg-amber-500/10 text-amber-200",
                !isError && !isWarn && "text-slate-300",
              )}
            >
              <span className="w-7 shrink-0 select-none text-right text-slate-600">{i + 1}</span>
              <span className="whitespace-pre-wrap break-all">{line}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function EvidenceDrawer({
  open,
  evidenceId,
  evidenceMap,
  onSelectEvidence,
  onClose,
}: EvidenceDrawerProps) {
  const [copied, setCopied] = useState(false);

  const allEvidenceIds = useMemo(() => Object.keys(evidenceMap).sort(), [evidenceMap]);
  const snapshot = evidenceId ? evidenceMap[evidenceId] : undefined;

  const formattedJson = useMemo(() => {
    if (!snapshot) return "";
    return JSON.stringify(snapshot.payload, null, 2);
  }, [snapshot]);

  const logExcerpt =
    snapshot && typeof snapshot.payload.log_excerpt === "string"
      ? snapshot.payload.log_excerpt
      : null;

  if (!open) return null;

  const handleCopy = async () => {
    if (!formattedJson) return;
    try {
      await navigator.clipboard.writeText(formattedJson);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      {/* Backdrop */}
      <div
        className="fixed inset-0 bg-black/65 backdrop-blur-[2px] transition-opacity"
        onClick={onClose}
        aria-hidden="true"
      />

      {/* Drawer panel */}
      <aside
        role="dialog"
        aria-label="Evidence Snapshot Inspector"
        className="relative z-10 flex h-full w-full max-w-2xl flex-col border-l border-[#1E293B] bg-[#0B101B] shadow-2xl"
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-[#1E293B] bg-[#0D1321] px-5 py-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-md border border-cyan-500/40 bg-cyan-500/10 px-2 py-0.5 font-mono text-xs font-semibold text-cyan-300">
                <FileCode2 className="h-3.5 w-3.5" />
                {evidenceId ?? "Evidence Inspector"}
              </span>
              {snapshot && (
                <Badge variant="slate" className="font-mono text-[10px]">
                  {snapshot.tool_name}
                </Badge>
              )}
            </div>
            <h2 className="mt-2 truncate text-sm font-semibold text-slate-100">
              {snapshot?.title ?? "Primary Evidence Snapshot"}
            </h2>
            {snapshot && (
              <p className="mt-0.5 font-mono text-[11px] text-slate-400">
                Captured {formatShortDate(snapshot.captured_at)}
              </p>
            )}
          </div>

          <div className="flex items-center gap-2">
            {snapshot && (
              <Button variant="outline" size="xs" onClick={() => void handleCopy()}>
                {copied ? (
                  <>
                    <Check className="h-3 w-3 text-emerald-400" />
                    Copied
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" />
                    Copy JSON
                  </>
                )}
              </Button>
            )}
            <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close drawer">
              <X className="h-4 w-4" />
            </Button>
          </div>
        </div>

        {/* Evidence switcher strip */}
        {allEvidenceIds.length > 1 && (
          <div className="border-b border-[#1E293B] bg-[#090D16] px-5 py-2.5">
            <div className="mb-1.5 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
              Recorded Evidence Ledger ({allEvidenceIds.length})
            </div>
            <div className="flex flex-wrap gap-1.5">
              {allEvidenceIds.map((id) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => onSelectEvidence(id)}
                  className={cn(
                    "rounded border px-2 py-0.5 font-mono text-[10px] transition-colors cursor-pointer",
                    id === evidenceId
                      ? "border-cyan-400/70 bg-cyan-500/20 text-cyan-200"
                      : "border-[#1E293B] bg-[#111827] text-slate-400 hover:border-slate-600 hover:text-slate-200",
                  )}
                >
                  {id}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Body */}
        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          {!snapshot ? (
            <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-5 text-sm text-amber-200">
              Evidence record <span className="font-mono font-semibold">{evidenceId}</span> is not
              yet captured in this run&apos;s snapshot ledger. Run or finish the investigation to
              inspect the persisted snapshot.
            </div>
          ) : (
            <>
              {/* Summary box */}
              {snapshot.summary && (
                <div className="rounded-lg border border-[#1E293B] bg-[#111827] p-3.5">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-slate-400 uppercase">
                    <FileText className="h-3.5 w-3.5 text-cyan-400" />
                    Captured Summary
                  </div>
                  <p className="mt-1.5 text-xs leading-relaxed text-slate-200">
                    {snapshot.summary}
                  </p>
                </div>
              )}

              {/* Formatted Airflow log excerpt when present */}
              {logExcerpt && <AirflowLogViewer logText={logExcerpt} />}

              {/* Raw sanitized JSON payload */}
              <div className="overflow-hidden rounded-lg border border-[#1E293B] bg-[#070B13]">
                <div className="flex items-center justify-between border-b border-[#1E293B] bg-[#0D1321] px-3 py-2">
                  <span className="font-mono text-[11px] font-medium text-slate-300">
                    Raw Evidence Payload (JSON)
                  </span>
                  <span className="font-mono text-[10px] text-slate-500">
                    {formattedJson.split("\n").length} lines
                  </span>
                </div>
                <pre className="max-h-[480px] overflow-auto p-3.5 font-mono text-[11px]">
                  {formattedJson.split("\n").map((line, idx) => renderJsonLine(line, idx))}
                </pre>
              </div>
            </>
          )}
        </div>
      </aside>
    </div>
  );
}
