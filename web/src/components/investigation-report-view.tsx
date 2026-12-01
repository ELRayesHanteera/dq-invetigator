"use client";

import {
  AlertTriangle,
  CheckCircle2,
  HelpCircle,
  Layers,
  Loader2,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EvidencePill } from "@/components/ui/evidence-pill";
import type { ConfidenceLevel, InvestigationRunDetail } from "@/lib/types";
import { cn } from "@/lib/utils";

interface InvestigationReportViewProps {
  run: InvestigationRunDetail | null;
  isStreaming: boolean;
  onStartInvestigation: () => void;
  onSelectEvidence: (evidenceId: string) => void;
}

function ConfidenceBadge({ level }: { level: ConfidenceLevel }) {
  const variant = level === "high" ? "emerald" : level === "medium" ? "cyan" : "amber";
  return (
    <Badge variant={variant} className="font-mono text-[10px] uppercase">
      {level} confidence
    </Badge>
  );
}

export function InvestigationReportView({
  run,
  isStreaming,
  onStartInvestigation,
  onSelectEvidence,
}: InvestigationReportViewProps) {
  if (isStreaming && (!run || !run.report)) {
    return (
      <Card className="border-cyan-500/30 bg-gradient-to-br from-[#111827] to-[#0B1424] p-6">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-cyan-500/40 bg-cyan-500/15 text-cyan-400">
            <Loader2 className="h-5 w-5 animate-spin" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-slate-100">
              AI Investigation In Progress...
            </h2>
            <p className="text-xs text-slate-400">
              Gathering read-only evidence via sanitized tools and validating every citation against
              the deterministic verifier gate.
            </p>
          </div>
        </div>
        <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="h-36 animate-pulse rounded-xl border border-[#1E293B] bg-[#090D16]/70" />
          <div className="h-36 animate-pulse rounded-xl border border-[#1E293B] bg-[#090D16]/70" />
        </div>
      </Card>
    );
  }

  if (!run || !run.report) {
    return (
      <Card className="border-dashed border-[#26344B] bg-[#111827]/70 p-8 text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl border border-cyan-500/35 bg-cyan-500/10 text-cyan-400">
          <Sparkles className="h-6 w-6" />
        </div>
        <h2 className="mt-4 text-base font-semibold text-slate-100">
          Ready for Evidence-Verified AI Investigation
        </h2>
        <p className="mx-auto mt-1.5 max-w-xl text-xs leading-relaxed text-slate-400">
          The investigator inspects deterministic checks, sanitized Airflow logs, 90-day metric
          baselines, lineage DAGs, business rules, and past incidents — then verifies 100% of{" "}
          <code className="rounded bg-[#090D16] px-1 py-0.5 font-mono text-cyan-300">EV-*</code>{" "}
          citations before emitting a report.
        </p>
        <div className="mt-5">
          <Button onClick={onStartInvestigation}>
            <Sparkles className="h-4 w-4" />
            Run AI Investigation
          </Button>
        </div>
      </Card>
    );
  }

  const { report } = run;
  const isResolved = report.status === "resolved_hypothesis";
  const isQuarantined = run.verification_status === "quarantined";
  const hasSpeculativeOnly =
    !isResolved || report.probable_causes.every((cause) => cause.is_speculative);

  return (
    <div className="space-y-4">
      {/* Status Banner */}
      <Card
        className={cn(
          "overflow-hidden border p-5",
          isQuarantined
            ? "border-rose-500/45 bg-gradient-to-r from-rose-500/10 via-[#111827] to-[#111827]"
            : isResolved
              ? "border-emerald-500/40 bg-gradient-to-r from-emerald-500/10 via-[#111827] to-[#111827]"
              : "border-amber-500/45 bg-gradient-to-r from-amber-500/10 via-[#111827] to-[#111827]",
        )}
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            {isResolved ? (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/45 bg-emerald-500/15 px-3 py-1 font-mono text-[11px] font-semibold tracking-wide text-emerald-300">
                <CheckCircle2 className="h-3.5 w-3.5" />
                RESOLVED HYPOTHESIS
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/45 bg-amber-500/15 px-3 py-1 font-mono text-[11px] font-semibold tracking-wide text-amber-300">
                <AlertTriangle className="h-3.5 w-3.5" />
                INSUFFICIENT EVIDENCE — ABSTAINED
              </span>
            )}

            {isQuarantined ? (
              <Badge variant="rose" className="font-mono text-[10px]">
                <ShieldAlert className="h-3 w-3" />
                QUARANTINED FALLBACK
              </Badge>
            ) : (
              <Badge variant="emerald" className="font-mono text-[10px]">
                <ShieldCheck className="h-3 w-3" />
                VERIFIER PASSED
              </Badge>
            )}
          </div>

          <span className="font-mono text-[11px] text-slate-400">
            Prompt {run.prompt_version} · {run.model_name}
          </span>
        </div>

        <p className="mt-3 text-sm leading-relaxed text-slate-100">{report.summary}</p>

        {/* Verified Impacted Assets strip */}
        {report.impacted_assets.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-[#1E293B] pt-3">
            <span className="flex items-center gap-1.5 text-[11px] font-medium text-slate-400">
              <Layers className="h-3.5 w-3.5 text-cyan-400" />
              Verified Impacted Assets:
            </span>
            {report.impacted_assets.map((asset) => (
              <span
                key={asset}
                className="rounded border border-[#1E293B] bg-[#090D16] px-2 py-0.5 font-mono text-[11px] text-slate-200"
              >
                {asset}
              </span>
            ))}
          </div>
        )}
      </Card>

      {/* Split Evidence Grid (Visual Firewall) */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {/* Left Card: Confirmed Facts */}
        <Card className="overflow-hidden border-t-2 border-t-emerald-500 bg-[#111827]">
          <div className="flex items-center justify-between border-b border-[#1E293B] bg-[#0D1321]/70 px-5 py-3.5">
            <div>
              <h3 className="flex items-center gap-2 text-sm font-semibold text-emerald-300">
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                Confirmed Facts
              </h3>
              <p className="mt-0.5 text-[11px] text-slate-400">
                Objective telemetry strictly observed in tool outputs
              </p>
            </div>
            <Badge variant="emerald" className="font-mono text-[10px]">
              {report.confirmed_facts.length} FACT{report.confirmed_facts.length === 1 ? "" : "S"}
            </Badge>
          </div>

          <div className="p-5">
            {report.confirmed_facts.length === 0 ? (
              <p className="text-xs italic text-slate-500">
                No confirmed facts recorded for this run.
              </p>
            ) : (
              <ul className="space-y-3">
                {report.confirmed_facts.map((fact, idx) => (
                  <li
                    key={idx}
                    className="rounded-lg border border-[#1E293B] bg-[#0B1120]/80 p-3.5"
                  >
                    <p className="text-[13px] leading-relaxed text-slate-100">{fact.statement}</p>
                    <div className="mt-2.5 flex flex-wrap gap-1.5">
                      {fact.evidence_ids.map((evId) => (
                        <EvidencePill
                          key={evId}
                          evidenceId={evId}
                          onClick={onSelectEvidence}
                        />
                      ))}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>

        {/* Right Card: Probable Causes */}
        <Card
          className={cn(
            "overflow-hidden border-t-2 bg-[#111827]",
            hasSpeculativeOnly ? "border-t-amber-500" : "border-t-cyan-500",
          )}
        >
          <div className="flex items-center justify-between border-b border-[#1E293B] bg-[#0D1321]/70 px-5 py-3.5">
            <div>
              <h3
                className={cn(
                  "flex items-center gap-2 text-sm font-semibold",
                  hasSpeculativeOnly ? "text-amber-300" : "text-cyan-300",
                )}
              >
                <Sparkles
                  className={cn("h-4 w-4", hasSpeculativeOnly ? "text-amber-400" : "text-cyan-400")}
                />
                Probable Causes
              </h3>
              <p className="mt-0.5 text-[11px] text-slate-400">
                Root-cause hypotheses separated from raw facts
              </p>
            </div>
            <Badge variant={hasSpeculativeOnly ? "amber" : "cyan"} className="font-mono text-[10px]">
              {report.probable_causes.length} HYPOTHES
              {report.probable_causes.length === 1 ? "IS" : "ES"}
            </Badge>
          </div>

          <div className="p-5">
            {report.probable_causes.length === 0 ? (
              <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 text-xs leading-relaxed text-amber-200">
                The investigator intentionally abstained from asserting a root cause due to
                insufficient or incomplete primary evidence.
              </div>
            ) : (
              <ul className="space-y-3">
                {report.probable_causes.map((cause, idx) => (
                  <li
                    key={idx}
                    className={cn(
                      "rounded-lg border p-3.5",
                      cause.is_speculative
                        ? "border-amber-500/35 bg-amber-500/5"
                        : "border-[#1E293B] bg-[#0B1120]/80",
                    )}
                  >
                    <div className="mb-2 flex flex-wrap items-center gap-2">
                      <ConfidenceBadge level={cause.confidence} />
                      {cause.is_speculative && (
                        <Badge variant="amber" className="font-mono text-[10px]">
                          <AlertTriangle className="h-3 w-3" />
                          SPECULATIVE
                        </Badge>
                      )}
                    </div>
                    <p className="text-[13px] leading-relaxed text-slate-100">{cause.hypothesis}</p>
                    {cause.supporting_evidence_ids.length > 0 && (
                      <div className="mt-2.5 flex flex-wrap gap-1.5">
                        {cause.supporting_evidence_ids.map((evId) => (
                          <EvidencePill
                            key={evId}
                            evidenceId={evId}
                            onClick={onSelectEvidence}
                          />
                        ))}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>
      </div>

      {/* Missing Context Needed to Confirm Callout */}
      {report.missing_information.length > 0 && (
        <Card className="border-amber-500/40 bg-amber-500/10 p-4">
          <div className="flex items-start gap-3">
            <HelpCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <div className="min-w-0 flex-1">
              <h4 className="text-xs font-semibold tracking-wide text-amber-200 uppercase">
                Missing Context Needed to Confirm
              </h4>
              <ul className="mt-2 space-y-1.5 text-xs leading-relaxed text-amber-100/90">
                {report.missing_information.map((item, idx) => (
                  <li key={idx} className="flex items-start gap-2">
                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-400" />
                    <span>{item}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </Card>
      )}
    </div>
  );
}
