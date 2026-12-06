"use client";

import { useState } from "react";

import type { ToolWebhookIn, ToolWebhookOut } from "@/lib/api-client/mcp";
import {
  Button,
  Dialog,
  FormField,
  Input,
  PasswordInput,
  Textarea,
} from "@/src/components/ui";

/** The keywords a body template may use (SPEC-019 R3) - kept in sync with
 * `core/channels/mcp/webhooks.py`'s `KEYWORDS`. */
const KEYWORDS = [
  "tool_name",
  "endpoint_id",
  "status",
  "duration_ms",
  "row_count",
  "called_at",
  "request",
  "response",
];

export interface WebhookConfigDialogProps {
  open: boolean;
  title: string;
  existing: ToolWebhookOut | null;
  saving: boolean;
  removing: boolean;
  error: string | null;
  onSave: (config: ToolWebhookIn) => void;
  onRemove: () => void;
  onClose: () => void;
}

/** SPEC-019 R6: the shared webhook config form, used both for an endpoint-level webhook (fires on
 * every tool call) and a single tool's webhook. */
export function WebhookConfigDialog({
  open,
  title,
  existing,
  saving,
  removing,
  error,
  onSave,
  onRemove,
  onClose,
}: WebhookConfigDialogProps) {
  const [url, setUrl] = useState(existing?.url ?? "");
  const [secret, setSecret] = useState("");
  const [bodyTemplate, setBodyTemplate] = useState(existing?.body_template ?? "");
  const [enabled, setEnabled] = useState(existing?.enabled ?? true);

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={title}
      footer={
        <div className="flex justify-between">
          <div>
            {existing ? (
              <Button variant="danger" disabled={removing} onClick={onRemove}>
                {removing ? "Removing..." : "Remove webhook"}
              </Button>
            ) : null}
          </div>
          <div className="flex gap-2">
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button
              disabled={saving || !url.trim() || (!existing && !secret.trim())}
              onClick={() =>
                onSave({
                  url,
                  secret: secret.trim() || undefined,
                  body_template: bodyTemplate.trim() || null,
                  enabled,
                })
              }
            >
              {saving ? "Saving..." : "Save"}
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-3">
        <p className="text-xs text-muted-foreground">
          Fires a signed HTTP POST whenever this {existing ? "" : "tool/endpoint "}is called.
          Delivery is queued and retried in the background - it never slows down the tool call
          itself.
        </p>
        {error ? (
          <p role="alert" className="text-sm text-danger">
            {error}
          </p>
        ) : null}
        <FormField label="URL">
          <Input
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://example.com/hooks/datapilot"
            name="webhook-url"
            autoComplete="off"
            data-1p-ignore
            data-lpignore="true"
          />
        </FormField>
        <FormField
          label={existing ? "Secret (leave blank to keep the current one)" : "Secret"}
        >
          <PasswordInput
            value={secret}
            onChange={(e) => setSecret(e.target.value)}
            placeholder={existing ? "unchanged" : "used to HMAC-sign each delivery"}
            name="webhook-secret"
            autoComplete="new-password"
            data-1p-ignore
            data-lpignore="true"
          />
        </FormField>
        <FormField label="Body template (optional)">
          <Textarea
            className="h-24 font-mono text-xs"
            value={bodyTemplate}
            onChange={(e) => setBodyTemplate(e.target.value)}
            placeholder={`{"tool": {{tool_name}}, "data": {{response}}}`}
          />
        </FormField>
        <p className="text-xs text-muted-foreground">
          Keywords: {KEYWORDS.map((k) => `{{${k}}}`).join(", ")}. Leave blank to send the full
          default payload.
        </p>
        <label className="flex items-center gap-2 text-xs text-muted-foreground">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
          />
          Enabled
        </label>
      </div>
    </Dialog>
  );
}
