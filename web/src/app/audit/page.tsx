"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  ArrowUpRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Loader2,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { getAuditLog } from "@/lib/api";
import type { AuditLogPage, AuditRunSummary } from "@/lib/types";
import {
  cn,
  formatCost,
  formatLatency,
  formatShortDate,
  formatVerdictLabel,
} from "@/lib/utils";

const STATUS_FILTERS = ["", "completed", "quarantined", "running", "failed"] as const;
const VERDICT_FILTERS = [
  "",
  "accurate",
  "partially_accurate",
  "hallucinated",
  "unhelpful",
] as const;

function VerifierCell({ row }: { row: AuditRunSummary }) {
  if (row.status === "running") {
    return (
      <Badge variant="cyan" className="font-mono text-[10px]">
        <Loader2 className="h-3 w-3 animate-spin" />
        RUNNING
      </Badge>
    );
  }
  if (row.status === "failed") {
    return (
      <Badge variant="rose" className="font-mono text-[10px]">
        <XCircle className="h-3 w-3" />
        FAILED
      </Badge>
    );
  }
  if (row.status === "quarantined" || row.verification_status === "quarantined") {
    return (
      <Badge variant="rose" className="font-mono text-[10px]">
        <ShieldAlert className="h-3 w-3" />
        QUARANTINED
      </Badge>
    );
  }
  const isAbstained = row.report_status === "insufficient_evidence";
  return (
    <div className="space-y-0.5">
      <Badge variant={isAbstained ? "amber" : "emerald"} className="font-mono text-[10px]">
        <CheckCircle2 className="h-3 w-3" />
        {isAbstained ? "VERIFIED · ABSTAINED" : "VERIFIED · RESOLVED"}
      </Badge>
      <div className="font-mono text-[10px] text-slate-500">
        {row.first_pass_valid === true
          ? "1st-pass clean"
          : row.first_pass_valid === false
            ? "Self-corrected"
            : "Verified"}
      </div>
    </div>
  );
}

function VerdictBadge({ verdict }: { verdict: AuditRunSummary["latest_verdict"] }) {
  if (!verdict) {
    return <span className="text-xs text-slate-500">Pending review</span>;
  }
  const variant =
    verdict === "accurate"
      ? "emerald"
      : verdict === "partially_accurate"
        ? "cyan"
        : verdict === "hallucinated"
          ? "rose"
          : "amber";
  return (
    <Badge variant={variant} className="font-mono text-[10px]">
      {formatVerdictLabel(verdict)}
    </Badge>
  );
}

