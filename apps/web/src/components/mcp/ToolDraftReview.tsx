"use client";

import type { McpDraftToolFailure, ToolOut } from "@/lib/api-client/mcp";
import { Badge, Card, FormField, Input, Textarea } from "@/src/components/ui";
import { ToolEffectBadges, ToolStatements, isMultiStatement } from "./ToolEffects";

/** A drafted tool plus whether the user wants to keep it in the final create/patch call. */
export interface ToolDraft extends ToolOut {
  included: boolean;
}

/** An existing tool the model proposed removing (SPEC-017 R9), plus whether to go through with
 * it - reviewed the same way as an added/updated tool, never applied silently. */
export interface DeletionDraft {
  name: string;
  included: boolean;
}

export function draftToolsFromResponse(tools: ToolOut[]): ToolDraft[] {
  return tools.map((t) => ({ ...t, included: true }));
}

export function deletionsFromResponse(names: string[]): DeletionDraft[] {
  return names.map((name) => ({ name, included: true }));
}

/** SPEC-017 R6/R7: the review screen shown after a prompt-driven draft - shared by the wizard's
 * "describe what you want" step and the detail page's "Edit with prompt" action. Each drafted
 * tool is editable (name/description/SQL) and can be included or excluded from what gets sent on
 * to create/patch; failed drafts are shown separately with their reason, never hidden. */
export function ToolDraftReview({
  value,
  onChange,
  deletions = [],
  onDeletionsChange,
  message,
  failed,
}: {
  value: ToolDraft[];
  onChange: (next: ToolDraft[]) => void;
  deletions?: DeletionDraft[];
  onDeletionsChange?: (next: DeletionDraft[]) => void;
  message?: string;
  failed: McpDraftToolFailure[];
}) {
  function update(index: number, patch: Partial<ToolDraft>) {
    onChange(value.map((t, i) => (i === index ? { ...t, ...patch } : t)));
  }

  function updateDeletion(index: number, included: boolean) {
    onDeletionsChange?.(deletions.map((d, i) => (i === index ? { ...d, included } : d)));
  }

  return (
    <div className="space-y-3">
      {message ? (
        <Card className="border-primary/30 bg-primary/5">
          <p className="text-sm text-foreground">{message}</p>
        </Card>
      ) : null}

      {deletions.map((deletion, i) => (
        <Card key={`delete-${i}`} className={!deletion.included ? "opacity-60" : undefined}>
          <div className="flex items-center justify-between gap-3">
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={deletion.included}
                onChange={(e) => updateDeletion(i, e.target.checked)}
              />
              Include
            </label>
            <Badge tone="danger">remove</Badge>
          </div>
          <p className="mt-2 text-sm text-foreground">{deletion.name}</p>
        </Card>
      ))}

      {value.map((tool, i) => (
        <Card key={i} className={!tool.included ? "opacity-60" : undefined}>
          <div className="flex items-start justify-between gap-3">
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={tool.included}
                onChange={(e) => update(i, { included: e.target.checked })}
              />
              Include
            </label>
            <div className="flex flex-wrap items-center justify-end gap-2">
              <Badge tone={tool.kind === "write" ? "primary" : "neutral"}>{tool.kind}</Badge>
              <ToolEffectBadges effects={tool.effects} />
            </div>
          </div>
          <div className="mt-2 space-y-2">
            <FormField label="Name">
              <Input value={tool.name} onChange={(e) => update(i, { name: e.target.value })} />
            </FormField>
            <FormField label="Description">
              <Textarea
                value={tool.description}
                onChange={(e) => update(i, { description: e.target.value })}
                className="min-h-12 text-xs"
              />
            </FormField>
            {isMultiStatement(tool) ? (
              <ToolStatements steps={tool.steps!} />
            ) : (
              <FormField label="SQL">
                <Textarea
                  value={tool.sql}
                  onChange={(e) => update(i, { sql: e.target.value })}
                  className="min-h-24 font-mono text-xs"
                />
              </FormField>
            )}
          </div>
          <p className="mt-2 text-xs text-muted-foreground">
            Tables: {tool.tables.join(", ") || "-"}
          </p>
          {tool.warnings && tool.warnings.length > 0 ? (
            <div className="mt-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning">
              {tool.warnings.map((w, wi) => (
                <p key={wi}>{w}</p>
              ))}
            </div>
          ) : null}
        </Card>
      ))}
      {value.length === 0 && deletions.length === 0 ? (
        <p className="text-sm text-muted-foreground">No tools were drafted.</p>
      ) : null}

      {failed.length > 0 ? (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold text-foreground">Could not be drafted</h3>
          {failed.map((f, i) => (
            <Card key={i} className="border-danger/30 bg-danger/5">
              <p className="text-sm text-foreground">{f.intent}</p>
              <p className="text-xs text-danger">{f.error}</p>
            </Card>
          ))}
        </div>
      ) : null}
    </div>
  );
}
