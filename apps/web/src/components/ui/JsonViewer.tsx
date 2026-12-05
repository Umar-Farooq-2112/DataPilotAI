"use client";

import { useState } from "react";

import { cn } from "@/src/lib/cn";

export interface JsonViewerProps {
  data: unknown;
  className?: string;
}

/** A collapsible JSON tree, with a top-level "Copy" button for the whole value. */
export function JsonViewer({ data, className }: JsonViewerProps) {
  const [copied, setCopied] = useState(false);

  async function onCopy() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(data, null, 2));
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard access can be denied; the button simply stays "Copy".
    }
  }

  return (
    <div
      className={cn(
        "rounded-lg border border-border bg-surface-muted p-3",
        className,
      )}
    >
      <div className="mb-2 flex justify-end">
        <button
          type="button"
          onClick={onCopy}
          className="rounded-md border border-border bg-surface px-2 py-1 text-xs font-medium text-foreground shadow-sm transition-colors hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <div className="font-mono text-xs text-foreground">
        <JsonNode value={data} name={null} depth={0} />
      </div>
    </div>
  );
}

function JsonNode({
  value,
  name,
  depth,
}: {
  value: unknown;
  name: string | null;
  depth: number;
}) {
  const [open, setOpen] = useState(depth < 2);
  const isObject = value !== null && typeof value === "object";

  if (!isObject) {
    return (
      <div style={{ paddingLeft: depth * 12 }}>
        {name !== null ? (
          <span className="text-muted-foreground">{name}: </span>
        ) : null}
        <span>{JSON.stringify(value)}</span>
      </div>
    );
  }

  const entries = Array.isArray(value)
    ? value.map((item, index) => [String(index), item] as const)
    : Object.entries(value as Record<string, unknown>);
  const label = Array.isArray(value)
    ? `Array(${entries.length})`
    : `Object(${entries.length})`;

  return (
    <div style={{ paddingLeft: depth * 12 }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="text-left hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
      >
        {name !== null ? (
          <span className="text-muted-foreground">{name}: </span>
        ) : null}
        <span>
          {open ? "▾" : "▸"} {label}
        </span>
      </button>
      {open ? (
        <div>
          {entries.map(([key, item]) => (
            <JsonNode key={key} value={item} name={key} depth={depth + 1} />
          ))}
        </div>
      ) : null}
    </div>
  );
}
