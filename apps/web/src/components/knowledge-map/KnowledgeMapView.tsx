"use client";

import "@xyflow/react/dist/style.css";

import { useMemo, useState } from "react";

import { Background, Controls, ReactFlow, type EdgeTypes, type NodeTypes } from "@xyflow/react";

import type { KnowledgeItemOut } from "@/lib/api-client/knowledge-map";
import {
  RELATIONSHIP_EDGE_TYPE,
  TABLE_NODE_TYPE,
  buildKnowledgeMapGraph,
} from "@/src/lib/knowledge-map/toFlow";

import { RelationshipEdgeLine } from "./RelationshipEdgeLine";
import { TableDetailDialog } from "./TableDetailDialog";
import { TableNode } from "./TableNode";

const nodeTypes: NodeTypes = { [TABLE_NODE_TYPE]: TableNode };
const edgeTypes: EdgeTypes = { [RELATIONSHIP_EDGE_TYPE]: RelationshipEdgeLine };

export interface KnowledgeMapViewProps {
  tableMeanings: KnowledgeItemOut[];
  columnMeanings: KnowledgeItemOut[];
  relationships: KnowledgeItemOut[];
  rules: KnowledgeItemOut[];
}

/** The ER diagram (SPEC-016 R8): tables as nodes, declared relationships solid, inferred dashed
 * with a confidence label; clicking a table opens its column/PII/rule detail panel. */
export function KnowledgeMapView({
  tableMeanings,
  columnMeanings,
  relationships,
  rules,
}: KnowledgeMapViewProps) {
  const [selectedTable, setSelectedTable] = useState<string | null>(null);

  const { nodes, edges, tableDetails } = useMemo(
    () => buildKnowledgeMapGraph({ tableMeanings, columnMeanings, relationships, rules }),
    [tableMeanings, columnMeanings, relationships, rules],
  );

  return (
    <div
      className="h-[600px] overflow-hidden rounded-xl border border-border bg-background shadow-sm"
      data-testid="knowledge-map-canvas"
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodeClick={(_, node) => setSelectedTable(node.id)}
        fitView
      >
        <Background />
        <Controls />
      </ReactFlow>
      <TableDetailDialog
        detail={selectedTable ? (tableDetails.get(selectedTable) ?? null) : null}
        onClose={() => setSelectedTable(null)}
      />
    </div>
  );
}
