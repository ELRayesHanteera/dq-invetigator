"use client";

import { useMemo } from "react";
import {
  AlertTriangle,
  BarChart2,
  BookOpen,
  CheckCircle2,
  ClipboardCheck,
  Database,
  GitBranch,
  History,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Terminal,
  Wrench,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EvidencePill } from "@/components/ui/evidence-pill";
import type {
  InvestigationRunDetail,
  SSETraceEvent,
  VerificationIssue,
} from "@/lib/types";
import { cn, formatCost, formatLatency } from "@/lib/utils";

interface LiveAgentTraceProps {
  run: InvestigationRunDetail | null;
  events: SSETraceEvent[];
  isStreaming: boolean;
  onSelectEvidence: (evidenceId: string) => void;
}

interface ToolStepView {
  key: string;
  toolName: string;
  args: Record<string, unknown>;
  status: "running" | "done" | "budget_exceeded";
  latencyMs?: number;
  evidenceIds: string[];
  recordCount?: number;
  callNumber?: number;
}

function getToolMeta(toolName: string) {
  switch (toolName) {
    case "get_incident_details":
      return { label: "Incident Telemetry", icon: Database };
    case "get_failed_checks":
      return { label: "Deterministic DQ Checks", icon: ClipboardCheck };
    case "get_metric_history":
      return { label: "90-Day Metric History", icon: BarChart2 };
    case "get_airflow_logs":
      return { label: "Airflow Task Logs", icon: Terminal };
    case "get_lineage":
      return { label: "Blast Radius Lineage", icon: GitBranch };
    case "get_business_rules":
      return { label: "Business Rules & SLAs", icon: BookOpen };
    case "get_similar_past_incidents":
      return { label: "Historical Incident Match", icon: History };
    default:
      return { label: toolName, icon: Wrench };
  }
}

function formatArgsInline(args: Record<string, unknown>): string {
  const entries = Object.entries(args);
  if (entries.length === 0) return "";
  return entries
    .map(([k, v]) => `${k}=${typeof v === "string" ? `"${v}"` : String(v)}`)
    .join(", ");
}

