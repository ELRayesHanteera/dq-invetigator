"use client";

import { useMemo, useState } from "react";
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { AlertTriangle, Building2, GitBranch, Shield, UserCheck } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { EvidencePill } from "@/components/ui/evidence-pill";
import type { AssetStatus, LineageGraph, LineageNode, PipelineLayer } from "@/lib/types";
import { cn } from "@/lib/utils";

interface LineageGraphViewProps {
  lineage: LineageGraph;
  onSelectEvidence?: (evidenceId: string) => void;
}

const LAYER_ORDER: readonly PipelineLayer[] = ["SOURCE", "STAGING", "ODS", "DDS", "REPORT"];

type AssetNodeData = {
  asset: LineageNode;
  isRoot: boolean;
  isSelected: boolean;
};

type AssetFlowNode = Node<AssetNodeData, "asset">;

function getStatusStyles(status: AssetStatus) {
  switch (status) {
    case "failed":
      return {
        border: "border-rose-500/80 bg-[#1A0D16]",
        dot: "bg-rose-400 shadow-[0_0_8px_rgba(244,63,94,0.9)]",
        badge: "text-rose-300",
        ring: "ring-rose-500/50",
      };
    case "degraded":
      return {
        border: "border-amber-500/70 bg-[#1A150D]",
        dot: "bg-amber-400 shadow-[0_0_8px_rgba(245,158,11,0.85)]",
        badge: "text-amber-300",
        ring: "ring-amber-500/40",
      };
    default:
      return {
        border: "border-emerald-500/55 bg-[#0D1A17]",
        dot: "bg-emerald-400",
        badge: "text-emerald-300",
        ring: "ring-emerald-500/40",
      };
  }
}

