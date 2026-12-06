"use client";

import { useState } from "react";

import { ApiError, analyzeConnection } from "@/lib/api-client/knowledge-map";
import { Button } from "@/src/components/ui";

export type AnalysisGateCode = "analysis_required" | "analysis_in_progress";

/** SPEC-018 R5/R6: the gate code if `err` is the MCP creation gate's 422, else `null`. */
export function analysisGateCode(err: unknown): AnalysisGateCode | null {
  return err instanceof ApiError &&
    (err.code === "analysis_required" || err.code === "analysis_in_progress")
    ? err.code
    : null;
}

/** SPEC-018 R6: the specific, actionable message for a blocked MCP create/draft call. "Analyze
 * now" starts a run; the caller's own action button is the retry once it finishes. */
export function AnalysisGateNotice({
  code,
  connectionId,
}: {
  code: AnalysisGateCode;
  connectionId: string;
}) {
  const [started, setStarted] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleAnalyze() {
    setAnalyzing(true);
    setError(null);
    try {
      await analyzeConnection(connectionId);
      setStarted(true);
    } catch (err) {
      // 409: a run is already queued or running - same outcome as starting one.
      if (err instanceof ApiError && err.status === 409) setStarted(true);
      else setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setAnalyzing(false);
    }
  }

  if (code === "analysis_in_progress" || started) {
    return (
      <p
        role="status"
        className="rounded-lg border border-border bg-surface-muted px-3 py-2 text-sm text-foreground"
      >
        Analysis is running - this will be ready shortly. Try again once it finishes.
      </p>
    );
  }
  return (
    <div
      role="alert"
      className="space-y-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-warning"
    >
      <p>
        This connection hasn&apos;t been analyzed yet. Tools are built from its analysis, so
        analyze it first.
      </p>
      <Button size="sm" disabled={analyzing} onClick={handleAnalyze}>
        {analyzing ? "Starting analysis..." : "Analyze now"}
      </Button>
      {error ? <p className="text-danger">{error}</p> : null}
    </div>
  );
}