export function LiveAgentTrace({
  run,
  events,
  isStreaming,
  onSelectEvidence,
}: LiveAgentTraceProps) {
  const { toolSteps, retryEvents, latestVerificationEvent, failedEvent } = useMemo(() => {
    const stepsMap = new Map<string, ToolStepView>();
    const orderedKeys: string[] = [];
    const retries: Array<{ retryNumber: number; maxRetries: number; issues: VerificationIssue[] }> =
      [];
    let lastVerif: SSETraceEvent | null = null;
    let lastFailed: SSETraceEvent | null = null;

    if (events.length > 0) {
      let fallbackIdx = 0;
      for (const ev of events) {
        if (ev.event_type === "tool_called") {
          const callNum = ev.call_number ?? ++fallbackIdx;
          const key = `call-${callNum}`;
          if (!stepsMap.has(key)) {
            orderedKeys.push(key);
          }
          stepsMap.set(key, {
            key,
            toolName: ev.tool_name ?? "unknown_tool",
            args: ev.args ?? {},
            status: "running",
            evidenceIds: [],
            callNumber: callNum,
          });
        } else if (ev.event_type === "tool_returned") {
          const callNum = ev.call_number ?? ++fallbackIdx;
          const key = `call-${callNum}`;
          const existing = stepsMap.get(key);
          if (!existing) {
            orderedKeys.push(key);
          }
          stepsMap.set(key, {
            key,
            toolName: ev.tool_name ?? existing?.toolName ?? "unknown_tool",
            args: ev.args ?? existing?.args ?? {},
            status: ev.budget_exceeded ? "budget_exceeded" : "done",
            latencyMs: ev.latency_ms,
            evidenceIds: ev.evidence_ids ?? [],
            recordCount: ev.record_count,
            callNumber: callNum,
          });
        } else if (ev.event_type === "verification_failed_retrying") {
          retries.push({
            retryNumber: ev.retry_number ?? retries.length + 1,
            maxRetries: ev.max_retries ?? 2,
            issues: ev.issues ?? [],
          });
        } else if (ev.event_type === "verification_checked") {
          lastVerif = ev;
        } else if (ev.event_type === "investigation_failed") {
          lastFailed = ev;
        }
      }
    } else if (run?.tool_trace?.length) {
      run.tool_trace.forEach((trace, idx) => {
        const key = `trace-${trace.call_number ?? idx + 1}`;
        orderedKeys.push(key);
        stepsMap.set(key, {
          key,
          toolName: trace.tool_name,
          args: trace.args ?? {},
          status: trace.budget_exceeded ? "budget_exceeded" : "done",
          latencyMs: trace.latency_ms,
          evidenceIds: trace.evidence_ids ?? [],
          recordCount: trace.record_count,
          callNumber: trace.call_number ?? idx + 1,
        });
      });
    }

    return {
      toolSteps: orderedKeys.map((k) => stepsMap.get(k)!),
      retryEvents: retries,
      latestVerificationEvent: lastVerif,
      failedEvent: lastFailed,
    };
  }, [events, run]);

  const verification = run?.verification;
  const verificationStatus = run?.verification_status;
  const runStatus = run?.status ?? (isStreaming ? "running" : null);

  const totalTokens = (run?.input_tokens ?? 0) + (run?.output_tokens ?? 0);
  const citedCount =
    verification?.cited_ids.length ?? latestVerificationEvent?.cited_ids?.length ?? 0;
  const issuesList = verification?.issues ?? latestVerificationEvent?.issues ?? [];

  return (
    <Card className="flex flex-col overflow-hidden border-[#1E293B] bg-[#0D1321]/90">
      {/* Header */}
      <div className="border-b border-[#1E293B] bg-[#111827] px-4 py-3.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-cyan-400" />
            <h2 className="text-xs font-semibold tracking-wide text-slate-100 uppercase">
              Live Agent Trace
            </h2>
          </div>

          {isStreaming || runStatus === "running" ? (
            <Badge variant="cyan" className="font-mono text-[10px]">
              <Loader2 className="h-3 w-3 animate-spin" />
              STREAMING SSE
            </Badge>
          ) : verificationStatus === "verified" ? (
            <Badge variant="emerald" className="font-mono text-[10px]">
              <CheckCircle2 className="h-3 w-3" />
              VERIFIED
            </Badge>
          ) : verificationStatus === "quarantined" ? (
            <Badge variant="rose" className="font-mono text-[10px]">
              <ShieldAlert className="h-3 w-3" />
              QUARANTINED
            </Badge>
          ) : runStatus === "failed" ? (
            <Badge variant="rose" className="font-mono text-[10px]">
              <XCircle className="h-3 w-3" />
              FAILED
            </Badge>
          ) : (
            <Badge variant="slate" className="font-mono text-[10px]">
              IDLE
            </Badge>
          )}
        </div>

        {run && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-slate-400">
            <span>{run.run_id}</span>
            <span className="text-cyan-300/90">{run.model_name}</span>
          </div>
        )}
      </div>

      {/* Tool Trace Timeline */}
      <div className="flex-1 space-y-2.5 p-4">
        {toolSteps.length === 0 && !isStreaming && !run ? (
          <div className="rounded-lg border border-dashed border-[#1E293B] bg-[#090D16]/70 px-4 py-8 text-center">
            <Terminal className="mx-auto h-6 w-6 text-slate-600" />
            <p className="mt-2 text-xs font-medium text-slate-300">No investigation trace yet</p>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
              Launch an AI investigation to stream read-only tool calls, evidence capture, and
              deterministic verification in real time.
            </p>
          </div>
        ) : (
          <ol className="relative space-y-2.5 before:absolute before:top-3 before:bottom-3 before:left-[15px] before:w-px before:bg-[#1E293B]">
            {toolSteps.map((step) => {
              const meta = getToolMeta(step.toolName);
              const Icon = meta.icon;
              const argsText = formatArgsInline(step.args);
              return (
                <li key={step.key} className="relative pl-9">
                  {/* Timeline node */}
                  <div
                    className={cn(
                      "absolute top-2 left-1.5 flex h-5 w-5 items-center justify-center rounded-full border",
                      step.status === "running" &&
                        "border-cyan-400/70 bg-cyan-500/20 text-cyan-300",
                      step.status === "done" &&
                        "border-emerald-500/50 bg-emerald-500/15 text-emerald-400",
                      step.status === "budget_exceeded" &&
                        "border-amber-500/50 bg-amber-500/15 text-amber-400",
                    )}
                  >
                    {step.status === "running" ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : step.status === "budget_exceeded" ? (
                      <AlertTriangle className="h-3 w-3" />
                    ) : (
                      <Icon className="h-3 w-3" />
                    )}
                  </div>

                  {/* Step card */}
                  <div
                    className={cn(
                      "rounded-lg border bg-[#111827] p-2.5 transition-all",
                      step.status === "running"
                        ? "border-cyan-500/40 shadow-[0_0_16px_-6px_rgba(6,182,212,0.5)]"
                        : "border-[#1E293B]",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-mono text-[11px] font-semibold text-slate-100">
                        {step.toolName}
                      </span>
                      <span className="shrink-0 font-mono text-[10px] text-slate-400">
                        {step.status === "running" ? "running..." : formatLatency(step.latencyMs)}
                      </span>
                    </div>

                    {argsText && (
                      <p
                        className="mt-1 truncate font-mono text-[10px] text-slate-400"
                        title={argsText}
                      >
                        {argsText}
                      </p>
                    )}

                    <div className="mt-2 flex flex-wrap items-center justify-between gap-1.5">
                      <span className="text-[10px] text-slate-500">
                        {step.status === "budget_exceeded"
                          ? "Tool call budget cap hit"
                          : step.status === "running"
                            ? "Read-only query executing..."
                            : `${step.evidenceIds.length} EV captured · ${step.recordCount ?? 0} rec`}
                      </span>
                    </div>

                    {step.evidenceIds.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {step.evidenceIds.map((evId) => (
                          <EvidencePill
                            key={evId}
                            evidenceId={evId}
                            size="xs"
                            onClick={onSelectEvidence}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                </li>
              );
            })}

            {isStreaming && (
              <li className="relative pl-9">
                <div className="absolute top-2 left-1.5 flex h-5 w-5 items-center justify-center rounded-full border border-cyan-500/40 bg-cyan-500/10 text-cyan-400">
                  <Loader2 className="h-3 w-3 animate-spin" />
                </div>
                <div className="rounded-lg border border-cyan-500/25 bg-cyan-500/5 px-3 py-2 text-[11px] text-cyan-200">
                  Synthesizing evidence-grounded report &amp; validating citations...
                </div>
              </li>
            )}
          </ol>
        )}

        {/* Self-Correction Retry Banners */}
        {retryEvents.map((retry) => (
          <div
            key={retry.retryNumber}
            className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs"
          >
            <div className="flex items-center gap-1.5 font-semibold text-amber-300">
              <RefreshCw className="h-3.5 w-3.5" />
              Verifier Caught Issue — Self-Correction Retry {retry.retryNumber}/{retry.maxRetries}
            </div>
            <ul className="mt-1.5 space-y-1 text-[11px] text-amber-200/85">
              {retry.issues.map((issue, idx) => (
                <li key={idx} className="font-mono">
                  [{issue.code}] {issue.offending_value ?? issue.message}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>

      {/* Deterministic Verification Gate Card */}
      <div className="border-t border-[#1E293B] bg-[#0B101B] p-4">
        <div className="mb-2 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
          Deterministic Verification Gate
        </div>

        {verificationStatus === "verified" ? (
          <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3.5">
            <div className="flex items-start gap-2.5">
              <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-emerald-400" />
              <div className="min-w-0">
                <p className="text-xs font-semibold text-emerald-200">
                  Verified: 100% of cited evidence IDs grounded (0 hallucinations)
                </p>
                <p className="mt-1 text-[11px] text-emerald-300/80">
                  {citedCount} unique EV-* citation{citedCount === 1 ? "" : "s"} verified against
                  EvidenceLedger
                  {run && run.retry_count > 0
                    ? ` · Self-corrected in ${run.retry_count} retry`
                    : " · Passed on first pass"}
                </p>
              </div>
            </div>

            <div className="mt-3 grid grid-cols-3 gap-2 border-t border-emerald-500/20 pt-2.5 font-mono text-[10px]">
              <div>
                <div className="text-slate-400">Retries</div>
                <div className="font-semibold text-slate-100">{run?.retry_count ?? 0}</div>
              </div>
              <div>
                <div className="text-slate-400">Tokens</div>
                <div className="font-semibold text-slate-100">
                  {totalTokens > 0 ? totalTokens.toLocaleString("en-US") : "—"}
                </div>
              </div>
              <div>
                <div className="text-slate-400">Latency / Cost</div>
                <div className="font-semibold text-slate-100">
                  {formatLatency(run?.latency_ms)} · {formatCost(run?.estimated_cost_usd)}
                </div>
              </div>
            </div>
          </div>
        ) : verificationStatus === "quarantined" ? (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3.5">
            <div className="flex items-start gap-2.5">
              <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" />
              <div className="min-w-0">
                <p className="text-xs font-semibold text-rose-200">
                  Quarantined: Unverified Draft Blocked
                </p>
                <p className="mt-1 text-[11px] text-rose-300/85">
                  Failed verification after {run?.retry_count ?? 0} retry attempt(s). Safe{" "}
                  <code className="font-mono">insufficient_evidence</code> fallback emitted.
                </p>
                {issuesList.length > 0 && (
                  <ul className="mt-2 space-y-1 font-mono text-[10px] text-rose-200/90">
                    {issuesList.map((iss, idx) => (
                      <li key={idx}>
                        • [{iss.code}] {iss.message}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          </div>
        ) : runStatus === "failed" || failedEvent ? (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-3.5">
            <div className="flex items-start gap-2">
              <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
              <div className="min-w-0">
                <p className="text-xs font-semibold text-rose-200">Investigation Run Failed</p>
                <p className="mt-1 break-words font-mono text-[11px] text-rose-300/85">
                  {run?.error_message ?? failedEvent?.error_message ?? "Unknown execution error."}
                </p>
              </div>
            </div>
          </div>
        ) : (
          <div className="rounded-xl border border-[#1E293B] bg-[#111827] p-3.5 text-[11px] text-slate-400">
            <div className="flex items-center gap-2 font-medium text-slate-300">
              <ShieldCheck className="h-4 w-4 text-cyan-400" />
              {isStreaming ? "Gate Armed — Checking Output..." : "Gate Armed (Zero Unverified Reports)"}
            </div>
            <p className="mt-1 leading-relaxed text-slate-500">
              Every EV-* citation and impacted asset will be checked deterministically before any
              report is displayed.
            </p>
          </div>
        )}
      </div>
    </Card>
  );
}
