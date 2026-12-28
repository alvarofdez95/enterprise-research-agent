import type { GraphStructureResponse } from "../api/client";
import { formatNodeDisplayLabel } from "./auditMetrics";

export type GraphEdgeStyle = "solid" | "conditional";

export interface PositionedGraphNode {
  id: string;
  label: string;
  kind: "terminal" | "node";
  layer: number;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface PositionedGraphEdge {
  id: string;
  source: string;
  target: string;
  style: GraphEdgeStyle;
  isBackEdge: boolean;
}

export interface GraphLayoutResult {
  nodes: PositionedGraphNode[];
  edges: PositionedGraphEdge[];
  width: number;
  height: number;
}

const NODE_WIDTH = 164;
const NODE_HEIGHT = 48;
const TERMINAL_WIDTH = 112;
const TERMINAL_HEIGHT = 36;
const LAYER_GAP_Y = 88;
const COLUMN_GAP_X = 220;
const PADDING_X = 56;
const PADDING_Y = 32;

const MERMAID_EDGE_RE = /^\s*([A-Za-z0-9_]+)\s*(-->|-\.->)\s*([A-Za-z0-9_]+)\s*;?\s*$/;

/**
 * Extracts edge styles (solid vs conditional dashed) from the LangGraph Mermaid string.
 */
export function parseMermaidEdgeStyles(mermaid: string): Map<string, GraphEdgeStyle> {
  const styles = new Map<string, GraphEdgeStyle>();
  for (const line of mermaid.split("\n")) {
    const match = MERMAID_EDGE_RE.exec(line);
    if (!match) {
      continue;
    }
    const source = match[1];
    const arrow = match[2];
    const target = match[3];
    if (source && arrow && target) {
      styles.set(`${source}->${target}`, arrow === "-.->" ? "conditional" : "solid");
    }
  }
  return styles;
}

/**
 * Builds a deterministic layered DAG layout from GET /graph (nodes, edges, and mermaid).
 * Handles conditional branches and bounded cycles (such as validate_citations -> repair_report -> validate_citations)
 * without requiring external SVG layout engines or dangerouslySetInnerHTML.
 */
export function buildGraphLayout(graph: GraphStructureResponse): GraphLayoutResult {
  const edgeStyles = parseMermaidEdgeStyles(graph.mermaid);

  const nodeSet = new Set<string>(graph.nodes);
  const edgeList: Array<{ source: string; target: string; style: GraphEdgeStyle }> = [];
  const seenEdges = new Set<string>();

  for (const [source, target] of graph.edges) {
    nodeSet.add(source);
    nodeSet.add(target);
    const key = `${source}->${target}`;
    if (!seenEdges.has(key)) {
      seenEdges.add(key);
      edgeList.push({
        source,
        target,
        style: edgeStyles.get(key) ?? "solid",
      });
    }
  }

  // Fallback if graph.edges was empty but mermaid had edges.
  if (edgeList.length === 0) {
    for (const [key, style] of edgeStyles.entries()) {
      const [source, target] = key.split("->");
      if (source && target) {
        nodeSet.add(source);
        nodeSet.add(target);
        edgeList.push({ source, target, style });
      }
    }
  }

  const adjacency = new Map<string, string[]>();
  const inDegree = new Map<string, number>();
  for (const id of nodeSet) {
    adjacency.set(id, []);
    inDegree.set(id, 0);
  }
  for (const edge of edgeList) {
    adjacency.get(edge.source)?.push(edge.target);
    inDegree.set(edge.target, (inDegree.get(edge.target) ?? 0) + 1);
  }

  // Shortest-path BFS layering from __start__ (or zero-in-degree roots) keeps cycles finite.
  const layerMap = new Map<string, number>();
  const queue: string[] = [];
  if (nodeSet.has("__start__")) {
    layerMap.set("__start__", 0);
    queue.push("__start__");
  } else {
    for (const [id, deg] of inDegree.entries()) {
      if (deg === 0) {
        layerMap.set(id, 0);
        queue.push(id);
      }
    }
  }

  while (queue.length > 0) {
    const current = queue.shift();
    if (!current) {
      break;
    }
    const currentLayer = layerMap.get(current) ?? 0;
    const neighbors = adjacency.get(current) ?? [];
    for (const next of neighbors) {
      if (!layerMap.has(next)) {
        layerMap.set(next, currentLayer + 1);
        queue.push(next);
      }
    }
  }

  // Push any sink node (__end__) to the bottom-most layer if another branch is deeper.
  let maxLayer = 0;
  for (const id of nodeSet) {
    if (!layerMap.has(id)) {
      layerMap.set(id, 0);
    }
    if (id !== "__end__") {
      maxLayer = Math.max(maxLayer, layerMap.get(id) ?? 0);
    }
  }
  if (nodeSet.has("__end__")) {
    layerMap.set("__end__", Math.max(layerMap.get("__end__") ?? 0, maxLayer + 1));
  }

  // Adjust fuse_evidence / downstream nodes when a direct shortcut skips a parallel layer
  // (e.g. router -> fuse_evidence AND router -> execute_tool -> fuse_evidence).
  const canonicalOrder = [
    "__start__",
    "router",
    "execute_tool",
    "fallback_tool",
    "fuse_evidence",
    "synthesize",
    "plan_followup",
    "validate_citations",
    "repair_report",
    "__end__",
  ];
  const coreNodes = [
    "__start__",
    "router",
    "execute_tool",
    "fuse_evidence",
    "synthesize",
    "validate_citations",
    "repair_report",
    "__end__",
  ];
  const isKnownResearchGraph =
    coreNodes.every((id) => nodeSet.has(id)) &&
    Array.from(nodeSet).every((id) => canonicalOrder.includes(id));
  if (isKnownResearchGraph) {
    layerMap.set("__start__", 0);
    layerMap.set("router", 1);
    layerMap.set("execute_tool", 2);
    layerMap.set("fuse_evidence", 3);
    if (nodeSet.has("fallback_tool")) {
      layerMap.set("fallback_tool", 3);
    }
    layerMap.set("synthesize", 4);
    if (nodeSet.has("plan_followup")) {
      layerMap.set("plan_followup", 5);
    }
    layerMap.set("validate_citations", 5);
    layerMap.set("repair_report", 5);
    layerMap.set("__end__", 6);
  }

  // Group nodes by layer.
  const layers = new Map<number, string[]>();
  for (const id of nodeSet) {
    const layer = layerMap.get(id) ?? 0;
    const bucket = layers.get(layer) ?? [];
    bucket.push(id);
    layers.set(layer, bucket);
  }

  const sortedLayerNums = Array.from(layers.keys()).sort((a, b) => a - b);
  let maxCols = 1;
  for (const num of sortedLayerNums) {
    const bucket = layers.get(num) ?? [];
    bucket.sort((a, b) => {
      const idxA = canonicalOrder.indexOf(a);
      const idxB = canonicalOrder.indexOf(b);
      if (idxA !== -1 && idxB !== -1) {
        return idxA - idxB;
      }
      return a.localeCompare(b);
    });
    maxCols = Math.max(maxCols, bucket.length);
  }

  const canvasWidth = Math.max(
    460,
    PADDING_X * 2 + NODE_WIDTH + Math.max(0, maxCols - 1) * COLUMN_GAP_X,
  );

  const positionedNodes: PositionedGraphNode[] = [];
  const nodePositionMap = new Map<string, PositionedGraphNode>();

  for (let rowIdx = 0; rowIdx < sortedLayerNums.length; rowIdx += 1) {
    const layerNum = sortedLayerNums[rowIdx];
    if (layerNum === undefined) {
      continue;
    }
    const bucket = layers.get(layerNum) ?? [];
    const totalRowSpan = (bucket.length - 1) * COLUMN_GAP_X;
    const startCenterX = canvasWidth / 2 - totalRowSpan / 2;
    const centerY = PADDING_Y + NODE_HEIGHT / 2 + rowIdx * LAYER_GAP_Y;

    for (let colIdx = 0; colIdx < bucket.length; colIdx += 1) {
      const id = bucket[colIdx];
      if (!id) {
        continue;
      }
      const isTerminal = id === "__start__" || id === "__end__";
      const width = isTerminal ? TERMINAL_WIDTH : NODE_WIDTH;
      const height = isTerminal ? TERMINAL_HEIGHT : NODE_HEIGHT;
      const node: PositionedGraphNode = {
        id,
        label: formatNodeDisplayLabel(id),
        kind: isTerminal ? "terminal" : "node",
        layer: layerNum,
        x: startCenterX + colIdx * COLUMN_GAP_X,
        y: centerY,
        width,
        height,
      };
      positionedNodes.push(node);
      nodePositionMap.set(id, node);
    }
  }

  const positionedEdges: PositionedGraphEdge[] = edgeList.map((edge) => {
    const srcNode = nodePositionMap.get(edge.source);
    const dstNode = nodePositionMap.get(edge.target);
    const isBackEdge =
      srcNode !== undefined &&
      dstNode !== undefined &&
      (srcNode.layer > dstNode.layer || (srcNode.layer === dstNode.layer && srcNode.x > dstNode.x));

    return {
      id: `${edge.source}->${edge.target}`,
      source: edge.source,
      target: edge.target,
      style: edge.style,
      isBackEdge,
    };
  });

  const canvasHeight =
    PADDING_Y * 2 + NODE_HEIGHT + Math.max(0, sortedLayerNums.length - 1) * LAYER_GAP_Y;

  return {
    nodes: positionedNodes,
    edges: positionedEdges,
    width: canvasWidth,
    height: canvasHeight,
  };
}
