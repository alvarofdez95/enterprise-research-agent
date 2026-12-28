import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";

import type { AuditEvent } from "../api/client";
import { useAuth } from "../auth/useAuth";
import {
  formatDurationCompact,
  summarizeGraphExecution,
  type GraphNodeRunStats,
} from "../research/auditMetrics";
import { buildGraphLayout, type PositionedGraphNode } from "../research/graphLayout";

interface GraphTopologyPanelProps {
  auditTrail?: AuditEvent[];
}

function getNodeColors(
  node: PositionedGraphNode,
  stats: GraphNodeRunStats | undefined,
  hasRunTrace: boolean,
): { fill: string; stroke: string; text: string; subtext: string; dash?: string } {
  if (!hasRunTrace) {
    if (node.kind === "terminal") {
      return {
        fill: "#eef2ff",
        stroke: "#6366f1",
        text: "#312e81",
        subtext: "#4f46e5",
      };
    }
    return {
      fill: "#ffffff",
      stroke: "#94a3b8",
      text: "#0f172a",
      subtext: "#64748b",
    };
  }

  if (!stats) {
    return {
      fill: "#f8fafc",
      stroke: "#cbd5e1",
      text: "#64748b",
      subtext: "#94a3b8",
      dash: "4 3",
    };
  }

  if (stats.status === "error") {
    return {
      fill: "#fff1f2",
      stroke: "#e11d48",
      text: "#881337",
      subtext: "#be123c",
    };
  }
  if (stats.status === "warning") {
    return {
      fill: "#fffbeb",
      stroke: "#d97706",
      text: "#78350f",
      subtext: "#b45309",
    };
  }
  return {
    fill: "#ecfdf5",
    stroke: "#059669",
    text: "#064e3b",
    subtext: "#047857",
  };
}

function buildEdgePath(
  src: PositionedGraphNode,
  dst: PositionedGraphNode,
  isBackEdge: boolean,
): string {
  // Horizontal edge on the same layer (e.g. validate_citations -> repair_report and return loop)
  if (Math.abs(src.y - dst.y) < 1) {
    const goingRight = dst.x > src.x;
    const x1 = goingRight ? src.x + src.width / 2 : src.x - src.width / 2;
    const x2 = goingRight ? dst.x - dst.width / 2 : dst.x + dst.width / 2;
    const midX = (x1 + x2) / 2;
    const curveOffset = isBackEdge ? -34 : 28;
    const yOffset = isBackEdge ? -8 : 8;
    return `M ${x1} ${src.y + yOffset} Q ${midX} ${src.y + curveOffset} ${x2} ${dst.y + yOffset}`;
  }

  // Upward back-edge returning to an earlier layer (e.g. plan_followup -> execute_tool)
  if (src.layer > dst.layer) {
    const goRight = src.x >= dst.x;
    const startX = goRight ? src.x + src.width / 2 : src.x - src.width / 2;
    const endX = goRight ? dst.x + dst.width / 2 : dst.x - dst.width / 2;
    const ctrlX = goRight ? Math.max(startX, endX) + 56 : Math.min(startX, endX) - 56;
    const midY = (src.y + dst.y) / 2;
    return `M ${startX} ${src.y} Q ${ctrlX} ${midY} ${endX} ${dst.y}`;
  }

  // Long downward shortcut skipping a layer (e.g. router -> fuse_evidence bypassing execute_tool)
  if (dst.layer - src.layer > 1 && Math.abs(src.x - dst.x) < 1) {
    const startX = src.x - src.width / 2;
    const endX = dst.x - dst.width / 2;
    const ctrlX = startX - 68;
    const midY = (src.y + dst.y) / 2;
    return `M ${startX} ${src.y} Q ${ctrlX} ${midY} ${endX} ${dst.y}`;
  }

  // Standard top-to-bottom edge
  const startY = src.y + src.height / 2;
  const endY = dst.y - dst.height / 2;
  const midY = (startY + endY) / 2;
  return `M ${src.x} ${startY} C ${src.x} ${midY}, ${dst.x} ${midY}, ${dst.x} ${endY}`;
}

