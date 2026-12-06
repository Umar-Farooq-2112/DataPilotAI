"use client";

import { Badge, Dialog } from "@/src/components/ui";
import type { RuleDetail, TableDetail } from "@/src/lib/knowledge-map/toFlow";

export interface TableDetailDialogProps {
  detail: TableDetail | null;
  onClose: () => void;
}

function formatCellValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

/** Row-level evidence for a rule with violations (SPEC-008 R7): up to 5 real violating rows,
 * already masked server-side (never re-mask here - the backend decides what's sensitive, this is
 * only a renderer). `[]` means the rule has violations but no primary key was available to anchor
 * a sample on, which is distinct from "no violations" (the parent only renders this at all when
 * `violations > 0`). */
function RuleViolations({ rule }: { rule: RuleDetail }) {
  if (rule.sampleViolations.length === 0) {
    return (
      <p className="mt-1 text-xs text-muted-foreground">
        {rule.violations} of {rule.support} rows violate this rule (
        {(rule.violationRate * 100).toFixed(2)}%) - no sample rows available.
      </p>
    );
  }
  const columns = Object.keys(rule.sampleViolations[0]!);
  return (
    <div className="mt-1 overflow-x-auto">
      <p className="mb-1 text-xs text-muted-foreground">
        {rule.violations} of {rule.support} rows violate this rule (
        {(rule.violationRate * 100).toFixed(2)}%) - showing up to {rule.sampleViolations.length}:
      </p>
      <table className="w-full border-collapse text-xs">
        <thead>
          <tr className="border-b border-border text-left text-muted-foreground">
            {columns.map((col) => (
              <th key={col} className="py-1 pr-3 font-mono font-normal">
                {col}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rule.sampleViolations.map((row, i) => (
            <tr key={i} className="border-b border-border/50">
              {columns.map((col) => (
                <td key={col} className="py-1 pr-3 font-mono">
                  {formatCellValue(row[col])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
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
              <ul className="flex flex-col gap-3">
                {detail.rules.map((rule) => (
                  <li key={rule.title} className="text-sm">
                    <div className="flex items-center gap-1.5">
                      <span>{rule.title}</span>
                      {rule.soft ? <Badge tone="neutral">soft</Badge> : null}
                      {rule.violations > 0 ? (
                        <Badge tone="warning">
                          {rule.violations} violation{rule.violations === 1 ? "" : "s"}
                        </Badge>
                      ) : null}
                    </div>
                    {rule.violations > 0 ? (
                      <RuleViolations rule={rule} />
                    ) : null}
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
