"use client";

import { use, useCallback, useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  ApprovalOut,
  decideApproval,
  getApproval,
} from "@/lib/api-client/approvals";
import { PENDING_APPROVALS_QUERY_KEY } from "@/src/api/badges";
import { ConfirmDialog } from "@/src/components/ui/ConfirmDialog";

interface DbWriteAction {
  kind?: string;
  sql?: string;
  table?: string;
  params?: Record<string, unknown>;
  policy_reasons?: { rule: string; code: string; message: string }[];
  message?: string;
}

interface RowDiff {
  pk: Record<string, unknown>;
  before: Record<string, unknown> | null;
  after: Record<string, unknown>;
  changed_columns: string[];
}

interface RuleCheckResult {
  rule_id: string;
  rule_type: string;
  soft: boolean;
  ok: boolean;
  violations_count: number;
  message: string;
}

interface WritePreview {
  affected_count?: number;
  rows?: RowDiff[];
  truncated?: boolean;
  rule_results?: RuleCheckResult[];
}

const SHOWN_ROWS = 100;

export default function ApprovalDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const queryClient = useQueryClient();
  const [approval, setApproval] = useState<ApprovalOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<"approve" | "reject" | null>(
    null,
  );
  const [reason, setReason] = useState("");

  const load = useCallback(() => {
    getApproval(id)
      .then(setApproval)
      .catch((err) =>
        setError(
          err instanceof Error ? err.message : "failed to load approval",
        ),
      );
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  async function handleDecide(decision: "approve" | "reject") {
    setConfirming(null);
    setError(null);
    try {
      await decideApproval(id, decision, reason || undefined);
      load();
      await queryClient.invalidateQueries({ queryKey: PENDING_APPROVALS_QUERY_KEY });
    } catch (err) {
      setError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    }
  }

  if (!approval) {
    return <main className="mx-auto max-w-4xl p-8">Loading…</main>;
  }

  const action = approval.action as DbWriteAction;
  const preview = approval.preview as WritePreview;
  const rows = (preview.rows ?? []).slice(0, SHOWN_ROWS);
  const isManual = action.kind === "manual_approval";

  return (
    <main className="mx-auto max-w-4xl p-8">
      <h1 className="text-2xl font-semibold">Approval {approval.id}</h1>
      <p className="mt-1 text-sm text-zinc-500">
        Run {approval.run_id} · status {approval.status}
      </p>

      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}

      {isManual ? (
        <p className="mt-4 text-sm">{action.message}</p>
      ) : (
        <>
          <h2 className="mt-6 text-sm font-medium">Statement</h2>
          <pre className="mt-2 overflow-auto rounded bg-zinc-100 p-3 text-xs dark:bg-zinc-900">
            {action.sql}
          </pre>
          <h2 className="mt-4 text-sm font-medium">Bound parameters</h2>
          <pre className="mt-2 overflow-auto rounded bg-zinc-100 p-3 text-xs dark:bg-zinc-900">
            {JSON.stringify(action.params ?? {}, null, 2)}
          </pre>

          {action.policy_reasons && action.policy_reasons.length > 0 && (
            <>
              <h2 className="mt-4 text-sm font-medium">
                Why approval is needed
              </h2>
              <ul className="mt-2 text-sm">
                {action.policy_reasons.map((r, i) => (
                  <li key={i}>
                    <span className="font-mono text-xs text-zinc-500">
                      {r.rule}
                    </span>{" "}
                    — {r.message}
                  </li>
                ))}
              </ul>
            </>
          )}

          {preview.rule_results && preview.rule_results.length > 0 && (
            <>
              <h2 className="mt-4 text-sm font-medium">Rule checks</h2>
              <ul className="mt-2 text-sm">
                {preview.rule_results.map((r) => (
                  <li key={r.rule_id}>
                    {r.ok ? "✅" : "❌"} {r.rule_type} ({r.rule_id})
                    {!r.ok && ` — ${r.message} (${r.violations_count} row(s))`}
                  </li>
                ))}
              </ul>
            </>
          )}

          <h2 className="mt-4 text-sm font-medium">
            Rows affected: {preview.affected_count ?? 0}
            {preview.truncated &&
              ` (showing ${SHOWN_ROWS} of ${preview.affected_count})`}
          </h2>
          <table className="mt-2 w-full border-collapse text-xs">
            <thead>
              <tr className="border-b border-zinc-300 text-left dark:border-zinc-700">
                <th className="py-1">Primary key</th>
                <th className="py-1">Before</th>
                <th className="py-1">After</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, i) => (
                <tr
                  key={i}
                  className="border-b border-zinc-200 align-top dark:border-zinc-800"
                >
                  <td className="py-1 font-mono">{JSON.stringify(row.pk)}</td>
                  <td className="py-1">
                    {row.before
                      ? Object.entries(row.before).map(([k, v]) => (
                          <div
                            key={k}
                            className={
                              row.changed_columns.includes(k)
                                ? "bg-red-100 dark:bg-red-950"
                                : ""
                            }
                          >
                            {k}: {JSON.stringify(v)}
                          </div>
                        ))
                      : "(new row)"}
                  </td>
                  <td className="py-1">
                    {Object.entries(row.after).map(([k, v]) => (
                      <div
                        key={k}
                        className={
                          row.changed_columns.includes(k)
                            ? "bg-green-100 dark:bg-green-950"
                            : ""
                        }
                      >
                        {k}: {JSON.stringify(v)}
                      </div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {approval.status === "pending" && (
        <div className="mt-6 space-y-2">
          <textarea
            className="input w-full"
            placeholder="Reason (optional)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <div className="flex gap-2">
            <button
              className="rounded bg-green-700 px-4 py-2 text-sm text-white"
              onClick={() => setConfirming("approve")}
            >
              Approve
            </button>
            <button
              className="rounded border border-red-400 px-4 py-2 text-sm text-red-700 dark:text-red-400"
              onClick={() => setConfirming("reject")}
            >
              Reject
            </button>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={confirming !== null}
        title={
          confirming === "approve"
            ? `Approve this write affecting ${preview.affected_count ?? 0} row(s)?`
            : "Reject this approval?"
        }
        confirmLabel={confirming === "approve" ? "Approve" : "Reject"}
        destructive={confirming === "reject"}
        onConfirm={() => confirming && handleDecide(confirming)}
        onCancel={() => setConfirming(null)}
      />
    </main>
  );
}
