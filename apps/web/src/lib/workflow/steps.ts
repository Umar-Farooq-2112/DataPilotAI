import type { WorkflowEdge, WorkflowNode } from "./types";

/** The one line used both by the plain-English "steps" list and the canvas node card's config
 * summary (SPEC-016 R3), so the two views can never disagree about what a node does. */
export function nodeLine(node: WorkflowNode): string {
  return `${node.type} (${node.id})`;
}

/** A plain-English numbered list, deterministically derived from the graph: a breadth-first walk
 * from the start node(s), each step naming the node type and its `when`. */
export function describeSteps(definition: Record<string, unknown> | undefined): string[] {
  if (!definition) return [];
  const nodes = (definition.nodes as WorkflowNode[] | undefined) ?? [];
  const edges = (definition.edges as WorkflowEdge[] | undefined) ?? [];
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const incoming = new Set(edges.map((e) => e.to));
  const starts = nodes.filter((n) => !incoming.has(n.id)).map((n) => n.id);
  const outgoing = new Map<string, WorkflowEdge[]>();
  for (const e of edges) {
    outgoing.set(e.from, [...(outgoing.get(e.from) ?? []), e]);
  }
  const lines: string[] = [];
  const seen = new Set<string>();
  const queue = [...starts];
  while (queue.length > 0) {
    const id = queue.shift();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const node = byId.get(id);
    if (node) lines.push(`${lines.length + 1}. ${nodeLine(node)}`);
    for (const edge of outgoing.get(id) ?? []) {
      if (edge.when) lines.push(`   — when ${edge.when} →`);
      queue.push(edge.to);
    }
  }
  return lines;
}
