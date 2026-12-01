"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import {
  AlertCircle,
  ArrowLeft,
  BookOpen,
  ClipboardCheck,
  Database,
  Loader2,
  Play,
  RefreshCw,
} from "lucide-react";
import { EvidenceDrawer } from "@/components/evidence-drawer";
import { InvestigationReportView } from "@/components/investigation-report-view";
import { LineageGraphView } from "@/components/lineage-graph";
import { LiveAgentTrace } from "@/components/live-agent-trace";
import { MetricAnomalyChart } from "@/components/metric-anomaly-chart";
import { ReviewActionPanel } from "@/components/review-action-panel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EvidencePill } from "@/components/ui/evidence-pill";
import {
  getHealth,
  getIncidentDetail,
  getInvestigationRun,
  startInvestigation,
  subscribeToInvestigationStream,
} from "@/lib/api";
import type {
  EvidenceSnapshotRecord,
  IncidentDetailResponse,
  InvestigationRunDetail,
  SSETraceEvent,
} from "@/lib/types";
import { cn, formatShortDate } from "@/lib/utils";

const DEFAULT_MODELS = [
  "gemini-4-hydrogen",
  "gemini-3.8-flash",
  "gemini-4-argon",
  "gemini-4-neon",
  "gemini-4-carbon",
];

