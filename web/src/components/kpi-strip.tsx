"use client";

import {
  AlertTriangle,
  FileWarning,
  LockKeyhole,
  ShieldCheck,
  ThumbsUp,
} from "lucide-react";
import { Card } from "@/components/ui/card";
import type { AnalyticsKPIs } from "@/lib/types";
import { formatLatency, formatPercent } from "@/lib/utils";

interface KpiStripProps {
  kpis: AnalyticsKPIs | null;
  loading?: boolean;
}

export function KpiStrip({ kpis, loading = false }: KpiStripProps) {
  if (loading && !kpis) {
    return (
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-5">
        {Array.from({ length: 5 }).map((_, idx) => (
          <Card key={idx} className="h-[138px] animate-pulse p-5">
            <div className="h-3 w-28 rounded bg-slate-800" />
            <div className="mt-4 h-8 w-16 rounded bg-slate-800" />
            <div className="mt-4 h-3 w-36 rounded bg-slate-800/70" />
          </Card>
        ))}
      </div>
    );
  }

  const sev = kpis?.active_incidents_by_severity ?? {};
  const criticalCount = sev.critical ?? 0;
  const highCount = sev.high ?? 0;
  const mediumCount = sev.medium ?? 0;

  const groundednessDisplay =
    kpis && kpis.verifier_groundedness_pct !== null
      ? formatPercent(kpis.verifier_groundedness_pct, 1)
      : "100%";
  const hasRuns = (kpis?.completed_runs ?? 0) + (kpis?.quarantined_runs ?? 0) > 0;

  const acceptanceDisplay =
    kpis && kpis.engineer_acceptance_rate_pct !== null
      ? formatPercent(kpis.engineer_acceptance_rate_pct, 0)
      : "—";

  const zeroUnapproved = kpis ? kpis.zero_unapproved_prod_actions : true;
  const unapprovedCount = kpis?.unapproved_prod_actions_count ?? 0;

  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-5">
      {/* 1. Active Incidents */}
      <Card className="relative overflow-hidden p-5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium text-slate-400">Active Incidents</span>
          <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-rose-500/30 bg-rose-500/10 text-rose-400">
            <AlertTriangle className="h-3.5 w-3.5" />
          </div>
        </div>
        <div className="mt-2.5 flex items-baseline gap-2">
          <span className="font-mono text-3xl font-semibold tracking-tight text-slate-50">
            {kpis?.active_incidents ?? 0}
          </span>
          <span className="text-xs text-slate-500">/ {kpis?.total_incidents ?? 0} total</span>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
          <span className="rounded border border-rose-500/30 bg-rose-500/10 px-1.5 py-0.5 text-rose-300">
            {criticalCount} CRIT
          </span>
          <span className="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-amber-300">
            {highCount} HIGH
          </span>
          <span className="rounded border border-cyan-500/30 bg-cyan-500/10 px-1.5 py-0.5 text-cyan-300">
            {mediumCount} MED
          </span>
        </div>
      </Card>

      {/* 2. Impacted Business Reports */}
      <Card className="relative overflow-hidden p-5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium text-slate-400">Impacted Business Reports</span>
          <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-amber-500/30 bg-amber-500/10 text-amber-400">
            <FileWarning className="h-3.5 w-3.5" />
          </div>
        </div>
        <div className="mt-2.5 flex items-baseline gap-2">
          <span className="font-mono text-3xl font-semibold tracking-tight text-slate-50">
            {kpis?.impacted_reports_count ?? 0}
          </span>
          <span className="text-xs text-slate-500">executive reports</span>
        </div>
        <div className="mt-3 flex flex-wrap gap-1">
          {(kpis?.impacted_reports ?? []).slice(0, 2).map((report) => (
            <span
              key={report}
              title={report}
              className="max-w-[140px] truncate rounded border border-[#1E293B] bg-[#090D16] px-1.5 py-0.5 font-mono text-[10px] text-slate-300"
            >
              {report}
            </span>
          ))}
          {(kpis?.impacted_reports.length ?? 0) > 2 && (
            <span
              title={(kpis?.impacted_reports ?? []).slice(2).join(", ")}
              className="rounded border border-[#1E293B] bg-[#090D16] px-1.5 py-0.5 font-mono text-[10px] text-amber-300"
            >
              +{(kpis?.impacted_reports.length ?? 0) - 2} more
            </span>
          )}
        </div>
      </Card>

      {/* 3. Evidence Groundedness */}
      <Card className="relative overflow-hidden p-5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium text-slate-400">Evidence Groundedness</span>
          <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-emerald-500/30 bg-emerald-500/10 text-emerald-400">
            <ShieldCheck className="h-3.5 w-3.5" />
          </div>
        </div>
        <div className="mt-2.5 flex items-baseline gap-2">
          <span className="font-mono text-3xl font-semibold tracking-tight text-emerald-400">
            {hasRuns ? groundednessDisplay : "—"}
          </span>
          <span className="text-xs text-slate-500">
            {hasRuns
              ? `${kpis?.completed_runs ?? 0}/${(kpis?.completed_runs ?? 0) + (kpis?.quarantined_runs ?? 0)} verified`
              : "no runs yet"}
          </span>
        </div>
        <div className="mt-3 flex items-center justify-between text-[11px] text-slate-400">
          <span>
            Catches:{" "}
            <span className="font-mono text-amber-300">
              {kpis?.hallucination_catches_count ?? 0}
            </span>
          </span>
          <span className="font-mono text-slate-500">
            Med {formatLatency(kpis?.median_investigation_latency_ms)}
          </span>
        </div>
      </Card>

      {/* 4. Engineer Acceptance Rate */}
      <Card className="relative overflow-hidden p-5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium text-slate-400">Engineer Acceptance</span>
          <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-cyan-500/30 bg-cyan-500/10 text-cyan-400">
            <ThumbsUp className="h-3.5 w-3.5" />
          </div>
        </div>
        <div className="mt-2.5 flex items-baseline gap-2">
          <span className="font-mono text-3xl font-semibold tracking-tight text-slate-50">
            {acceptanceDisplay}
          </span>
          <span className="text-xs text-slate-500">accepted</span>
        </div>
        <div className="mt-3 flex items-center justify-between text-[11px] text-slate-400">
          <span>
            {kpis && kpis.total_feedback_count > 0
              ? `${kpis.accepted_feedback_count}/${kpis.total_feedback_count} accurate/partial`
              : "Awaiting engineer review"}
          </span>
          <span className="font-mono text-slate-500">{kpis?.total_runs ?? 0} runs</span>
        </div>
      </Card>

      {/* 5. Safety Gate */}
      <Card className="relative overflow-hidden border-emerald-500/30 bg-gradient-to-br from-[#111827] to-[#0B171D] p-5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium text-emerald-300/90">Safety Gate</span>
          <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-emerald-500/40 bg-emerald-500/15 text-emerald-400">
            <LockKeyhole className="h-3.5 w-3.5" />
          </div>
        </div>
        <div className="mt-2.5 flex items-baseline gap-2">
          <span className="font-mono text-3xl font-semibold tracking-tight text-emerald-400">
            {unapprovedCount}
          </span>
          <span className="text-xs font-medium text-emerald-200/80">
            Unapproved Prod Actions
          </span>
        </div>
        <div className="mt-3 flex items-center justify-between text-[11px]">
          <span className="font-mono text-emerald-400/90">
            {zeroUnapproved ? "HITL LOG-ONLY ACTIVE" : "POLICY VIOLATION"}
          </span>
          <span className="font-mono text-slate-400">
            {kpis?.approved_actions_count ?? 0} appr · {kpis?.pending_actions_count ?? 0} pend
          </span>
        </div>
      </Card>
    </div>
  );
}
