import type { Edge, Node } from "@xyflow/react";

import type { KnowledgeItemOut } from "@/lib/api-client/knowledge-map";

import { layoutNodes } from "@/src/lib/workflow/layout";

export const TABLE_NODE_TYPE = "tableNode";
export const RELATIONSHIP_EDGE_TYPE = "relationshipEdge";

export interface ColumnDetail {
  name: string;
  description: string | null;
  semanticType: string | null;
  pii: boolean;
}

export interface RuleDetail {
  title: string;
  type: string;
  columns: string[];
  soft: boolean;
  confidence: number;
  support: number;
  violations: number;
  violationRate: number;
  /** Up to 5 masked violating rows (SPEC-008 R7 row-level evidence) - `[]` when the rule has no
   * violations, or when it does but no primary key was available to anchor a sample on. */
  sampleViolations: Record<string, unknown>[];
}

export interface TableDetail {
  table: string;
  description: string | null;
  role: string | null;
  columns: ColumnDetail[];
  rules: RuleDetail[];
}

export interface TableNodeData extends Record<string, unknown> {
  table: string;
  columnCount: number;
  role: string | null;
}

export interface RelationshipEdgeData extends Record<string, unknown> {
  source: string; // "declared" | "inferred"
  confidence: number;
}

// Mirrors `core/analyzer/persist.py::relationship_subject`:
// f"{child_table}({cols})->{parent_table}({cols})"
const RELATIONSHIP_SUBJECT_RE = /^(.*)\(.*\)->(.*)\(.*\)$/;

function parseRelationshipSubject(subject: string): { child: string; parent: string } | null {
  const match = RELATIONSHIP_SUBJECT_RE.exec(subject);
  if (!match) return null;
  return { child: match[1], parent: match[2] };
}

/** Turns the knowledge-map read API's items (SPEC-008 R10) into an ER diagram (SPEC-016 R8):
 * tables as nodes sized by column count, declared relationships as solid edges, inferred ones
 * dashed with a confidence label, laid out with the same dagre helper the workflow canvas uses. */
export function buildKnowledgeMapGraph(items: {
  tableMeanings: KnowledgeItemOut[];
  columnMeanings: KnowledgeItemOut[];
  relationships: KnowledgeItemOut[];
  rules: KnowledgeItemOut[];
}): {
  nodes: Node<TableNodeData>[];
  edges: Edge<RelationshipEdgeData>[];
  tableDetails: Map<string, TableDetail>;
} {
  const columnsByTable = new Map<string, ColumnDetail[]>();
  for (const item of items.columnMeanings) {
    const dot = item.subject.lastIndexOf(".");
    if (dot < 0) continue;
    const table = item.subject.slice(0, dot);
    const column = item.subject.slice(dot + 1);
    const list = columnsByTable.get(table) ?? [];
    list.push({
      name: column,
      description: (item.body.description as string | undefined) ?? null,
      semanticType: (item.body.semantic_type as string | undefined) ?? null,
      pii: Boolean(item.body.pii),
    });
    columnsByTable.set(table, list);
  }

  const rulesByTable = new Map<string, RuleDetail[]>();
  for (const item of items.rules) {
    const table = (item.body.table as string | undefined) ?? item.subject;
    const list = rulesByTable.get(table) ?? [];
    const evidence = item.evidence as {
      support?: number;
      violations?: number;
      violation_rate?: number;
      sample_violations?: Record<string, unknown>[];
    };
    list.push({
      title: item.title,
      type: (item.body.type as string | undefined) ?? "rule",
      columns: (item.body.columns as string[] | undefined) ?? [],
      soft: Boolean(item.body.soft),
      confidence: item.confidence,
      support: evidence.support ?? 0,
      violations: evidence.violations ?? 0,
      violationRate: evidence.violation_rate ?? 0,
      sampleViolations: evidence.sample_violations ?? [],
    });
    rulesByTable.set(table, list);
  }

  const tables = new Set<string>(items.tableMeanings.map((t) => t.subject));
  for (const rel of items.relationships) {
    const parsed = parseRelationshipSubject(rel.subject);
    if (parsed) {
      tables.add(parsed.child);
      tables.add(parsed.parent);
    }
  }

  const tableDetails = new Map<string, TableDetail>();
  const nodes: Node<TableNodeData>[] = [];
  for (const table of tables) {
    const meaning = items.tableMeanings.find((t) => t.subject === table);
    const columns = columnsByTable.get(table) ?? [];
    tableDetails.set(table, {
      table,
      description: (meaning?.body.description as string | undefined) ?? null,
      role: (meaning?.body.role as string | undefined) ?? null,
      columns,
      rules: rulesByTable.get(table) ?? [],
    });
    nodes.push({
      id: table,
      type: TABLE_NODE_TYPE,
      position: { x: 0, y: 0 },
      data: {
        table,
        columnCount: columns.length,
        role: (meaning?.body.role as string | undefined) ?? null,
      },
    });
  }

  const edges: Edge<RelationshipEdgeData>[] = [];
  for (const rel of items.relationships) {
    const parsed = parseRelationshipSubject(rel.subject);
    if (!parsed) continue;
    const source = (rel.body.source as string | undefined) ?? "inferred";
    edges.push({
      id: rel.id,
      source: parsed.child,
      target: parsed.parent,
      type: RELATIONSHIP_EDGE_TYPE,
      data: { source, confidence: rel.confidence },
    });
  }

  return { nodes: layoutNodes(nodes, edges), edges, tableDetails };
}
