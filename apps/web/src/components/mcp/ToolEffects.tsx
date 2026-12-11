import type { ToolOut } from "@/lib/api-client/mcp";
import { Badge } from "@/src/components/ui";

/** SPEC-022 R9: a tool is multi-statement when it carries `steps` (single-statement tools use `sql`). */
export function isMultiStatement(tool: Pick<ToolOut, "steps">): boolean {
  return (tool.steps?.length ?? 0) > 0;
}

export function deletesData(tools: Pick<ToolOut, "effects">[]): boolean {
  return tools.some((t) => t.effects?.kinds.includes("delete"));
}

/** Only multi-statement tools carry `steps` back to the API; single-statement tools stay as before. */
export function stepsForSave(tool: Pick<ToolOut, "steps">) {
  return isMultiStatement(tool) ? { steps: tool.steps } : {};
}

export function ToolEffectBadges({ effects }: { effects?: ToolOut["effects"] }) {
  if (!effects) return null;
  return (
    <>
      {effects.kinds.includes("delete") ? <Badge tone="danger">Deletes</Badge> : null}
      {effects.multi_row ? <Badge tone="warning">Many rows</Badge> : null}
      {effects.tables_written.length > 1 ? (
        <Badge tone="warning">{effects.tables_written.length} tables</Badge>
      ) : null}
      {effects.cascades_to.map((table) => (
        <Badge key={table} tone="danger">
          Cascades into {table}
        </Badge>
      ))}
      {effects.undo === "partial" ? <Badge tone="warning">Undo partial</Badge> : null}
    </>
  );
}

/** Numbered, read-only statements; a ref reads "<- statement N's column". */
export function ToolStatements({ steps }: { steps: NonNullable<ToolOut["steps"]> }) {
  return (
    <ol className="space-y-2">
      {steps.map((step, i) => (
        <li key={i} className="text-xs">
          <p className="font-medium text-muted-foreground">Statement {i + 1}</p>
          <pre className="overflow-x-auto rounded-lg border border-border bg-surface-muted px-3 py-2 font-mono text-foreground">
            {step.sql}
          </pre>
          {Object.entries(step.refs ?? {}).map(([placeholder, ref]) => (
            <p key={placeholder} className="text-muted-foreground">
              {placeholder} {"<-"} statement {ref.step}&apos;s {ref.column}
            </p>
          ))}
        </li>
      ))}
    </ol>
  );
}

export function DeleteAcknowledgement({
  checked,
  onChange,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="flex items-center gap-2 text-sm text-danger">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      I understand these tools can delete data
    </label>
  );
}