function AssetNodeComponent({ data }: NodeProps<AssetFlowNode>) {
  const { asset, isRoot, isSelected } = data;
  const st = getStatusStyles(asset.status);

  return (
    <div
      className={cn(
        "w-[224px] rounded-xl border px-3 py-2.5 shadow-lg transition-all cursor-pointer",
        st.border,
        isRoot && "ring-2 ring-cyan-400/75 ring-offset-2 ring-offset-[#090D16]",
        isSelected && !isRoot && cn("ring-2 ring-offset-1 ring-offset-[#090D16]", st.ring),
      )}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!h-2 !w-2 !border-[#090D16] !bg-slate-400"
      />
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[9px] font-semibold tracking-wider text-slate-400 uppercase">
          {asset.layer}
        </span>
        <span className={cn("inline-flex items-center gap-1 font-mono text-[9px] uppercase", st.badge)}>
          <span className={cn("h-1.5 w-1.5 rounded-full", st.dot)} />
          {asset.status}
        </span>
      </div>
      <div
        className="mt-1 truncate font-mono text-[11px] font-semibold text-slate-100"
        title={asset.name}
      >
        {asset.name}
      </div>
      <div className="mt-1.5 flex items-center justify-between gap-1 text-[10px] text-slate-400">
        <span className="truncate">{asset.domain || "Enterprise"}</span>
        {isRoot && (
          <span className="shrink-0 rounded bg-cyan-500/20 px-1.5 py-0.5 font-mono text-[9px] font-semibold text-cyan-300">
            ROOT
          </span>
        )}
      </div>
      <Handle
        type="source"
        position={Position.Right}
        className="!h-2 !w-2 !border-[#090D16] !bg-slate-400"
      />
    </div>
  );
}

const NODE_TYPES = { asset: AssetNodeComponent };

export function LineageGraphView({ lineage, onSelectEvidence }: LineageGraphViewProps) {
  const defaultSelected = useMemo(() => {
    return (
      lineage.nodes.find((n) => n.name === lineage.root_table || n.id === lineage.root_table) ??
      lineage.nodes[0] ??
      null
    );
  }, [lineage]);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(defaultSelected?.id ?? null);

  const selectedNode = useMemo(() => {
    if (!selectedNodeId) return defaultSelected;
    return lineage.nodes.find((n) => n.id === selectedNodeId) ?? defaultSelected;
  }, [lineage.nodes, selectedNodeId, defaultSelected]);

  const { flowNodes, flowEdges } = useMemo(() => {
    const columns = new Map<PipelineLayer, LineageNode[]>();
    for (const layer of LAYER_ORDER) {
      columns.set(layer, []);
    }
    for (const node of lineage.nodes) {
      const bucket = columns.get(node.layer);
      if (bucket) {
        bucket.push(node);
      } else {
        columns.get("ODS")?.push(node);
      }
    }

    const activeLayers = LAYER_ORDER.filter((l) => (columns.get(l)?.length ?? 0) > 0);
    const maxRows = Math.max(1, ...activeLayers.map((l) => columns.get(l)?.length ?? 0));
    const colSpacing = 280;
    const rowSpacing = 112;
    const totalHeight = maxRows * rowSpacing;

    const nodes: AssetFlowNode[] = [];
    activeLayers.forEach((layer, colIdx) => {
      const items = columns.get(layer) ?? [];
      const colHeight = items.length * rowSpacing;
      const yOffset = (totalHeight - colHeight) / 2;

      items.forEach((asset, rowIdx) => {
        nodes.push({
          id: asset.id,
          type: "asset",
          position: {
            x: colIdx * colSpacing,
            y: yOffset + rowIdx * rowSpacing,
          },
          data: {
            asset,
            isRoot: asset.name === lineage.root_table || asset.id === lineage.root_table,
            isSelected: selectedNode?.id === asset.id,
          },
        });
      });
    });

    const nodeById = new Map(lineage.nodes.map((n) => [n.id, n]));
    const edges: Edge[] = lineage.edges.map((edge, idx) => {
      const targetNode = nodeById.get(edge.target);
      const isFailedPath = targetNode?.status === "failed";
      const isDegradedPath = targetNode?.status === "degraded";
      const stroke = isFailedPath ? "#F43F5E" : isDegradedPath ? "#F59E0B" : "#334155";

      return {
        id: `${edge.source}->${edge.target}-${idx}`,
        source: edge.source,
        target: edge.target,
        label: edge.job_name,
        animated: isFailedPath || isDegradedPath,
        style: {
          stroke,
          strokeWidth: isFailedPath || isDegradedPath ? 2 : 1.5,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: stroke,
          width: 16,
          height: 16,
        },
      };
    });

    return { flowNodes: nodes, flowEdges: edges };
  }, [lineage, selectedNode]);

  return (
    <Card className="overflow-hidden">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1E293B] bg-[#0D1321]/70 px-5 py-3.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-indigo-500/35 bg-indigo-500/10 text-indigo-300">
            <GitBranch className="h-3.5 w-3.5" />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-slate-100">
              Interactive Blast Radius Lineage
            </h3>
            <p className="text-[11px] text-slate-400">
              SOURCE → STAGING → ODS → DDS → REPORT · Click any asset node to inspect owner &amp;
              criticality
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-3 rounded-lg border border-[#1E293B] bg-[#090D16] px-2.5 py-1 text-[10px]">
            <span className="flex items-center gap-1 text-rose-300">
              <span className="h-2 w-2 rounded-full bg-rose-400" />
              Failed
            </span>
            <span className="flex items-center gap-1 text-amber-300">
              <span className="h-2 w-2 rounded-full bg-amber-400" />
              Degraded
            </span>
            <span className="flex items-center gap-1 text-emerald-300">
              <span className="h-2 w-2 rounded-full bg-emerald-400" />
              Healthy
            </span>
          </div>
          {lineage.evidence_id && (
            <EvidencePill
              evidenceId={lineage.evidence_id}
              size="xs"
              onClick={onSelectEvidence}
            />
          )}
        </div>
      </div>

      {/* Incomplete Lineage Warning */}
      {!lineage.lineage_complete && (
        <div className="flex items-center gap-2.5 border-b border-amber-500/30 bg-amber-500/10 px-5 py-2.5 text-xs text-amber-200">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
          <span>
            Lineage metadata is marked <strong>incomplete</strong> for{" "}
            <code className="font-mono">{lineage.root_table}</code>. Upstream/downstream edges may
            be missing from the catalog.
          </span>
        </div>
      )}

      {/* React Flow Canvas */}
      <div className="h-[370px] w-full bg-[#070B13]">
        {flowNodes.length === 0 ? (
          <div className="flex h-full items-center justify-center text-xs text-slate-500">
            No lineage nodes available for this asset.
          </div>
        ) : (
          <ReactFlow
            key={`${lineage.evidence_id}-${flowNodes.length}`}
            nodes={flowNodes}
            edges={flowEdges}
            nodeTypes={NODE_TYPES}
            onNodeClick={(_event, node) => setSelectedNodeId(node.id)}
            fitView
            fitViewOptions={{ padding: 0.24 }}
            minZoom={0.35}
            maxZoom={1.5}
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={20} size={1} color="#1E293B" />
            <Controls showInteractive={false} />
          </ReactFlow>
        )}
      </div>

      {/* Selected Node Metadata Inspector */}
      {selectedNode && (
        <div className="grid grid-cols-1 gap-3 border-t border-[#1E293B] bg-[#0D1321] px-5 py-3.5 text-xs sm:grid-cols-4">
          <div className="sm:col-span-2">
            <div className="text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
              Selected Asset
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <span className="font-mono font-semibold text-slate-100">{selectedNode.name}</span>
              <Badge variant="slate" className="font-mono text-[10px]">
                {selectedNode.layer}
              </Badge>
              <Badge
                variant={
                  selectedNode.status === "failed"
                    ? "rose"
                    : selectedNode.status === "degraded"
                      ? "amber"
                      : "emerald"
                }
                className="font-mono text-[10px] uppercase"
              >
                {selectedNode.status}
              </Badge>
            </div>
          </div>

          <div>
            <div className="flex items-center gap-1 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
              <UserCheck className="h-3 w-3 text-cyan-400" />
              Asset Owner
            </div>
            <div className="mt-1 text-slate-200">{selectedNode.owner || "Unassigned"}</div>
          </div>

          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-1 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
                <Shield className="h-3 w-3 text-amber-400" />
                Criticality
              </div>
              <div className="mt-1 font-mono uppercase text-slate-200">
                {selectedNode.criticality || "medium"}
              </div>
            </div>
            <div>
              <div className="flex items-center gap-1 text-[10px] font-semibold tracking-wider text-slate-500 uppercase">
                <Building2 className="h-3 w-3 text-slate-400" />
                Domain
              </div>
              <div className="mt-1 text-slate-200">{selectedNode.domain || "—"}</div>
            </div>
          </div>
        </div>
      )}
    </Card>
  );
}
