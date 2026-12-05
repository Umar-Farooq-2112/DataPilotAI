"use client";

import { useState } from "react";

import { cn } from "@/src/lib/cn";

export interface CodeBlockProps {
  code: string;
  language?: string;
  className?: string;
}

export function CodeBlock({ code, language, className }: CodeBlockProps) {
  const [copied, setCopied] = useState(false);

  async function onCopy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard access can be denied (e.g. insecure context); the button simply stays "Copy".
    }
  }

  return (
    <div
      className={cn(
        "relative rounded-lg border border-border bg-surface-muted",
        className,
      )}
    >
      <button
        type="button"
        onClick={onCopy}
        className="absolute right-2 top-2 rounded-md border border-border bg-surface px-2 py-1 text-xs font-medium text-foreground shadow-sm transition-colors hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {copied ? "Copied" : "Copy"}
      </button>
      <pre className="overflow-x-auto p-4 pr-16 font-mono text-xs text-foreground">
        <code data-language={language}>{code}</code>
      </pre>
    </div>
  );
}
