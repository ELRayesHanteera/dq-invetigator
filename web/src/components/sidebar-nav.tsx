"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  BarChart3,
  Cpu,
  Database,
  LayoutDashboard,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { getHealth } from "@/lib/api";
import type { HealthResponse } from "@/lib/types";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  {
    href: "/",
    label: "Command Overview",
    description: "KPIs & Incident Queue",
    icon: LayoutDashboard,
    match: (path: string) => path === "/" || path.startsWith("/incidents"),
  },
  {
    href: "/benchmarks",
    label: "Model Benchmarks",
    description: "Gemini vs Local Evals",
    icon: BarChart3,
    match: (path: string) => path.startsWith("/benchmarks"),
  },
  {
    href: "/audit",
    label: "Audit & Governance",
    description: "Run Logs & Approvals",
    icon: ShieldCheck,
    match: (path: string) => path.startsWith("/audit"),
  },
];

export function SidebarNav() {
  const pathname = usePathname();
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    const loadHealth = async () => {
      try {
        const res = await getHealth(controller.signal);
        if (active) {
          setHealth(res);
          setOffline(false);
        }
      } catch {
        if (active && !controller.signal.aborted) {
          setOffline(true);
        }
      }
    };

    void loadHealth();
    const timer = window.setInterval(() => {
      void loadHealth();
    }, 30_000);

    return () => {
      active = false;
      controller.abort();
      window.clearInterval(timer);
    };
  }, []);

  const backendLabel = health ? health.data_backend.toUpperCase() : offline ? "OFFLINE" : "SYNCING";
  const modelLabel = health?.llm_model ?? "gemini-4-hydrogen";

  return (
    <aside className="fixed inset-y-0 left-0 z-30 flex w-60 flex-col border-r border-[#1E293B] bg-[#0B101B]/95 backdrop-blur-md">
      {/* Brand header */}
      <div className="flex h-16 items-center gap-3 border-b border-[#1E293B] px-4">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-cyan-500/40 bg-cyan-500/10 text-cyan-400 shadow-[0_0_20px_-6px_rgba(6,182,212,0.7)]">
          <Sparkles className="h-4.5 w-4.5" />
        </div>
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="truncate text-sm font-semibold tracking-tight text-slate-100">
              DQ Investigator
            </span>
          </div>
          <p className="truncate text-[11px] text-slate-400">Reliability Command Center</p>
        </div>
      </div>

      {/* Navigation */}
      <nav className="flex-1 space-y-1 px-3 py-4">
        <p className="px-2.5 pb-2 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
          Workspace
        </p>
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = item.match(pathname);
          return (
            <Link
              key={item.href}
              href={item.href}
              className={cn(
                "group flex items-center gap-3 rounded-lg px-2.5 py-2.5 text-sm transition-all duration-150",
                isActive
                  ? "border border-cyan-500/30 bg-cyan-500/10 text-cyan-200 shadow-[inset_0_1px_0_0_rgba(6,182,212,0.15)]"
                  : "border border-transparent text-slate-400 hover:border-[#1E293B] hover:bg-[#111827] hover:text-slate-100",
              )}
            >
              <Icon
                className={cn(
                  "h-4 w-4 shrink-0 transition-colors",
                  isActive ? "text-cyan-400" : "text-slate-500 group-hover:text-slate-300",
                )}
              />
              <div className="min-w-0">
                <div className="truncate text-[13px] font-medium leading-tight">{item.label}</div>
                <div className="truncate text-[11px] text-slate-500 group-hover:text-slate-400">
                  {item.description}
                </div>
              </div>
            </Link>
          );
        })}
      </nav>

      {/* Live backend & model status pill */}
      <div className="border-t border-[#1E293B] p-3">
        <div className="rounded-xl border border-[#1E293B] bg-[#111827] p-3">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wider text-slate-400 uppercase">
              <Activity className="h-3 w-3 text-cyan-400" />
              System Status
            </span>
            <span
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-semibold",
                offline
                  ? "border-rose-500/40 bg-rose-500/10 text-rose-300"
                  : health
                    ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300"
                    : "border-amber-500/35 bg-amber-500/10 text-amber-300",
              )}
            >
              <span
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  offline
                    ? "bg-rose-400"
                    : health
                      ? "bg-emerald-400 animate-pulse"
                      : "bg-amber-400 animate-pulse",
                )}
              />
              {offline ? "API Down" : health ? "Healthy" : "Connecting"}
            </span>
          </div>

          <div className="mt-2.5 space-y-1.5 font-mono text-[11px]">
            <div className="flex items-center justify-between rounded-md border border-[#1E293B] bg-[#090D16] px-2 py-1">
              <span className="flex items-center gap-1.5 text-slate-400">
                <Database className="h-3 w-3 text-emerald-400" />
                Backend
              </span>
              <span
                className={cn(
                  "font-semibold",
                  backendLabel === "DORIS"
                    ? "text-emerald-300"
                    : backendLabel === "MOCK"
                      ? "text-cyan-300"
                      : "text-rose-300",
                )}
              >
                {backendLabel}
              </span>
            </div>

            <div className="flex items-center justify-between gap-2 rounded-md border border-[#1E293B] bg-[#090D16] px-2 py-1">
              <span className="flex items-center gap-1.5 text-slate-400 shrink-0">
                <Cpu className="h-3 w-3 text-cyan-400" />
                Model
              </span>
              <span className="truncate text-slate-200" title={modelLabel}>
                {modelLabel}
              </span>
            </div>
          </div>

          <div className="mt-2 flex items-center justify-between text-[10px] text-slate-500">
            <span>Read-Only Guard</span>
            <span className="font-mono text-emerald-400/90">ENFORCED</span>
          </div>
        </div>
      </div>
    </aside>
  );
}
