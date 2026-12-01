"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  CheckCircle2,
  Clock,
  GitBranch,
  Layers,
  Loader2,
  Search,
  ShieldAlert,
  Sparkles,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import type { IncidentQueueItem, IncidentSeverity, PipelineLayer } from "@/lib/types";
import { cn, formatTimestamp } from "@/lib/utils";

interface IncidentTableProps {
  incidents: IncidentQueueItem[];
  loading?: boolean;
}

const SEVERITIES: readonly ("all" | IncidentSeverity)[] = [
  "all",
  "critical",
  "high",
  "medium",
  "low",
];

const LAYERS: readonly ("ALL" | PipelineLayer)[] = ["ALL", "STAGING", "ODS", "DDS"];

function SeverityBadge({ severity }: { severity: IncidentSeverity }) {
  const styles: Record<IncidentSeverity, "rose" | "amber" | "cyan" | "slate"> = {
    critical: "rose",
    high: "amber",
    medium: "cyan",
    low: "slate",
  };
  return (
    <Badge variant={styles[severity]} className="font-mono uppercase text-[10px]">
      {severity}
    </Badge>
  );
}

function LayerBadge({ layer }: { layer: PipelineLayer }) {
  const styles: Record<PipelineLayer, string> = {
    SOURCE: "border-slate-600/50 bg-slate-800/60 text-slate-300",
    STAGING: "border-indigo-500/35 bg-indigo-500/10 text-indigo-300",
    ODS: "border-cyan-500/35 bg-cyan-500/10 text-cyan-300",
    DDS: "border-violet-500/35 bg-violet-500/10 text-violet-300",
    REPORT: "border-amber-500/35 bg-amber-500/10 text-amber-300",
  };
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[10px] font-medium",
        styles[layer],
      )}
    >
      <Layers className="h-2.5 w-2.5 opacity-75" />
      {layer}
    </span>
  );
}

function InvestigationStatusCell({ item }: { item: IncidentQueueItem }) {
  if (!item.latest_investigation_status) {
    return (
      <span className="inline-flex items-center gap-1.5 text-xs text-slate-500">
        <Clock className="h-3.5 w-3.5" />
        Not investigated
      </span>
    );
  }

  if (item.latest_investigation_status === "running") {
    return (
      <div className="space-y-0.5">
        <Badge variant="cyan" className="font-mono text-[10px]">
          <Loader2 className="h-3 w-3 animate-spin" />
          RUNNING
        </Badge>
        <div className="font-mono text-[10px] text-slate-500">{item.latest_run_id}</div>
      </div>
    );
  }

  if (item.latest_investigation_status === "quarantined") {
    return (
      <div className="space-y-0.5">
        <Badge variant="rose" className="font-mono text-[10px]">
          <ShieldAlert className="h-3 w-3" />
          QUARANTINED
        </Badge>
        <div className="font-mono text-[10px] text-slate-500">
          {item.latest_run_id} · {formatTimestamp(item.latest_run_at)}
        </div>
      </div>
    );
  }

  if (item.latest_investigation_status === "failed") {
    return (
      <div className="space-y-0.5">
        <Badge variant="rose" className="font-mono text-[10px]">
          <XCircle className="h-3 w-3" />
          FAILED
        </Badge>
        <div className="font-mono text-[10px] text-slate-500">{item.latest_run_id}</div>
      </div>
    );
  }

  // Completed & verified
  const isAbstained = item.latest_report_status === "insufficient_evidence";
  return (
    <div className="space-y-0.5">
      <Badge variant={isAbstained ? "amber" : "emerald"} className="font-mono text-[10px]">
        <CheckCircle2 className="h-3 w-3" />
        {isAbstained ? "ABSTAINED · VERIFIED" : "RESOLVED · VERIFIED"}
      </Badge>
      <div className="font-mono text-[10px] text-slate-500">
        {item.latest_run_id} · {formatTimestamp(item.latest_run_at)}
      </div>
    </div>
  );
}

