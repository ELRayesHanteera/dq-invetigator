"use client";

import { useMemo, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Activity, AlertTriangle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EvidencePill } from "@/components/ui/evidence-pill";
import type { MetricPoint } from "@/lib/types";
import { cn, formatCompactNumber } from "@/lib/utils";

interface MetricAnomalyChartProps {
  points: MetricPoint[];
  tableName: string;
  metricName: string;
  onSelectEvidence?: (evidenceId: string) => void;
}

interface ChartRow extends MetricPoint {
  shortDate: string;
  bandBase: number;
  bandHeight: number;
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{ payload?: ChartRow }>;
}

function MetricTooltip({ active, payload }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0]?.payload;
  if (!row) return null;

  const deltaPct =
    row.expected_median > 0
      ? (((row.value - row.expected_median) / row.expected_median) * 100).toFixed(1)
      : null;

  return (
    <div className="rounded-xl border border-[#2A3954] bg-[#0B101B]/95 p-3 text-xs shadow-2xl backdrop-blur">
      <div className="flex items-center justify-between gap-4 border-b border-[#1E293B] pb-1.5">
        <span className="font-mono font-semibold text-slate-100">
          {row.metric_date} ({row.weekday})
        </span>
        {row.is_anomaly && (
          <Badge variant="rose" className="font-mono text-[9px]">
            ANOMALY
          </Badge>
        )}
      </div>

      <div className="mt-2 space-y-1 font-mono text-[11px]">
        <div className="flex items-center justify-between gap-5">
          <span className="text-slate-400">Observed:</span>
          <span className={cn("font-semibold", row.is_anomaly ? "text-rose-400" : "text-cyan-300")}>
            {row.value.toLocaleString("en-US")} {row.unit}
          </span>
        </div>
        <div className="flex items-center justify-between gap-5">
          <span className="text-slate-400">Weekday Median:</span>
          <span className="text-emerald-300">
            {row.expected_median.toLocaleString("en-US")} {row.unit}
          </span>
        </div>
        <div className="flex items-center justify-between gap-5">
          <span className="text-slate-400">MAD Band:</span>
          <span className="text-slate-300">
            {Math.round(row.lower_bound).toLocaleString("en-US")} –{" "}
            {Math.round(row.upper_bound).toLocaleString("en-US")}
          </span>
        </div>
        {deltaPct !== null && (
          <div className="flex items-center justify-between gap-5 border-t border-[#1E293B] pt-1">
            <span className="text-slate-400">Variance vs Median:</span>
            <span className={cn(Number(deltaPct) < 0 ? "text-rose-300" : "text-amber-300")}>
              {Number(deltaPct) > 0 ? `+${deltaPct}%` : `${deltaPct}%`}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

interface CustomDotProps {
  cx?: number;
  cy?: number;
  payload?: ChartRow;
}

function AnomalyDot({ cx, cy, payload }: CustomDotProps) {
  if (cx === undefined || cy === undefined || !payload?.is_anomaly) {
    return null;
  }
  return (
    <g>
      <circle cx={cx} cy={cy} r={8} fill="rgba(244, 63, 94, 0.25)" />
      <circle cx={cx} cy={cy} r={4.5} fill="#F43F5E" stroke="#FFF1F2" strokeWidth={1.5} />
    </g>
  );
}

export function MetricAnomalyChart({
  points,
  tableName,
  metricName,
  onSelectEvidence,
}: MetricAnomalyChartProps) {
  const [windowDays, setWindowDays] = useState<30 | 90>(90);

  const evidenceId = points[0]?.evidence_id ?? null;
  const unit = points[0]?.unit ?? "";

  const visiblePoints = useMemo<ChartRow[]>(() => {
    const sliced = windowDays === 30 ? points.slice(-30) : points;
    return sliced.map((p) => {
      const bandBase = Math.max(0, p.lower_bound);
      const bandHeight = Math.max(0, p.upper_bound - bandBase);
      return {
        ...p,
        shortDate: p.metric_date.slice(5),
        bandBase,
        bandHeight,
      };
    });
  }, [points, windowDays]);

  const stats = useMemo(() => {
    const latest = points[points.length - 1];
    const anomalies = points.filter((p) => p.is_anomaly);
    return {
      latest,
      anomalyCount: anomalies.length,
    };
  }, [points]);

  return (
    <Card className="overflow-hidden">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1E293B] bg-[#0D1321]/70 px-5 py-3.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-cyan-500/35 bg-cyan-500/10 text-cyan-400">
            <Activity className="h-3.5 w-3.5" />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-slate-100">
              90-Day Metric &amp; Weekday MAD Anomaly Band
            </h3>
            <p className="font-mono text-[11px] text-slate-400">
              {tableName}.{metricName} {unit ? `(${unit})` : ""}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {evidenceId && (
            <EvidencePill evidenceId={evidenceId} size="xs" onClick={onSelectEvidence} />
          )}
          <div className="flex items-center rounded-lg border border-[#1E293B] bg-[#090D16] p-0.5 font-mono text-[11px]">
            <button
              type="button"
              onClick={() => setWindowDays(30)}
              className={cn(
                "rounded px-2 py-0.5 transition-colors cursor-pointer",
                windowDays === 30
                  ? "bg-cyan-500/20 text-cyan-300"
                  : "text-slate-400 hover:text-slate-200",
              )}
            >
              30D
            </button>
            <button
              type="button"
              onClick={() => setWindowDays(90)}
              className={cn(
                "rounded px-2 py-0.5 transition-colors cursor-pointer",
                windowDays === 90
                  ? "bg-cyan-500/20 text-cyan-300"
                  : "text-slate-400 hover:text-slate-200",
              )}
            >
              90D
            </button>
          </div>
        </div>
      </div>

      {/* Stat summary bar */}
      {stats.latest && (
        <div className="grid grid-cols-2 gap-3 border-b border-[#1E293B] bg-[#0B1120] px-5 py-3 font-mono text-xs sm:grid-cols-4">
          <div>
            <div className="text-[10px] text-slate-500 uppercase">
              Latest ({stats.latest.metric_date})
            </div>
            <div
              className={cn(
                "mt-0.5 text-sm font-semibold",
                stats.latest.is_anomaly ? "text-rose-400" : "text-slate-100",
              )}
            >
              {stats.latest.value.toLocaleString("en-US")}{" "}
              <span className="text-[11px] font-normal text-slate-400">{unit}</span>
            </div>
          </div>

          <div>
            <div className="text-[10px] text-slate-500 uppercase">
              Expected {stats.latest.weekday} Median
            </div>
            <div className="mt-0.5 text-sm font-semibold text-emerald-300">
              {stats.latest.expected_median.toLocaleString("en-US")}
            </div>
          </div>

          <div>
            <div className="text-[10px] text-slate-500 uppercase">MAD Tolerance</div>
            <div className="mt-0.5 text-sm font-semibold text-slate-200">
              ±{stats.latest.mad.toLocaleString("en-US")}
            </div>
          </div>

          <div>
            <div className="text-[10px] text-slate-500 uppercase">Anomalies (90d)</div>
            <div className="mt-0.5 flex items-center gap-1.5 text-sm font-semibold">
              {stats.anomalyCount > 0 ? (
                <span className="inline-flex items-center gap-1 text-rose-400">
                  <AlertTriangle className="h-3.5 w-3.5" />
                  {stats.anomalyCount} flagged
                </span>
              ) : (
                <span className="text-emerald-400">0 flagged</span>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Chart */}
      <div className="p-4">
        {visiblePoints.length === 0 ? (
          <div className="flex h-[260px] items-center justify-center rounded-lg border border-dashed border-[#1E293B] bg-[#090D16] text-xs text-slate-500">
            No historical metric points available for {tableName}.{metricName}.
          </div>
        ) : (
          <>
            <div className="h-[290px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart
                  data={visiblePoints}
                  margin={{ top: 12, right: 16, left: 4, bottom: 4 }}
                >
                  <CartesianGrid stroke="#1E293B" strokeDasharray="3 3" vertical={false} />
                  <XAxis
                    dataKey="shortDate"
                    stroke="#64748B"
                    tick={{ fill: "#94A3B8", fontSize: 10 }}
                    tickLine={false}
                    minTickGap={22}
                  />
                  <YAxis
                    stroke="#64748B"
                    tick={{ fill: "#94A3B8", fontSize: 10 }}
                    tickLine={false}
                    axisLine={false}
                    tickFormatter={(v: number) => formatCompactNumber(v)}
                    width={56}
                  />
                  <Tooltip content={<MetricTooltip />} />

                  {/* Stacked MAD tolerance band: transparent base + shaded interval */}
                  <Area
                    type="monotone"
                    dataKey="bandBase"
                    stackId="madBand"
                    stroke="none"
                    fill="transparent"
                    isAnimationActive={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="bandHeight"
                    stackId="madBand"
                    stroke="rgba(6, 182, 212, 0.35)"
                    strokeWidth={1}
                    fill="rgba(6, 182, 212, 0.14)"
                    name="Normal MAD Band"
                    isAnimationActive={false}
                  />

                  {/* Expected weekday median line */}
                  <Line
                    type="monotone"
                    dataKey="expected_median"
                    stroke="#10B981"
                    strokeWidth={1.5}
                    strokeDasharray="4 4"
                    dot={false}
                    name="Expected Median"
                    isAnimationActive={false}
                  />

                  {/* Observed daily value line with rose anomaly dots */}
                  <Line
                    type="monotone"
                    dataKey="value"
                    stroke="#06B6D4"
                    strokeWidth={2}
                    dot={<AnomalyDot />}
                    activeDot={{ r: 5, fill: "#22D3EE", stroke: "#090D16", strokeWidth: 2 }}
                    name="Observed Value"
                    isAnimationActive={false}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </div>

            {/* Compact legend */}
            <div className="mt-3 flex flex-wrap items-center justify-center gap-5 text-[11px] text-slate-400">
              <span className="flex items-center gap-1.5">
                <span className="h-0.5 w-4 bg-cyan-400" />
                Observed Daily Value
              </span>
              <span className="flex items-center gap-1.5">
                <span className="h-0.5 w-4 border-t-2 border-dashed border-emerald-400" />
                Expected Weekday Median
              </span>
              <span className="flex items-center gap-1.5">
                <span className="h-3 w-4 rounded-sm border border-cyan-500/40 bg-cyan-500/20" />
                MAD Normal Tolerance Band
              </span>
              <span className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-rose-500 ring-2 ring-rose-500/30" />
                Flagged Anomaly
              </span>
            </div>
          </>
        )}
      </div>
    </Card>
  );
}
