"use client";

import { Badge, Dialog } from "@/src/components/ui";
import type { TableDetail } from "@/src/lib/knowledge-map/toFlow";

export interface TableDetailDialogProps {
  detail: TableDetail | null;
  onClose: () => void;
}

/** The panel opened by clicking a table node (SPEC-016 R8): its columns (with PII flags) and
 * business-rule summaries, exactly as the knowledge-map API already returns them. */
export function TableDetailDialog({ detail, onClose }: TableDetailDialogProps) {
  return (
    <Dialog open={detail !== null} onClose={onClose} title={detail?.table ?? ""}>
      {detail ? (
        <div className="flex max-h-[60vh] flex-col gap-4 overflow-y-auto">
          {detail.description ? (
            <p className="text-sm text-muted-foreground">{detail.description}</p>
          ) : null}

          <div>
            <h3 className="mb-2 text-xs font-semibold uppercase text-muted-foreground">
              Columns
            </h3>
            {detail.columns.length > 0 ? (
              <ul className="flex flex-col gap-1.5">
                {detail.columns.map((column) => (
                  <li key={column.name} className="flex items-center justify-between gap-2 text-sm">
                    <span className="font-mono text-xs">{column.name}</span>
                    <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      {column.semanticType ?? "—"}
                      {column.pii ? <Badge tone="warning">PII</Badge> : null}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-muted-foreground">No column meanings yet.</p>
            )}
          </div>

          <div>
            <h3 className="mb-2 text-xs font-semibold uppercase text-muted-foreground">
              Business rules
            </h3>
            {detail.rules.length > 0 ? (
              <ul className="flex flex-col gap-1.5">
                {detail.rules.map((rule) => (
                  <li key={rule.title} className="text-sm">
                    <span>{rule.title}</span>{" "}
                    {rule.soft ? <Badge tone="neutral">soft</Badge> : null}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-muted-foreground">No rules mined for this table yet.</p>
            )}
          </div>
        </div>
      ) : null}
    </Dialog>
  );
}
