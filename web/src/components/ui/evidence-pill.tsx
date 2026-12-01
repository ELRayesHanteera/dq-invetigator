"use client";

import { FileCode2 } from "lucide-react";
import { cn } from "@/lib/utils";

interface EvidencePillProps {
  evidenceId: string;
  onClick?: (evidenceId: string) => void;
  active?: boolean;
  size?: "sm" | "xs";
}

function getEvidenceAccent(id: string): string {
  if (id.startsWith("EV-LOG")) {
    return "border-rose-500/35 bg-rose-500/10 text-rose-300 hover:bg-rose-500/20 hover:border-rose-400/60";
  }
  if (id.startsWith("EV-CHK")) {
    return "border-amber-500/35 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 hover:border-amber-400/60";
  }
  if (id.startsWith("EV-MET")) {
    return "border-cyan-500/35 bg-cyan-500/10 text-cyan-300 hover:bg-cyan-500/20 hover:border-cyan-400/60";
  }
  if (id.startsWith("EV-LIN")) {
    return "border-indigo-400/35 bg-indigo-500/10 text-indigo-300 hover:bg-indigo-500/20 hover:border-indigo-400/60";
  }
  if (id.startsWith("EV-HIS") || id.startsWith("EV-RUL")) {
    return "border-emerald-500/35 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20 hover:border-emerald-400/60";
  }
  return "border-slate-600/60 bg-slate-800/80 text-slate-200 hover:bg-slate-700/80 hover:border-cyan-500/50";
}

export function EvidencePill({
  evidenceId,
  onClick,
  active = false,
  size = "sm",
}: EvidencePillProps) {
  return (
    <button
      type="button"
      onClick={() => onClick?.(evidenceId)}
      title={`Inspect raw evidence snapshot ${evidenceId}`}
      className={cn(
        "inline-flex items-center gap-1 rounded border font-mono transition-all duration-150 cursor-pointer",
        size === "xs" ? "px-1.5 py-0.5 text-[10px]" : "px-2 py-0.5 text-[11px]",
        getEvidenceAccent(evidenceId),
        active && "ring-2 ring-cyan-400/70 ring-offset-1 ring-offset-[#111827]",
      )}
    >
      <FileCode2 className={cn(size === "xs" ? "h-2.5 w-2.5" : "h-3 w-3", "opacity-80")} />
      <span>{evidenceId}</span>
    </button>
  );
}
