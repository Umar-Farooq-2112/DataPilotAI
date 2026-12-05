"use client";

import { BaseEdge, EdgeLabelRenderer, getBezierPath, type EdgeProps } from "@xyflow/react";

import type { RelationshipEdgeData } from "@/src/lib/knowledge-map/toFlow";

/** Declared relationships render solid; inferred ones dashed with a confidence label (SPEC-016 R8,
 * SPEC-008 R6/R11). */
export function RelationshipEdgeLine({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  data,
  markerEnd,
}: EdgeProps) {
  const { source, confidence } = (data ?? { source: "inferred", confidence: 0 }) as RelationshipEdgeData;
  const inferred = source === "inferred";
  const [path, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
  });

  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        style={inferred ? { strokeDasharray: "4 4" } : undefined}
      />
      {inferred ? (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
            }}
            className="nodrag nopan rounded border border-border bg-surface px-1.5 py-0.5 text-[10px] text-muted-foreground shadow-sm"
          >
            {confidence.toFixed(2)}
          </div>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}
