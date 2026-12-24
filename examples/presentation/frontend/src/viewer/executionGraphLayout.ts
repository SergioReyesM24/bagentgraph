import type { Detail } from "./api";

type GraphPoint = { x: number; y: number; column: number };
type GraphEdgePath = { index: number; path: string; conditional: boolean };
type ExecutionGraphLayout = {
  positions: Map<string, GraphPoint>;
  edges: GraphEdgePath[];
  cardWidth: number;
  cardHeight: number;
  width: number;
  height: number;
};

const cardWidth = 138;
const cardHeight = 74;
const columnStep = 172;
const rowStep = 92;
const margin = 20;
const top = 28;

export function layoutExecutionGraph(diagram: Detail["diagram"]): ExecutionGraphLayout {
  const { nodes, transitions } = diagram;
  const first = nodes.find(node => node.initial) ?? nodes[0];
  const outgoing = new Map(nodes.map(node => [node.diagramId, [] as string[]]));
  transitions.forEach(edge => outgoing.get(edge.source)!.push(edge.target));

  const orderedNodes = first ? [first, ...nodes.filter(node => node !== first)] : nodes;
  const positions = new Map<string, GraphPoint>();
  const visited = new Set<string>();
  let nextRow = 0;
  for (const seed of orderedNodes) {
    if (visited.has(seed.diagramId)) continue;
    const depth = new Map([[seed.diagramId, 0]]);
    const lanes = new Map<number, number>();
    const frontier = [seed.diagramId];
    visited.add(seed.diagramId);
    let cursor = 0;
    while (cursor < frontier.length) {
      const source = frontier[cursor++];
      const column = depth.get(source)!;
      const row = lanes.get(column) ?? 0;
      lanes.set(column, row + 1);
      positions.set(source, {
        x: margin + column * columnStep,
        y: top + (nextRow + row) * rowStep,
        column,
      });
      for (const target of outgoing.get(source)!) {
        if (visited.has(target)) continue;
        visited.add(target);
        depth.set(target, column + 1);
        frontier.push(target);
      }
    }
    nextRow += Math.max(1, ...lanes.values());
  }

  const edgeGroups = new Map<string, number[]>();
  transitions.forEach((edge, index) => {
    const key = `${edge.source}\u0000${edge.target}`;
    const indexes = edgeGroups.get(key) ?? [];
    indexes.push(index);
    edgeGroups.set(key, indexes);
  });
  const parallelOffsets = new Map<number, number>();
  for (const indexes of edgeGroups.values()) {
    indexes.forEach((index, slot) => {
      const spacing = Math.min(6, 18 / Math.max(1, indexes.length - 1));
      parallelOffsets.set(index, (slot - (indexes.length - 1) / 2) * spacing);
    });
  }

  const backEdges = transitions.flatMap((edge, index) => {
    const source = positions.get(edge.source)!;
    const target = positions.get(edge.target)!;
    return target.column <= source.column ? [index] : [];
  });
  const backEdgeOrder = new Map(backEdges.map((index, order) => [index, order]));
  const lastNodeBottom = Math.max(0, ...[...positions.values()].map(point => point.y + cardHeight));
  const backEdgeBase = lastNodeBottom + 22;
  const edges = transitions.map((edge, index) => {
    const source = positions.get(edge.source)!;
    const target = positions.get(edge.target)!;
    const offset = parallelOffsets.get(index) ?? 0;
    let path: string;
    if (target.column > source.column) {
      const startX = source.x + cardWidth;
      const endX = target.x;
      const startY = source.y + cardHeight / 2 + offset;
      const endY = target.y + cardHeight / 2 + offset;
      const control = Math.max(8, (endX - startX) / 2);
      path = `M ${startX} ${startY} C ${startX + control} ${startY}, ${endX - control} ${endY}, ${endX} ${endY}`;
    } else {
      const routeY = backEdgeBase + backEdgeOrder.get(index)! * 14;
      const startX = source.x + cardWidth;
      const startY = source.y + cardHeight / 2;
      const routeX = startX + 16 + Math.abs(offset);
      const targetX = target.x + cardWidth / 2;
      const targetY = target.y + cardHeight;
      path = `M ${startX} ${startY} C ${routeX} ${startY}, ${routeX} ${routeY}, ${targetX} ${routeY} C ${targetX} ${routeY + 10}, ${targetX} ${targetY + 16}, ${targetX} ${targetY}`;
    }
    return { index, path, conditional: edge.conditional };
  });

  return {
    positions,
    edges,
    cardWidth,
    cardHeight,
    width: Math.max(0, ...[...positions.values()].map(point => point.x)) + cardWidth + margin,
    height: backEdges.length
      ? backEdgeBase + (backEdges.length - 1) * 14 + 22
      : lastNodeBottom + 22,
  };
}