export default function AuditGovernancePage() {
  const [data, setData] = useState<AuditLogPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [verdictFilter, setVerdictFilter] = useState<string>("");
  const [page, setPage] = useState(1);
  const pageSize = 15;

  const [refreshNonce, setRefreshNonce] = useState(0);

  useEffect(() => {
    const controller = new AbortController();

    async function loadAudit() {
      try {
        const res = await getAuditLog(
          {
            search: search.trim() || undefined,
            status: statusFilter || undefined,
            verdict: verdictFilter || undefined,
            page,
            page_size: pageSize,
          },
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setData(res);
        setError(null);
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Failed to load audit log.");
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    }

    void loadAudit();
    return () => controller.abort();
  }, [search, statusFilter, verdictFilter, page, refreshNonce]);

  const handleManualRefresh = () => {
    setRefreshing(true);
    setRefreshNonce((n) => n + 1);
  };

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const totalPages = data?.total_pages ?? 0;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="flex items-center gap-2 text-xs font-medium text-emerald-400">
            <ShieldCheck className="h-3.5 w-3.5" />
            <span className="font-mono tracking-wide uppercase">
              Governance &amp; Immutable Audit Trail
            </span>
          </div>
          <h1 className="mt-1.5 text-2xl font-semibold tracking-tight text-slate-50">
            Investigation Audit Log
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Complete operational audit history of every AI run, deterministic verifier decision,
            token cost, engineer verdict, and log-only approval.
          </p>
        </div>

        <Button
          variant="outline"
          size="sm"
          onClick={handleManualRefresh}
          disabled={refreshing}
        >
          <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
          Refresh Audit Log
        </Button>
      </div>

      {error && (
        <div className="flex items-center gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-xs text-rose-200">
          <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      <Card className="overflow-hidden">
        {/* Filter bar */}
        <div className="flex flex-col gap-3 border-b border-[#1E293B] bg-[#0D1321]/70 p-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="relative w-full lg:w-80">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
            <Input
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Search Run ID, Incident ID, Model..."
              className="h-8 pl-8 text-xs"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <select
              aria-label="Filter by run status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
              className="h-8 rounded-lg border border-[#1E293B] bg-[#090D16] px-2.5 text-xs text-slate-200 focus:border-cyan-500/60 focus:outline-none"
            >
              {STATUS_FILTERS.map((st) => (
                <option key={st || "all"} value={st}>
                  {st ? `Status: ${st}` : "All Statuses"}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by engineer verdict"
              value={verdictFilter}
              onChange={(e) => {
                setVerdictFilter(e.target.value);
                setPage(1);
              }}
              className="h-8 rounded-lg border border-[#1E293B] bg-[#090D16] px-2.5 text-xs text-slate-200 focus:border-cyan-500/60 focus:outline-none"
            >
              {VERDICT_FILTERS.map((v) => (
                <option key={v || "all"} value={v}>
                  {v ? `Verdict: ${formatVerdictLabel(v)}` : "All Verdicts"}
                </option>
              ))}
            </select>

            <span className="font-mono text-[11px] text-slate-400">
              {total} total run{total === 1 ? "" : "s"}
            </span>
          </div>
        </div>

        {/* Table */}
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="border-b border-[#1E293B] bg-[#0B1120] text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                <th className="px-4 py-3">Run ID &amp; Timestamp</th>
                <th className="px-4 py-3">Incident</th>
                <th className="px-4 py-3">Model Version</th>
                <th className="px-4 py-3">Verifier Result</th>
                <th className="px-4 py-3 text-right">Retries</th>
                <th className="px-4 py-3 text-right">Tokens / Cost</th>
                <th className="px-4 py-3">Engineer Verdict</th>
                <th className="px-4 py-3">Actions Logged</th>
                <th className="px-4 py-3 text-right">Workspace</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1E293B]/70 text-xs">
              {loading && items.length === 0 ? (
                Array.from({ length: 5 }).map((_, idx) => (
                  <tr key={idx} className="animate-pulse">
                    <td colSpan={9} className="px-4 py-4">
                      <div className="h-5 w-full rounded bg-slate-800/60" />
                    </td>
                  </tr>
                ))
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-4 py-12 text-center text-sm text-slate-400">
                    No investigation runs recorded yet. Launch an investigation from{" "}
                    <Link href="/" className="text-cyan-400 hover:underline">
                      Command Overview
                    </Link>{" "}
                    to populate the audit log.
                  </td>
                </tr>
              ) : (
                items.map((row) => {
                  const totalTokens = row.input_tokens + row.output_tokens;
                  return (
                    <tr key={row.run_id} className="transition-colors hover:bg-[#162033]/50">
                      <td className="px-4 py-3.5 align-top whitespace-nowrap">
                        <div className="font-mono font-semibold text-slate-100">{row.run_id}</div>
                        <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                          {formatShortDate(row.created_at)}
                        </div>
                      </td>

                      <td className="px-4 py-3.5 align-top whitespace-nowrap">
                        <Link
                          href={`/incidents/${row.incident_id}?run_id=${row.run_id}`}
                          className="font-mono font-semibold text-cyan-400 hover:text-cyan-300 hover:underline"
                        >
                          {row.incident_id}
                        </Link>
                      </td>

                      <td className="px-4 py-3.5 align-top whitespace-nowrap">
                        <div className="font-mono text-slate-200">{row.model_name}</div>
                        <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                          {row.provider} · {row.prompt_version}
                        </div>
                      </td>

                      <td className="px-4 py-3.5 align-top whitespace-nowrap">
                        <VerifierCell row={row} />
                      </td>

                      <td className="px-4 py-3.5 align-top text-right font-mono whitespace-nowrap">
                        <span
                          className={cn(
                            row.retry_count > 0 ? "text-amber-300 font-semibold" : "text-slate-300",
                          )}
                        >
                          {row.retry_count}
                        </span>
                      </td>

                      <td className="px-4 py-3.5 align-top text-right font-mono whitespace-nowrap">
                        <div className="text-slate-200">
                          {totalTokens > 0 ? `${totalTokens.toLocaleString("en-US")} tok` : "—"}
                        </div>
                        <div className="mt-0.5 text-[10px] text-slate-400">
                          {formatCost(row.estimated_cost_usd)} · {formatLatency(row.latency_ms)}
                        </div>
                      </td>

                      <td className="px-4 py-3.5 align-top whitespace-nowrap">
                        <VerdictBadge verdict={row.latest_verdict} />
                      </td>

                      <td className="px-4 py-3.5 align-top whitespace-nowrap font-mono text-[11px]">
                        <span className="text-emerald-400">{row.approved_actions_count} appr</span>
                        <span className="text-slate-600"> · </span>
                        <span className="text-rose-400">{row.rejected_actions_count} rej</span>
                        <span className="text-slate-600"> · </span>
                        <span className="text-slate-400">{row.pending_actions_count} pend</span>
                      </td>

                      <td className="px-4 py-3.5 align-top text-right whitespace-nowrap">
                        <Button asChild size="xs" variant="outline">
                          <Link href={`/incidents/${row.incident_id}?run_id=${row.run_id}`}>
                            Inspect
                            <ArrowUpRight className="h-3 w-3" />
                          </Link>
                        </Button>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        {totalPages > 1 && (
          <div className="flex items-center justify-between border-t border-[#1E293B] bg-[#0B1120] px-4 py-3 text-xs text-slate-400">
            <span className="font-mono">
              Page {page} of {totalPages}
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="xs"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page <= 1}
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                Previous
              </Button>
              <Button
                variant="outline"
                size="xs"
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page >= totalPages}
              >
                Next
                <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