function IncidentWorkspaceContent({
  incidentId,
  requestedRunId,
}: {
  incidentId: string;
  requestedRunId: string | null;
}) {
  const [detail, setDetail] = useState<IncidentDetailResponse | null>(null);
  const [run, setRun] = useState<InvestigationRunDetail | null>(null);
  const [availableModels, setAvailableModels] = useState<string[]>(DEFAULT_MODELS);
  const [selectedModel, setSelectedModel] = useState<string>(DEFAULT_MODELS[0]);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [isStreaming, setIsStreaming] = useState(false);
  const [startingRun, setStartingRun] = useState(false);
  const [traceEvents, setTraceEvents] = useState<SSETraceEvent[]>([]);

  const [drawerEvidenceId, setDrawerEvidenceId] = useState<string | null>(null);
  const streamCleanupRef = useRef<(() => void) | null>(null);

  const closeStreamRef = useCallback(() => {
    if (streamCleanupRef.current) {
      streamCleanupRef.current();
      streamCleanupRef.current = null;
    }
  }, []);

  const fetchRunDetails = useCallback(async (runId: string) => {
    const runData = await getInvestigationRun(runId);
    setRun(runData);
    return runData;
  }, []);

  const attachLiveStream = useCallback(
    (runId: string) => {
      closeStreamRef();
      setIsStreaming(true);
      setTraceEvents([]);

      const cleanup = subscribeToInvestigationStream(runId, {
        onEvent: (event) => {
          setTraceEvents((prev) => [...prev, event]);
        },
        onTerminal: () => {
          setIsStreaming(false);
          streamCleanupRef.current = null;
          void fetchRunDetails(runId).catch(() => {
            // Retain stream state even if reload fails transiently.
          });
        },
        onError: () => {
          // If SSE closes after completion or network blip, fetch persisted run state.
          setIsStreaming(false);
          closeStreamRef();
          void fetchRunDetails(runId).catch(() => {});
        },
      });

      streamCleanupRef.current = cleanup;
    },
    [closeStreamRef, fetchRunDetails],
  );

  // Initial load of incident telemetry, model options, and latest/requested run
  useEffect(() => {
    const controller = new AbortController();

    const loadWorkspace = async () => {
      try {
        const [incData, healthData] = await Promise.all([
          getIncidentDetail(incidentId, controller.signal),
          getHealth(controller.signal).catch(() => null),
        ]);

        if (controller.signal.aborted) return;

        setDetail(incData);

        if (healthData && healthData.available_models.length > 0) {
          setAvailableModels(healthData.available_models);
          setSelectedModel(healthData.llm_model || healthData.available_models[0]);
        }

        const targetRunId = requestedRunId || incData.latest_run?.run_id;
        if (targetRunId) {
          const loadedRun = await getInvestigationRun(targetRunId, controller.signal);
          if (controller.signal.aborted) return;
          setRun(loadedRun);
          if (loadedRun.status === "running") {
            attachLiveStream(loadedRun.run_id);
          }
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(
          err instanceof Error ? err.message : `Failed to load incident '${incidentId}'.`,
        );
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    };

    void loadWorkspace();
    return () => {
      controller.abort();
      closeStreamRef();
    };
  }, [incidentId, requestedRunId, attachLiveStream, closeStreamRef]);

  const handleStartInvestigation = useCallback(async () => {
    if (startingRun || isStreaming) return;
    setStartingRun(true);
    setError(null);
    try {
      const started = await startInvestigation(incidentId, {
        model_name: selectedModel,
      });
      // Immediately initialize optimistic running state and connect SSE stream
      setRun({
        run_id: started.run_id,
        incident_id: started.incident_id,
        status: "running",
        verification_status: null,
        first_pass_valid: null,
        model_name: started.model_name,
        provider: started.provider,
        prompt_version: "live",
        report: null,
        verification: null,
        quarantined_draft: null,
        quarantine_reason: null,
        error_message: null,
        tool_trace: [],
        evidence_map: {},
        feedback: [],
        approvals: [],
        input_tokens: 0,
        output_tokens: 0,
        estimated_cost_usd: 0,
        latency_ms: 0,
        retry_count: 0,
        created_at: new Date().toISOString(),
        completed_at: null,
      });
      attachLiveStream(started.run_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start AI investigation.");
    } finally {
      setStartingRun(false);
    }
  }, [incidentId, selectedModel, startingRun, isStreaming, attachLiveStream]);

  // Combine audited run evidence_map with incident telemetry fallbacks so every EV-* pill is inspectable
  const combinedEvidenceMap = useMemo<Record<string, EvidenceSnapshotRecord>>(() => {
    const merged: Record<string, EvidenceSnapshotRecord> = {};
    if (detail) {
      const inc = detail.incident;
      merged[inc.evidence_id] = {
        evidence_id: inc.evidence_id,
        tool_name: "get_incident_details",
        title: `Incident ${inc.incident_id}: ${inc.title}`,
        summary: `Severity=${inc.severity}, layer=${inc.layer}, root_table=${inc.root_table}`,
        payload: inc as unknown as Record<string, unknown>,
        captured_at: inc.detected_at,
      };
      for (const chk of detail.failed_checks) {
        merged[chk.evidence_id] = {
          evidence_id: chk.evidence_id,
          tool_name: "get_failed_checks",
          title: `Check ${chk.check_name} (${chk.status})`,
          summary: `[${chk.check_engine}] ${chk.table_name}: observed=${chk.observed_value} vs expected=${chk.expected_threshold}`,
          payload: chk as unknown as Record<string, unknown>,
          captured_at: chk.executed_at,
        };
      }
      if (detail.lineage.evidence_id) {
        merged[detail.lineage.evidence_id] = {
          evidence_id: detail.lineage.evidence_id,
          tool_name: "get_lineage",
          title: `Lineage DAG: ${detail.lineage.root_table}`,
          summary: `nodes=${detail.lineage.nodes.length}, edges=${detail.lineage.edges.length}, complete=${detail.lineage.lineage_complete}`,
          payload: detail.lineage as unknown as Record<string, unknown>,
          captured_at: detail.incident.detected_at,
        };
      }
      const metricEvId = detail.metric_history[0]?.evidence_id;
      if (metricEvId) {
        merged[metricEvId] = {
          evidence_id: metricEvId,
          tool_name: "get_metric_history",
          title: `Metric History: ${detail.incident.root_table}.${detail.incident.primary_metric}`,
          summary: `${detail.metric_history.length} daily observations loaded`,
          payload: {
            table_name: detail.incident.root_table,
            metric_name: detail.incident.primary_metric,
            total_points: detail.metric_history.length,
            latest_point: detail.metric_history[detail.metric_history.length - 1],
            anomalies: detail.metric_history.filter((p) => p.is_anomaly),
          },
          captured_at: detail.incident.detected_at,
        };
      }
      for (const rule of detail.business_rules) {
        merged[rule.evidence_id] = {
          evidence_id: rule.evidence_id,
          tool_name: "get_business_rules",
          title: `Business Rule ${rule.rule_id} (${rule.rule_type})`,
          summary: `${rule.table_name} owned by ${rule.owner} (criticality=${rule.criticality})`,
          payload: rule as unknown as Record<string, unknown>,
          captured_at: detail.incident.detected_at,
        };
      }
    }
    if (run?.evidence_map) {
      for (const [key, snap] of Object.entries(run.evidence_map)) {
        merged[key] = snap;
      }
    }
    return merged;
  }, [detail, run]);

  const handleOpenEvidence = useCallback((evId: string) => {
    setDrawerEvidenceId(evId);
  }, []);

  if (loading) {
    return (
      <div className="space-y-5">
        <div className="h-24 animate-pulse rounded-xl border border-[#1E293B] bg-[#111827]" />
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-[350px_1fr]">
          <div className="h-[540px] animate-pulse rounded-xl border border-[#1E293B] bg-[#111827]" />
          <div className="space-y-5">
            <div className="h-64 animate-pulse rounded-xl border border-[#1E293B] bg-[#111827]" />
            <div className="h-80 animate-pulse rounded-xl border border-[#1E293B] bg-[#111827]" />
          </div>
        </div>
      </div>
    );
  }

  if (!detail) {
    return (
      <Card className="p-8 text-center">
        <AlertCircle className="mx-auto h-8 w-8 text-rose-400" />
        <h1 className="mt-3 text-base font-semibold text-slate-100">Incident Not Found</h1>
        <p className="mt-1 text-xs text-slate-400">
          {error ?? `Incident '${incidentId}' could not be loaded from the backend.`}
        </p>
        <div className="mt-4">
          <Button asChild variant="outline" size="sm">
            <Link href="/">
              <ArrowLeft className="h-3.5 w-3.5" />
              Back to Command Overview
            </Link>
          </Button>
        </div>
      </Card>
    );
  }

  const { incident, failed_checks, lineage, metric_history, business_rules } = detail;

  const sevVariant =
    incident.severity === "critical"
      ? "rose"
      : incident.severity === "high"
        ? "amber"
        : incident.severity === "medium"
          ? "cyan"
          : "slate";

  return (
    <div className="space-y-5">
      {/* Top Header Bar */}
      <Card className="p-5">
        <div className="flex flex-col gap-4 xl:flex-row xl:items-start xl:justify-between">
          <div className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Link
                href="/"
                className="inline-flex items-center gap-1 rounded-md border border-[#1E293B] bg-[#090D16] px-2 py-1 text-[11px] text-slate-400 transition-colors hover:border-slate-600 hover:text-slate-100"
              >
                <ArrowLeft className="h-3 w-3" />
                Queue
              </Link>
              <span className="font-mono text-sm font-semibold text-cyan-400">
                {incident.incident_id}
              </span>
              <Badge variant={sevVariant} className="font-mono text-[10px] uppercase">
                {incident.severity}
              </Badge>
              <Badge variant="slate" className="font-mono text-[10px]">
                {incident.layer}
              </Badge>
              <Badge variant="outline" className="text-[10px]">
                {incident.business_domain}
              </Badge>
              <EvidencePill
                evidenceId={incident.evidence_id}
                size="xs"
                onClick={handleOpenEvidence}
              />
            </div>

            <h1 className="text-lg font-semibold tracking-tight text-slate-50 lg:text-xl">
              {incident.title}
            </h1>

            <p className="max-w-4xl text-xs leading-relaxed text-slate-400">
              {incident.description}
            </p>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 pt-1 font-mono text-[11px] text-slate-400">
              <span className="inline-flex items-center gap-1.5">
                <Database className="h-3.5 w-3.5 text-cyan-400" />
                <span className="text-slate-200">{incident.root_table}</span>
              </span>
              <span>Job: {incident.job_id}</span>
              <span>Detected: {formatShortDate(incident.detected_at)}</span>
            </div>
          </div>

          {/* Model selector + Run CTA */}
          <div className="flex shrink-0 flex-wrap items-center gap-2.5 xl:flex-nowrap">
            <div className="flex flex-col gap-1">
              <label
                htmlFor="model-selector"
                className="font-mono text-[10px] tracking-wider text-slate-500 uppercase"
              >
                Reasoning Model
              </label>
              <select
                id="model-selector"
                value={selectedModel}
                onChange={(e) => setSelectedModel(e.target.value)}
                disabled={isStreaming || startingRun}
                className="h-9 min-w-[190px] rounded-lg border border-[#1E293B] bg-[#090D16] px-3 font-mono text-xs text-slate-100 focus:border-cyan-500/60 focus:outline-none disabled:opacity-50"
              >
                {availableModels.map((model) => (
                  <option key={model} value={model}>
                    {model}
                  </option>
                ))}
              </select>
            </div>

            <div className="pt-4">
              <Button
                onClick={() => void handleStartInvestigation()}
                disabled={isStreaming || startingRun}
              >
                {isStreaming || startingRun ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Investigating...
                  </>
                ) : run ? (
                  <>
                    <RefreshCw className="h-3.5 w-3.5" />
                    Re-run AI Investigation
                  </>
                ) : (
                  <>
                    <Play className="h-3.5 w-3.5" />
                    Run AI Investigation
                  </>
                )}
              </Button>
            </div>
          </div>
        </div>
      </Card>

      {/* Error banner */}
      {error && (
        <div className="flex items-center gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
          <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {/* 2-Column Main Split: Left Rail (Live Agent Trace) + Main Canvas */}
      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[350px_minmax(0,1fr)]">
        {/* Left Rail */}
        <div className="lg:sticky lg:top-6">
          <LiveAgentTrace
            run={run}
            events={traceEvents}
            isStreaming={isStreaming}
            onSelectEvidence={handleOpenEvidence}
          />
        </div>

        {/* Main Canvas */}
        <div className="min-w-0 space-y-5">
          {/* Verified AI Investigation Report */}
          <InvestigationReportView
            run={run}
            isStreaming={isStreaming}
            onStartInvestigation={() => void handleStartInvestigation()}
            onSelectEvidence={handleOpenEvidence}
          />

          {/* Deterministic Failed Checks & Governance Rules Strip */}
          {(failed_checks.length > 0 || business_rules.length > 0) && (
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
              {/* Failed Checks */}
              <Card className="overflow-hidden">
                <div className="flex items-center justify-between border-b border-[#1E293B] bg-[#0D1321]/70 px-4 py-3">
                  <span className="flex items-center gap-2 text-xs font-semibold text-slate-100">
                    <ClipboardCheck className="h-3.5 w-3.5 text-amber-400" />
                    Deterministic DQ Checks ({failed_checks.length})
                  </span>
                  <span className="font-mono text-[10px] text-slate-500">Soda / Pre-ETL</span>
                </div>
                <div className="divide-y divide-[#1E293B]/60 p-3">
                  {failed_checks.length === 0 ? (
                    <p className="p-2 text-xs text-slate-500">
                      No failed deterministic checks recorded.
                    </p>
                  ) : (
                    failed_checks.map((chk) => (
                      <div key={chk.check_id} className="space-y-1.5 py-2.5 first:pt-1 last:pb-1">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-mono text-xs font-medium text-slate-100">
                            {chk.check_name}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <Badge
                              variant={
                                chk.status.toLowerCase() === "failed"
                                  ? "rose"
                                  : chk.status.toLowerCase() === "passed"
                                    ? "emerald"
                                    : "amber"
                              }
                              className="font-mono text-[10px] uppercase"
                            >
                              {chk.status}
                            </Badge>
                            <EvidencePill
                              evidenceId={chk.evidence_id}
                              size="xs"
                              onClick={handleOpenEvidence}
                            />
                          </div>
                        </div>
                        <p className="text-[11px] leading-relaxed text-slate-400">{chk.details}</p>
                        <div className="flex flex-wrap gap-3 font-mono text-[10px] text-slate-500">
                          <span>Observed: {chk.observed_value}</span>
                          <span>Expected: {chk.expected_threshold}</span>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </Card>

              {/* Business Rules & Ownership */}
              <Card className="overflow-hidden">
                <div className="flex items-center justify-between border-b border-[#1E293B] bg-[#0D1321]/70 px-4 py-3">
                  <span className="flex items-center gap-2 text-xs font-semibold text-slate-100">
                    <BookOpen className="h-3.5 w-3.5 text-emerald-400" />
                    Business Rules &amp; SLA Ownership ({business_rules.length})
                  </span>
                  <span className="font-mono text-[10px] text-slate-500">Governance</span>
                </div>
                <div className="divide-y divide-[#1E293B]/60 p-3">
                  {business_rules.length === 0 ? (
                    <p className="p-2 text-xs text-slate-500">
                      No business rules registered for {incident.root_table}.
                    </p>
                  ) : (
                    business_rules.map((rule) => (
                      <div key={rule.rule_id} className="space-y-1.5 py-2.5 first:pt-1 last:pb-1">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-xs font-medium text-slate-100">
                            {rule.owner}{" "}
                            <span className="font-mono text-[10px] text-slate-400">
                              ({rule.rule_type})
                            </span>
                          </span>
                          <div className="flex items-center gap-1.5">
                            {rule.sla_time_eet && (
                              <Badge variant="cyan" className="font-mono text-[10px]">
                                SLA {rule.sla_time_eet}
                              </Badge>
                            )}
                            <EvidencePill
                              evidenceId={rule.evidence_id}
                              size="xs"
                              onClick={handleOpenEvidence}
                            />
                          </div>
                        </div>
                        <p className="text-[11px] leading-relaxed text-slate-400">
                          {rule.tolerance_description}
                        </p>
                        <div className="font-mono text-[10px] text-slate-500">
                          Escalation: {rule.escalation_channel}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </Card>
            </div>
          )}

          {/* Interactive Blast Radius Lineage DAG */}
          <LineageGraphView lineage={lineage} onSelectEvidence={handleOpenEvidence} />

          {/* 90-Day Metric & Anomaly Band Chart */}
          <MetricAnomalyChart
            points={metric_history}
            tableName={incident.root_table}
            metricName={incident.primary_metric}
            onSelectEvidence={handleOpenEvidence}
          />

          {/* Human-in-the-Loop Remediation Actions & Engineer Feedback */}
          {run && run.report && (
            <ReviewActionPanel
              run={run}
              onRunUpdated={async () => {
                await fetchRunDetails(run.run_id);
              }}
            />
          )}
        </div>
      </div>

      {/* Right Slide-Over Evidence Drawer */}
      <EvidenceDrawer
        open={drawerEvidenceId !== null}
        evidenceId={drawerEvidenceId}
        evidenceMap={combinedEvidenceMap}
        onSelectEvidence={setDrawerEvidenceId}
        onClose={() => setDrawerEvidenceId(null)}
      />
    </div>
  );
}

function IncidentWorkspaceRouteShell() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const incidentId = decodeURIComponent(params.id);
  const requestedRunId = searchParams.get("run_id");

  return (
    <IncidentWorkspaceContent
      key={`${incidentId}::${requestedRunId ?? "latest"}`}
      incidentId={incidentId}
      requestedRunId={requestedRunId}
    />
  );
}

export default function IncidentWorkspacePage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-5">
          <div className="h-24 animate-pulse rounded-xl border border-[#1E293B] bg-[#111827]" />
          <div
            className={cn(
              "h-[520px] animate-pulse rounded-xl border border-[#1E293B] bg-[#111827]",
            )}
          />
        </div>
      }
    >
      <IncidentWorkspaceRouteShell />
    </Suspense>
  );
}
