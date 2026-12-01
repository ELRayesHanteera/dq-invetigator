"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { AlertCircle, RefreshCw, ShieldCheck } from "lucide-react";
import { IncidentTable } from "@/components/incident-table";
import { KpiStrip } from "@/components/kpi-strip";
import { Button } from "@/components/ui/button";
import { getAnalyticsKpis, getIncidents } from "@/lib/api";
import type { AnalyticsKPIs, IncidentQueueItem } from "@/lib/types";
import { cn } from "@/lib/utils";

export default function CommandOverviewPage() {
  const [kpis, setKpis] = useState<AnalyticsKPIs | null>(null);
  const [incidents, setIncidents] = useState<IncidentQueueItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [refreshNonce, setRefreshNonce] = useState(0);

  useEffect(() => {
    const controller = new AbortController();

    async function loadOverview() {
      try {
        const [kpiData, incidentData] = await Promise.all([
          getAnalyticsKpis(controller.signal),
          getIncidents(undefined, controller.signal),
        ]);
        if (controller.signal.aborted) return;
        setKpis(kpiData);
        setIncidents(incidentData);
        setError(null);
      } catch (err) {
        if (controller.signal.aborted) return;
        const message =
          err instanceof Error
            ? err.message
            : "Unable to connect to the DQ Investigator FastAPI backend.";
        setError(message);
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    }

    void loadOverview();
    return () => controller.abort();
  }, [refreshNonce]);

  const handleManualRefresh = () => {
    setRefreshing(true);
    setRefreshNonce((n) => n + 1);
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="flex items-center gap-2 text-xs font-medium text-cyan-400">
            <span className="h-1.5 w-1.5 rounded-full bg-cyan-400" />
            <span className="font-mono tracking-wide uppercase">
              Evidence-Verified AI Incident Investigator
            </span>
          </div>
          <h1 className="mt-1.5 text-2xl font-semibold tracking-tight text-slate-50">
            Reliability Command Overview
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            SQL Server → STAGING → Oracle / Apache Doris ODS → DDS → Business Reports
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <Button
            variant="outline"
            size="sm"
            onClick={handleManualRefresh}
            disabled={refreshing}
          >
            <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
            Refresh Telemetry
          </Button>
          <Button asChild variant="outline" size="sm">
            <Link href="/audit">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
              Audit Trail
            </Link>
          </Button>
        </div>
      </div>

      {/* API Error Banner */}
      {error && (
        <div className="flex items-start gap-3 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          <div className="flex-1">
            <p className="font-medium text-rose-200">Backend Telemetry Unavailable</p>
            <p className="mt-0.5 text-xs text-rose-300/80">
              {error} — Ensure FastAPI is running on{" "}
              <code className="rounded bg-rose-950/60 px-1.5 py-0.5 font-mono">
                uv run uvicorn dq_investigator.api.main:app --reload
              </code>
              .
            </p>
          </div>
          <Button
            variant="destructive"
            size="xs"
            onClick={handleManualRefresh}
          >
            Retry
          </Button>
        </div>
      )}

      {/* 5-Card Executive KPI Strip */}
      <KpiStrip kpis={kpis} loading={loading} />

      {/* Filterable Incident Queue */}
      <IncidentTable incidents={incidents} loading={loading} />
    </div>
  );
}