export function GraphTopologyPanel({ auditTrail = [] }: GraphTopologyPanelProps) {
  const { apiClient } = useAuth();
  const [showMermaidSource, setShowMermaidSource] = useState(false);
  const [copiedMermaid, setCopiedMermaid] = useState(false);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const graphQuery = useQuery({
    queryKey: ["graph"],
    queryFn: () => apiClient.getGraph(),
    staleTime: 5 * 60 * 1000,
  });

  const runStats = useMemo(() => summarizeGraphExecution(auditTrail), [auditTrail]);
  const hasRunTrace = auditTrail.length > 0;

  const layout = useMemo(
    () => (graphQuery.data ? buildGraphLayout(graphQuery.data) : null),
    [graphQuery.data],
  );

  const nodeById = useMemo(
    () => new Map(layout ? layout.nodes.map((node) => [node.id, node]) : []),
    [layout],
  );

  async function handleCopyMermaid() {
    if (!graphQuery.data?.mermaid || !navigator.clipboard?.writeText) {
      return;
    }
    try {
      await navigator.clipboard.writeText(graphQuery.data.mermaid);
      setCopiedMermaid(true);
      if (copyTimerRef.current !== null) {
        clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = setTimeout(() => {
        setCopiedMermaid(false);
      }, 2000);
    } catch {
      // Clipboard unavailable; ignore quietly.
    }
  }

  return (
    <section
      data-testid="graph-topology-panel"
      aria-label="LangGraph execution topology"
      className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">LangGraph Topology</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Live compiled StateGraph structure retrieved from{" "}
            <code className="font-mono">GET /graph</code>
            {hasRunTrace ? " with current run execution overlay." : "."}
          </p>
        </div>

        {graphQuery.isSuccess && (
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-xs text-slate-600">
              {graphQuery.data.nodes.length} nodes · {graphQuery.data.edges.length} edges
            </span>
            <button
              type="button"
              onClick={() => setShowMermaidSource((prev) => !prev)}
              aria-expanded={showMermaidSource}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {showMermaidSource ? "Hide Mermaid source" : "View Mermaid source"}
            </button>
            <button
              type="button"
              onClick={() => {
                void handleCopyMermaid();
              }}
              className="rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-800 transition hover:bg-indigo-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {copiedMermaid ? "Copied Mermaid!" : "Copy Mermaid"}
            </button>
          </div>
        )}
      </div>

      {graphQuery.isLoading && (
        <p className="py-6 text-center text-sm text-slate-500">
          Loading graph topology from /graph...
        </p>
      )}

      {graphQuery.isError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800"
        >
          <span>Unable to fetch compiled graph structure from /graph.</span>
          <button
            type="button"
            onClick={() => {
              void graphQuery.refetch();
            }}
            className="rounded-lg border border-rose-300 bg-white px-3 py-1 font-semibold text-rose-700 hover:bg-rose-100"
          >
            Retry
          </button>
        </div>
      )}

      {layout && graphQuery.data && (
        <>
          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-600">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-0.5 w-5 bg-slate-500" />
              Direct edge
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-0.5 w-5 border-t-2 border-dashed border-indigo-500" />
              Conditional route
            </span>
            {hasRunTrace && (
              <>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2.5 w-2.5 rounded-full bg-emerald-500" />
                  Executed
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2.5 w-2.5 rounded-full bg-amber-500" />
                  Warning
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2.5 w-2.5 rounded-full border border-dashed border-slate-400 bg-slate-100" />
                  Not visited
                </span>
              </>
            )}
          </div>

          <div className="overflow-x-auto rounded-xl border border-slate-200 bg-slate-50/60 p-4">
            <svg
              role="img"
              aria-label="Compiled LangGraph agent topology diagram"
              data-testid="graph-topology-svg"
              viewBox={`0 0 ${layout.width} ${layout.height}`}
              className="mx-auto h-auto w-full max-w-2xl"
            >
              <defs>
                <marker
                  id="arrow-solid"
                  viewBox="0 0 10 10"
                  refX="9"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1 L 10 5 L 0 9 z" fill="#64748b" />
                </marker>
                <marker
                  id="arrow-conditional"
                  viewBox="0 0 10 10"
                  refX="9"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1 L 10 5 L 0 9 z" fill="#6366f1" />
                </marker>
              </defs>

              {layout.edges.map((edge) => {
                const src = nodeById.get(edge.source);
                const dst = nodeById.get(edge.target);
                if (!src || !dst) {
                  return null;
                }
                const pathD = buildEdgePath(src, dst, edge.isBackEdge);
                const isConditional = edge.style === "conditional";
                return (
                  <path
                    key={edge.id}
                    data-testid={`graph-edge-${edge.id}`}
                    data-edge-style={edge.style}
                    d={pathD}
                    fill="none"
                    stroke={isConditional ? "#6366f1" : "#64748b"}
                    strokeWidth={1.75}
                    strokeDasharray={isConditional ? "5 4" : undefined}
                    markerEnd={isConditional ? "url(#arrow-conditional)" : "url(#arrow-solid)"}
                  />
                );
              })}

              {layout.nodes.map((node) => {
                const stats = runStats.get(node.id);
                const colors = getNodeColors(node, stats, hasRunTrace);
                const rx = node.kind === "terminal" ? 18 : 10;
                const x = node.x - node.width / 2;
                const y = node.y - node.height / 2;

                const subline =
                  stats && node.kind === "node"
                    ? `${stats.visits > 1 ? `${stats.visits}x · ` : ""}${formatDurationCompact(stats.totalDurationMs)}`
                    : null;

                return (
                  <g
                    key={node.id}
                    data-testid={`graph-node-${node.id}`}
                    data-visited={hasRunTrace ? (stats ? "true" : "false") : "neutral"}
                  >
                    <rect
                      x={x}
                      y={y}
                      width={node.width}
                      height={node.height}
                      rx={rx}
                      fill={colors.fill}
                      stroke={colors.stroke}
                      strokeWidth={1.75}
                      strokeDasharray={colors.dash}
                    />
                    <text
                      x={node.x}
                      y={subline ? node.y - 4 : node.y + 4}
                      textAnchor="middle"
                      fontSize="12"
                      fontWeight="600"
                      fill={colors.text}
                    >
                      {node.label}
                    </text>
                    {subline && (
                      <text
                        x={node.x}
                        y={node.y + 13}
                        textAnchor="middle"
                        fontSize="10"
                        fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                        fill={colors.subtext}
                      >
                        {subline}
                      </text>
                    )}
                  </g>
                );
              })}
            </svg>
          </div>

          {showMermaidSource && (
            <div data-testid="graph-mermaid-source">
              <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
                Raw Mermaid definition from /graph
              </p>
              <pre className="overflow-x-auto rounded-xl bg-slate-900 p-4 font-mono text-xs leading-relaxed text-slate-100">
                <code>{graphQuery.data.mermaid}</code>
              </pre>
            </div>
          )}
        </>
      )}
    </section>
  );
}
