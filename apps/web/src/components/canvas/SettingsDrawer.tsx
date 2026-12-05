"use client";

import Link from "next/link";
import { useState } from "react";

import type { AgentOut } from "@/lib/api-client/agents";
import { ApiError, runAgent } from "@/lib/api-client/agents";
import { Badge, Button, FormField, Textarea } from "@/src/components/ui";

export interface SettingsDrawerProps {
  agentId: string;
  agent: AgentOut;
  onClose: () => void;
  onPublish: () => void;
  onPause: () => void;
  onResume: () => void;
}

/** R14's settings drawer: everything that used to live on the agent detail page's "Overview"
 * tab, now reachable from the canvas as a slide-in panel instead of a separate route. */
export function SettingsDrawer({
  agentId,
  agent,
  onClose,
  onPublish,
  onPause,
  onResume,
}: SettingsDrawerProps) {
  const [inputText, setInputText] = useState("{}");
  const [runMessage, setRunMessage] = useState<string | null>(null);
  const [runError, setRunError] = useState<string | null>(null);

  async function handleRunNow() {
    setRunMessage(null);
    setRunError(null);
    try {
      const input = inputText.trim() ? JSON.parse(inputText) : {};
      const { run_id } = await runAgent(agentId, { input });
      setRunMessage(`Started run ${run_id}.`);
    } catch (err) {
      setRunError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    }
  }

  return (
    <div
      className="absolute right-0 top-0 z-30 h-full w-96 shrink-0 overflow-y-auto border-l border-border bg-surface p-4 shadow-xl"
      data-testid="settings-drawer"
    >
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-foreground">Agent settings</h2>
        <Button variant="ghost" size="sm" onClick={onClose}>
          Close
        </Button>
      </div>

      <div className="mb-4 flex flex-col gap-2">
        <FormField
          label="Name"
          hint="Renaming isn't supported by the API yet."
        >
          <input
            className="input"
            value={agent.name}
            disabled
            aria-label="Agent name (read-only)"
          />
        </FormField>
        <p className="text-xs text-muted-foreground">
          Connection: <span className="font-mono">{agent.connection_id}</span>
        </p>
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          Status: <Badge tone={agent.status === "live" ? "success" : agent.status === "paused" ? "warning" : "neutral"}>{agent.status}</Badge>
        </div>
      </div>

      <div className="mb-4 flex gap-2">
        {agent.status === "draft" && (
          <Button size="sm" onClick={onPublish}>
            Publish
          </Button>
        )}
        {agent.status === "live" && (
          <Button size="sm" variant="secondary" onClick={onPause}>
            Pause
          </Button>
        )}
        {agent.status === "paused" && (
          <Button size="sm" variant="secondary" onClick={onResume}>
            Resume
          </Button>
        )}
      </div>

      {agent.status !== "draft" && (
        <div className="mb-4">
          <FormField label="Manual run input (JSON)">
            <Textarea
              className="h-24 font-mono text-xs"
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
            />
          </FormField>
          <Button size="sm" className="mt-2" onClick={handleRunNow}>
            Run now
          </Button>
          {runMessage && <p className="mt-2 text-sm text-success">{runMessage}</p>}
          {runError && <p className="mt-2 text-sm text-danger">{runError}</p>}
        </div>
      )}

      <Link
        href={`/agents/${agentId}`}
        className="mt-2 inline-block text-sm text-primary underline"
        data-testid="settings-drawer-full-history-link"
      >
        View full history (runs &amp; versions) →
      </Link>
    </div>
  );
}