export function IncidentTable({ incidents, loading = false }: IncidentTableProps) {
  const [severityFilter, setSeverityFilter] = useState<"all" | IncidentSeverity>("all");
  const [layerFilter, setLayerFilter] = useState<"ALL" | PipelineLayer>("ALL");
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return incidents.filter((item) => {
      if (severityFilter !== "all" && item.severity !== severityFilter) return false;
      if (layerFilter !== "ALL" && item.layer !== layerFilter) return false;
      if (q) {
        const hay =
          `${item.incident_id} ${item.title} ${item.root_table} ${item.business_domain}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [incidents, severityFilter, layerFilter, query]);

  return (
    <Card className="overflow-hidden">
      {/* Toolbar */}
      <div className="flex flex-col gap-3 border-b border-[#1E293B] bg-[#0D1321]/70 p-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-wrap items-center gap-3">
          <div>
            <h2 className="text-sm font-semibold text-slate-100">Active Incident Queue</h2>
            <p className="text-xs text-slate-400">
              Showing <span className="font-mono text-slate-200">{filtered.length}</span> of{" "}
              <span className="font-mono text-slate-200">{incidents.length}</span> deterministic DQ
              incidents
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Search */}
          <div className="relative w-full sm:w-64">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search ID, table, domain..."
              className="h-8 pl-8 text-xs"
            />
          </div>

          {/* Severity filter pills */}
          <div className="flex items-center rounded-lg border border-[#1E293B] bg-[#090D16] p-0.5">
            {SEVERITIES.map((sev) => (
              <button
                key={sev}
                type="button"
                onClick={() => setSeverityFilter(sev)}
                className={cn(
                  "rounded-md px-2.5 py-1 text-[11px] font-medium capitalize transition-colors cursor-pointer",
                  severityFilter === sev
                    ? "bg-[#1E293B] text-slate-100"
                    : "text-slate-400 hover:text-slate-200",
                )}
              >
                {sev}
              </button>
            ))}
          </div>

          {/* Layer filter pills */}
          <div className="flex items-center rounded-lg border border-[#1E293B] bg-[#090D16] p-0.5 font-mono">
            {LAYERS.map((layer) => (
              <button
                key={layer}
                type="button"
                onClick={() => setLayerFilter(layer)}
                className={cn(
                  "rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                  layerFilter === layer
                    ? "bg-cyan-500/20 text-cyan-300"
                    : "text-slate-400 hover:text-slate-200",
                )}
              >
                {layer}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Table */}
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left">
          <thead>
            <tr className="border-b border-[#1E293B] bg-[#0B1120] text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
              <th className="px-4 py-3">Incident ID</th>
              <th className="px-4 py-3">Title &amp; Root Table</th>
              <th className="px-4 py-3">Layer</th>
              <th className="px-4 py-3">Severity</th>
              <th className="px-4 py-3">Blast Radius</th>
              <th className="px-4 py-3">Last Investigation</th>
              <th className="px-4 py-3 text-right">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1E293B]/70 text-sm">
            {loading && incidents.length === 0 ? (
              Array.from({ length: 5 }).map((_, i) => (
                <tr key={i} className="animate-pulse">
                  <td colSpan={7} className="px-4 py-4">
                    <div className="h-5 w-full rounded bg-slate-800/60" />
                  </td>
                </tr>
              ))
            ) : filtered.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-12 text-center text-sm text-slate-400">
                  No incidents match the active severity, layer, or search filters.
                </td>
              </tr>
            ) : (
              filtered.map((item) => {
                const hasRun = Boolean(item.latest_run_id);
                return (
                  <tr
                    key={item.incident_id}
                    className="group transition-colors hover:bg-[#162033]/60"
                  >
                    <td className="px-4 py-3.5 align-top whitespace-nowrap">
                      <Link
                        href={`/incidents/${item.incident_id}`}
                        className="font-mono text-xs font-semibold text-cyan-400 hover:text-cyan-300 hover:underline"
                      >
                        {item.incident_id}
                      </Link>
                      <div className="mt-1 font-mono text-[10px] text-slate-500">
                        {item.run_date}
                      </div>
                    </td>

                    <td className="max-w-md px-4 py-3.5 align-top">
                      <Link
                        href={`/incidents/${item.incident_id}`}
                        className="block font-medium text-slate-100 transition-colors group-hover:text-cyan-200"
                      >
                        {item.title}
                      </Link>
                      <div className="mt-1.5 flex flex-wrap items-center gap-2">
                        <span className="rounded border border-[#1E293B] bg-[#090D16] px-1.5 py-0.5 font-mono text-[11px] text-slate-300">
                          {item.root_table}
                        </span>
                        <span className="text-[11px] text-slate-400">{item.business_domain}</span>
                      </div>
                    </td>

                    <td className="px-4 py-3.5 align-top whitespace-nowrap">
                      <LayerBadge layer={item.layer} />
                    </td>

                    <td className="px-4 py-3.5 align-top whitespace-nowrap">
                      <SeverityBadge severity={item.severity} />
                    </td>

                    <td className="px-4 py-3.5 align-top whitespace-nowrap">
                      <div className="flex items-center gap-1.5 font-mono text-xs text-slate-200">
                        <GitBranch className="h-3.5 w-3.5 text-slate-400" />
                        <span>{item.blast_radius_count} assets</span>
                      </div>
                      <div className="mt-1 text-[11px] text-slate-400">
                        {item.impacted_reports.length > 0
                          ? `${item.impacted_reports.length} report${item.impacted_reports.length === 1 ? "" : "s"}`
                          : "No reports impacted"}
                      </div>
                    </td>

                    <td className="px-4 py-3.5 align-top whitespace-nowrap">
                      <InvestigationStatusCell item={item} />
                    </td>

                    <td className="px-4 py-3.5 align-top text-right whitespace-nowrap">
                      <Button
                        asChild
                        size="sm"
                        variant={hasRun ? "outline" : "default"}
                        className={cn(hasRun && "hover:border-cyan-500/50 hover:text-cyan-300")}
                      >
                        <Link href={`/incidents/${item.incident_id}`}>
                          {hasRun ? (
                            <>
                              Open Workspace
                              <ArrowRight className="h-3.5 w-3.5" />
                            </>
                          ) : (
                            <>
                              <Sparkles className="h-3.5 w-3.5" />
                              Investigate with AI
                            </>
                          )}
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
    </Card>
  );
}
