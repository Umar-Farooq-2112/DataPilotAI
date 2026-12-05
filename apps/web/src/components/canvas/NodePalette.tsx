"use client";

import { useState } from "react";

import type { NodeCatalogEntry } from "@/lib/api-client/nodes";
import { StatusRow } from "@/src/components/ui/StatusRow";

export const PALETTE_DRAG_MIME = "application/x-datapilot-node-type";

export interface NodePaletteProps {
  entries: NodeCatalogEntry[];
}

/** The node palette sidebar (R2, collapsible per R12): every block node type from
 * `GET /v1/nodes`, grouped by `category`. Trigger-kind entries are excluded — the trigger is a
 * fixed card, not a draggable node (R7). */
export function NodePalette({ entries }: NodePaletteProps) {
  const [collapsed, setCollapsed] = useState(false);
  const blocks = entries.filter((e) => e.kind === "block");
  const byCategory = new Map<string, NodeCatalogEntry[]>();
  for (const entry of blocks) {
    byCategory.set(entry.category, [...(byCategory.get(entry.category) ?? []), entry]);
  }

  if (collapsed) {
    return (
      <div className="flex w-10 shrink-0 flex-col items-center border-r border-border bg-surface-muted/40 py-3">
        <button
          type="button"
          onClick={() => setCollapsed(false)}
          aria-label="Expand node palette"
          data-testid="palette-expand"
          className="rounded-md p-1.5 text-muted-foreground hover:bg-surface hover:text-foreground"
        >
          »
        </button>
      </div>
    );
  }

  return (
    <div className="flex w-56 shrink-0 flex-col overflow-y-auto border-r border-border bg-surface-muted/40 p-3">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          Node palette
        </h2>
        <button
          type="button"
          onClick={() => setCollapsed(true)}
          aria-label="Collapse node palette"
          data-testid="palette-collapse"
          className="rounded-md p-1 text-muted-foreground hover:bg-surface hover:text-foreground"
        >
          «
        </button>
      </div>
      {[...byCategory.entries()].map(([category, items]) => (
        <div key={category} className="mb-4">
          <StatusRow
            tone="neutral"
            label={category}
            trailing={String(items.length)}
            className="mb-1.5 py-0 capitalize"
          />
          <ul className="space-y-1.5">
            {items.map((entry) => (
              <li
                key={entry.type}
                draggable
                onDragStart={(e) => {
                  e.dataTransfer.setData(PALETTE_DRAG_MIME, entry.type);
                  e.dataTransfer.effectAllowed = "copy";
                }}
                className="cursor-grab rounded-lg border border-border bg-surface px-2 py-1.5 text-xs text-foreground shadow-sm transition-colors hover:border-primary/40 hover:bg-primary/5 active:cursor-grabbing"
                data-testid={`palette-item-${entry.type}`}
                title={entry.description}
              >
                {entry.display_name}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}
