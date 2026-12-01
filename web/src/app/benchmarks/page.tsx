"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  AlertCircle,
  Award,
  BarChart3,
  Clock,
  Cpu,
  DollarSign,
  RefreshCw,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { getBenchmarks } from "@/lib/api";
import type { BenchmarkResultRow } from "@/lib/types";
import { cn, formatCost, formatPercent, formatShortDate } from "@/lib/utils";

interface NormalizedBenchmark {
  id: string;
  modelName: string;
  provider: string;
  isLocal: boolean;
  evaluatedAt: string | null;
  casesCount: number | null;
  schemaCompliancePct: number;
  firstPassGroundednessPct: number;
  finalGroundednessPct: number;
  abstentionAccuracyPct: number;
  rootCauseMatchPct: number;
  impactF1: number | null;
  p50LatencySec: number;
  p95LatencySec: number | null;
  costPer100Usd: number;
}

function toNumber(value: unknown, fallback = 0): number {
  if (typeof value === "number" && !Number.isNaN(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (!Number.isNaN(parsed)) return parsed;
  }
  return fallback;
}

function normalizeRow(row: BenchmarkResultRow, idx: number): NormalizedBenchmark {
  const modelName = String(row.model_name ?? row.model ?? `model-${idx + 1}`);
  const provider = String(row.provider ?? "unknown");
  const isLocal =
    provider.toLowerCase().includes("openai_compatible") ||
    provider.toLowerCase().includes("local") ||
    provider.toLowerCase().includes("ollama") ||
    modelName.toLowerCase().includes("gemma") ||
    modelName.toLowerCase().includes("qwen") ||
    modelName.toLowerCase().includes("llama");

  const p50Ms = toNumber(row.p50_latency_ms, 0);
  const p95Ms = row.p95_latency_ms !== undefined ? toNumber(row.p95_latency_ms, 0) : null;

  return {
    id: `${modelName}-${provider}-${idx}`,
    modelName,
    provider,
    isLocal,
    evaluatedAt:
      typeof row.evaluated_at === "string"
        ? row.evaluated_at
        : typeof row.timestamp === "string"
          ? row.timestamp
          : null,
    casesCount:
      row.cases_count !== undefined
        ? toNumber(row.cases_count)
        : row.total_cases !== undefined
          ? toNumber(row.total_cases)
          : null,
    schemaCompliancePct: toNumber(row.schema_compliance_pct, 0),
    firstPassGroundednessPct: toNumber(row.first_pass_groundedness_pct, 0),
    finalGroundednessPct: toNumber(row.final_groundedness_pct, 0),
    abstentionAccuracyPct: toNumber(row.abstention_accuracy_pct, 0),
    rootCauseMatchPct: toNumber(row.root_cause_match_pct, 0),
    impactF1: row.impact_f1 !== undefined ? toNumber(row.impact_f1) : null,
    p50LatencySec: Number((p50Ms / 1000).toFixed(2)),
    p95LatencySec: p95Ms !== null ? Number((p95Ms / 1000).toFixed(2)) : null,
    costPer100Usd: toNumber(row.est_cost_per_100_incidents_usd, 0),
  };
}

interface BenchmarkTooltipProps {
  active?: boolean;
  label?: string;
  payload?: Array<{
    name?: string;
    value?: number;
    color?: string;
  }>;
}

function BenchmarkBarTooltip({ active, label, payload }: BenchmarkTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  return (
    <div className="rounded-xl border border-[#2A3954] bg-[#0B101B]/95 p-3 text-xs shadow-2xl">
      <div className="border-b border-[#1E293B] pb-1.5 font-mono font-semibold text-slate-100">
        {label}
      </div>
      <div className="mt-2 space-y-1 font-mono text-[11px]">
        {payload.map((entry, idx) => (
          <div key={idx} className="flex items-center justify-between gap-4">
            <span className="flex items-center gap-1.5 text-slate-300">
              <span
                className="h-2 w-2 rounded-full"
                style={{ backgroundColor: entry.color ?? "#06B6D4" }}
              />
              {entry.name}
            </span>
            <span className="font-semibold text-slate-100">
              {typeof entry.value === "number" ? `${entry.value.toFixed(1)}%` : "—"}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function BenchmarksPage() {
  const [rows, setRows] = useState<BenchmarkResultRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [refreshNonce, setRefreshNonce] = useState(0);

  useEffect(() => {
    const controller = new AbortController();

    async function loadBenchmarks() {
      try {
        const data = await getBenchmarks(controller.signal);
        if (controller.signal.aborted) return;
        setRows(data);
        setError(null);
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Failed to load benchmark results.");
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    }

    void loadBenchmarks();
    return () => controller.abort();
  }, [refreshNonce]);

  const handleManualRefresh = () => {
    setRefreshing(true);
    setRefreshNonce((n) => n + 1);
  };

  const benchmarks = useMemo(() => rows.map(normalizeRow), [rows]);

  const leaders = useMemo(() => {
    if (benchmarks.length === 0) return null;
    const bestGrounded = [...benchmarks].sort(
      (a, b) => b.finalGroundednessPct - a.finalGroundednessPct,
    )[0];
    const bestAbstention = [...benchmarks].sort(
      (a, b) => b.abstentionAccuracyPct - a.abstentionAccuracyPct,
    )[0];
    const fastest = [...benchmarks].sort((a, b) => a.p50LatencySec - b.p50LatencySec)[0];
    const lowestCost = [...benchmarks].sort((a, b) => a.costPer100Usd - b.costPer100Usd)[0];
    return { bestGrounded, bestAbstention, fastest, lowestCost };
  }, [benchmarks]);

  const chartData = useMemo(
    () =>
      benchmarks.map((b) => ({
        name: b.modelName,
        "First-Pass Groundedness": b.firstPassGroundednessPct,
        "Post-Retry Groundedness": b.finalGroundednessPct,
        "Abstention Accuracy": b.abstentionAccuracyPct,
        "Root-Cause Match": b.rootCauseMatchPct,
      })),
    [benchmarks],
  );

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="flex items-center gap-2 text-xs font-medium text-cyan-400">
            <BarChart3 className="h-3.5 w-3.5" />
            <span className="font-mono tracking-wide uppercase">
              Model Benchmark &amp; Evaluation Lab
            </span>
          </div>
          <h1 className="mt-1.5 text-2xl font-semibold tracking-tight text-slate-50">
            Enterprise Gemini vs. Local Quantized Benchmarks
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Automated golden-set grading across groundedness, trap abstention, root-cause accuracy,
            latency, and cost per 100 incidents.
          </p>
        </div>

        <Button
          variant="outline"
          size="sm"
          onClick={handleManualRefresh}
          disabled={refreshing}
        >
          <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />
          Reload Results
        </Button>
      </div>

      {error && (
        <div className="flex items-center gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-xs text-rose-200">
          <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <Card key={i} className="h-28 animate-pulse p-5" />
            ))}
          </div>
          <Card className="h-80 animate-pulse p-5" />
        </div>
      ) : benchmarks.length === 0 ? (
        <Card className="overflow-hidden border-[#1E293B] bg-[#111827] p-8">
          <div className="mx-auto max-w-2xl text-center">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl border border-cyan-500/35 bg-cyan-500/10 text-cyan-400">
              <Cpu className="h-6 w-6" />
            </div>
            <h2 className="mt-4 text-base font-semibold text-slate-100">
              No Benchmark Runs Recorded Yet
            </h2>
            <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
              <code className="rounded bg-[#090D16] px-1.5 py-0.5 font-mono text-cyan-300">
                data/benchmark_results.json
              </code>{" "}
              is currently empty. Run the automated evaluation harness (Milestone 6) against Gemini
              models and local OpenAI-compatible models to populate live executive comparison charts
              here automatically.
            </p>

            <div className="mt-6 space-y-2 rounded-xl border border-[#1E293B] bg-[#090D16] p-4 text-left font-mono text-[11px] text-slate-300">
              <div className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
                <Terminal className="h-3 w-3 text-cyan-400" />
                Example Benchmark CLI Runs
              </div>
              <div className="overflow-x-auto rounded bg-[#0D1321] px-3 py-2 text-emerald-300">
                uv run python evals/benchmark.py --provider gemini_api --model gemini-4-hydrogen
              </div>
              <div className="overflow-x-auto rounded bg-[#0D1321] px-3 py-2 text-cyan-300">
                uv run python evals/benchmark.py --provider openai_compatible --base-url
                http://localhost:11434/v1 --model gemma4-e2b-ft
              </div>
            </div>

            <div className="mt-6 grid grid-cols-2 gap-3 text-left sm:grid-cols-4">
              {[
                { label: "Groundedness %", desc: "First-pass & post-retry citation validity" },
                { label: "Abstention %", desc: "Insufficient-evidence trap compliance" },
                { label: "Root-Cause Match", desc: "Golden keyword & impact asset F1" },
                { label: "Latency & Cost", desc: "P50 / P95 sec & USD per 100 runs" },
              ].map((item) => (
                <div
                  key={item.label}
                  className="rounded-lg border border-[#1E293B] bg-[#0B1120] p-3"
                >
                  <div className="text-xs font-semibold text-slate-200">{item.label}</div>
                  <div className="mt-1 text-[11px] text-slate-500">{item.desc}</div>
                </div>
              ))}
            </div>
          </div>
        </Card>
      ) : (
        <>
          {/* Summary Leader Cards */}
          {leaders && (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
              <Card className="p-5">
                <div className="flex items-center justify-between text-xs text-slate-400">
                  <span>Top Post-Retry Groundedness</span>
                  <ShieldCheck className="h-4 w-4 text-emerald-400" />
                </div>
                <div className="mt-2 font-mono text-2xl font-semibold text-emerald-400">
                  {formatPercent(leaders.bestGrounded.finalGroundednessPct, 1)}
                </div>
                <div className="mt-1 truncate font-mono text-xs text-slate-300">
                  {leaders.bestGrounded.modelName}
                </div>
              </Card>

              <Card className="p-5">
                <div className="flex items-center justify-between text-xs text-slate-400">
                  <span>Top Abstention Accuracy</span>
                  <Award className="h-4 w-4 text-cyan-400" />
                </div>
                <div className="mt-2 font-mono text-2xl font-semibold text-cyan-300">
                  {formatPercent(leaders.bestAbstention.abstentionAccuracyPct, 1)}
                </div>
                <div className="mt-1 truncate font-mono text-xs text-slate-300">
                  {leaders.bestAbstention.modelName}
                </div>
              </Card>

              <Card className="p-5">
                <div className="flex items-center justify-between text-xs text-slate-400">
                  <span>Fastest P50 Latency</span>
                  <Clock className="h-4 w-4 text-amber-400" />
                </div>
                <div className="mt-2 font-mono text-2xl font-semibold text-slate-100">
                  {leaders.fastest.p50LatencySec}s
                </div>
                <div className="mt-1 truncate font-mono text-xs text-slate-300">
                  {leaders.fastest.modelName}
                </div>
              </Card>

              <Card className="p-5">
                <div className="flex items-center justify-between text-xs text-slate-400">
                  <span>Lowest Cost / 100 Incidents</span>
                  <DollarSign className="h-4 w-4 text-emerald-400" />
                </div>
                <div className="mt-2 font-mono text-2xl font-semibold text-slate-100">
                  {formatCost(leaders.lowestCost.costPer100Usd)}
                </div>
                <div className="mt-1 truncate font-mono text-xs text-slate-300">
                  {leaders.lowestCost.modelName}
                </div>
              </Card>
            </div>
          )}

          {/* Recharts Grouped Bar Comparison Chart */}
          <Card className="overflow-hidden">
            <div className="border-b border-[#1E293B] bg-[#0D1321]/70 px-5 py-3.5">
              <h2 className="text-sm font-semibold text-slate-100">
                Reliability Quality Scorecard by Model (%)
              </h2>
              <p className="text-xs text-slate-400">
                Comparing first-pass groundedness, post-retry groundedness, trap abstention
                accuracy, and root-cause match across evaluated models.
              </p>
            </div>
            <div className="p-5">
              <div className="h-[340px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={chartData}
                    margin={{ top: 12, right: 20, left: 0, bottom: 8 }}
                    barGap={4}
                  >
                    <CartesianGrid stroke="#1E293B" strokeDasharray="3 3" vertical={false} />
                    <XAxis
                      dataKey="name"
                      stroke="#64748B"
                      tick={{ fill: "#CBD5E1", fontSize: 11 }}
                      tickLine={false}
                    />
                    <YAxis
                      domain={[0, 100]}
                      stroke="#64748B"
                      tick={{ fill: "#94A3B8", fontSize: 11 }}
                      tickLine={false}
                      axisLine={false}
                      tickFormatter={(v: number) => `${v}%`}
                    />
                    <Tooltip
                      content={<BenchmarkBarTooltip />}
                      cursor={{ fill: "rgba(30, 41, 59, 0.4)" }}
                    />
                    <Legend
                      wrapperStyle={{ fontSize: "12px", color: "#94A3B8", paddingTop: "12px" }}
                    />
                    <Bar
                      dataKey="First-Pass Groundedness"
                      fill="#06B6D4"
                      radius={[4, 4, 0, 0]}
                    />
                    <Bar
                      dataKey="Post-Retry Groundedness"
                      fill="#10B981"
                      radius={[4, 4, 0, 0]}
                    />
                    <Bar dataKey="Abstention Accuracy" fill="#F59E0B" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="Root-Cause Match" fill="#818CF8" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </Card>

          {/* Side-by-Side Executive Comparison Table */}
          <Card className="overflow-hidden">
            <div className="border-b border-[#1E293B] bg-[#0D1321]/70 px-5 py-3.5">
              <h2 className="text-sm font-semibold text-slate-100">
                Side-by-Side Model Evaluation Matrix
              </h2>
              <p className="text-xs text-slate-400">
                Quantitative decision table for enterprise cloud vs. on-prem local deployment.
              </p>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr className="border-b border-[#1E293B] bg-[#0B1120] text-[11px] font-semibold tracking-wider text-slate-400 uppercase">
                    <th className="px-4 py-3">Model &amp; Deployment</th>
                    <th className="px-4 py-3 text-right">1st-Pass Grounded</th>
                    <th className="px-4 py-3 text-right">Post-Retry Grounded</th>
                    <th className="px-4 py-3 text-right">Abstention Acc.</th>
                    <th className="px-4 py-3 text-right">Root-Cause Match</th>
                    <th className="px-4 py-3 text-right">P50 Latency</th>
                    <th className="px-4 py-3 text-right">Cost / 100 Inc.</th>
                    <th className="px-4 py-3 text-right">Evaluated</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#1E293B]/70 font-mono text-xs">
                  {benchmarks.map((row) => (
                    <tr key={row.id} className="transition-colors hover:bg-[#162033]/50">
                      <td className="px-4 py-3.5 font-sans">
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-semibold text-slate-100">
                            {row.modelName}
                          </span>
                          <Badge
                            variant={row.isLocal ? "amber" : "cyan"}
                            className="font-mono text-[10px]"
                          >
                            {row.isLocal ? "LOCAL" : "ENTERPRISE"}
                          </Badge>
                        </div>
                        <div className="mt-0.5 font-mono text-[10px] text-slate-500">
                          {row.provider}
                          {row.casesCount ? ` · ${row.casesCount} cases` : ""}
                        </div>
                      </td>
                      <td className="px-4 py-3.5 text-right text-cyan-300">
                        {formatPercent(row.firstPassGroundednessPct, 1)}
                      </td>
                      <td className="px-4 py-3.5 text-right font-semibold text-emerald-400">
                        {formatPercent(row.finalGroundednessPct, 1)}
                      </td>
                      <td className="px-4 py-3.5 text-right text-amber-300">
                        {formatPercent(row.abstentionAccuracyPct, 1)}
                      </td>
                      <td className="px-4 py-3.5 text-right text-slate-100">
                        {formatPercent(row.rootCauseMatchPct, 1)}
                      </td>
                      <td className="px-4 py-3.5 text-right text-slate-200">
                        {row.p50LatencySec}s
                      </td>
                      <td className="px-4 py-3.5 text-right text-slate-200">
                        {formatCost(row.costPer100Usd)}
                      </td>
                      <td className="px-4 py-3.5 text-right text-[11px] text-slate-400">
                        {formatShortDate(row.evaluatedAt)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}
