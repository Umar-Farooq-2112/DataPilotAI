"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  ApiError,
  BudgetIn,
  BudgetStatusOut,
  CostGroup,
  CostsOut,
  GroupBy,
  SummaryOut,
  getCosts,
  getCostsSummary,
  upsertBudget,
} from "@/lib/api-client/costs";

const GROUP_BY_OPTIONS: { value: GroupBy; label: string }[] = [
  { value: "model", label: "Model" },
  { value: "provider", label: "Provider" },
  { value: "agent", label: "Agent" },
  { value: "run", label: "Run" },
  { value: "purpose", label: "Purpose" },
  { value: "day", label: "Day" },
];

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return `${err.code}: ${err.message}`;
  return err instanceof Error ? err.message : "unknown error";
}

function usd(value: number): string {
  return `$${value.toFixed(2)}`;
}

function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

function daysAgoIso(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return d.toISOString().slice(0, 10);
}

function DayBarChart({ groups }: { groups: CostGroup[] }) {
  const max = Math.max(1, ...groups.map((g) => g.usd));
  return (
    <div className="flex h-32 items-end gap-1" role="img" aria-label="Spend by day">
      {groups.map((g) => (
        <div key={g.key} className="flex flex-1 flex-col items-center gap-1">
          <div
            title={`${g.key}: ${usd(g.usd)}`}
            className="w-full rounded-t bg-zinc-700 dark:bg-zinc-300"
            style={{ height: `${Math.max(2, (g.usd / max) * 100)}%` }}
          />
          <span className="rotate-0 text-[9px] text-zinc-500">
            {g.key.slice(5)}
          </span>
        </div>
      ))}
    </div>
  );
}

function SummaryCards({ summary }: { summary: SummaryOut }) {
  const cards = [
    { label: "Today", value: summary.today_usd },
    { label: "Last 7 days", value: summary.last_7d_usd },
    { label: "Last 30 days", value: summary.last_30d_usd },
    { label: "Month to date", value: summary.month_to_date_usd },
  ];
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {cards.map((c) => (
        <div
          key={c.label}
          className="rounded border border-zinc-300 p-3 dark:border-zinc-700"
        >
          <div className="text-xs text-zinc-500">{c.label}</div>
          <div className="text-lg font-semibold">{usd(c.value)}</div>
        </div>
      ))}
    </div>
  );
}

function BudgetsCard({
  budgets,
  onSaved,
}: {
  budgets: BudgetStatusOut[];
  onSaved: () => void;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const [limit, setLimit] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function save(budget: BudgetStatusOut) {
    setError(null);
    try {
      const data: BudgetIn = {
        scope: budget.scope,
        agent_id: budget.agent_id,
        period: budget.period,
        limit_usd: Number(limit),
        warn_pct: budget.warn_pct,
        enabled: budget.enabled,
      };
      await upsertBudget(data);
      setEditing(null);
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <div className="rounded border border-zinc-300 p-4 dark:border-zinc-700">
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-sm font-medium">Budgets</h2>
        <span className="text-xs text-zinc-500">advisory only -- never blocks a run</span>
      </div>
      {error && <p className="mb-2 text-xs text-red-600">{error}</p>}
      {budgets.length === 0 && (
        <p className="text-sm text-zinc-500">
          No budgets configured. Use the API (<code>PUT /v1/budgets</code>) to add one.
        </p>
      )}
      <ul className="space-y-2">
        {budgets.map((b) => {
          const pct = b.limit_usd > 0 ? (b.spend_usd / b.limit_usd) * 100 : 0;
          const key = `${b.scope}:${b.agent_id ?? ""}:${b.period}`;
          return (
            <li key={b.id} className="text-sm">
              <div className="flex items-center justify-between">
                <span>
                  {b.scope === "agent" ? `Agent ${b.agent_id}` : "Tenant"} · {b.period}
                </span>
                <span>
                  {usd(b.spend_usd)} / {usd(b.limit_usd)} ({pct.toFixed(0)}%)
                </span>
              </div>
              <div className="mt-1 h-1.5 w-full rounded bg-zinc-200 dark:bg-zinc-800">
                <div
                  className={`h-1.5 rounded ${pct >= 100 ? "bg-red-600" : pct >= b.warn_pct ? "bg-yellow-500" : "bg-green-600"}`}
                  style={{ width: `${Math.min(100, pct)}%` }}
                />
              </div>
              {editing === key ? (
                <div className="mt-1 flex gap-2">
                  <input
                    className="input w-24 text-xs"
                    value={limit}
                    onChange={(e) => setLimit(e.target.value)}
                    placeholder="limit $"
                  />
                  <button
                    className="rounded border border-zinc-400 px-2 py-0.5 text-xs"
                    onClick={() => save(b)}
                  >
                    Save
                  </button>
                  <button
                    className="text-xs underline"
                    onClick={() => setEditing(null)}
                  >
                    Cancel
                  </button>
                </div>
              ) : (
                <button
                  className="mt-1 text-xs underline"
                  onClick={() => {
                    setEditing(key);
                    setLimit(String(b.limit_usd));
                  }}
                >
                  Edit limit
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default function CostsPage() {
  const [from, setFrom] = useState(daysAgoIso(30));
  const [to, setTo] = useState(todayIso());
  const [groupBy, setGroupBy] = useState<GroupBy>("model");
  const [costs, setCosts] = useState<CostsOut | null>(null);
  const [summary, setSummary] = useState<SummaryOut | null>(null);
  const [runCosts, setRunCosts] = useState<CostsOut | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      const [costsData, summaryData, runData] = await Promise.all([
        getCosts({
          group_by: groupBy,
          from: `${from}T00:00:00Z`,
          to: `${to}T23:59:59Z`,
        }),
        getCostsSummary(),
        getCosts({
          group_by: "run",
          from: `${from}T00:00:00Z`,
          to: `${to}T23:59:59Z`,
        }),
      ]);
      setCosts(costsData);
      setSummary(summaryData);
      setRunCosts(runData);
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  useEffect(() => {
    // load() awaits before calling any setState, so this is a normal fetch-on-mount/filter-change,
    // not a synchronous cascading render.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load().catch(() => {
      // handled inside load()
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [from, to, groupBy]);

  return (
    <main className="mx-auto max-w-5xl p-8">
      <h1 className="mb-6 text-2xl font-semibold">Costs</h1>
      {error && <p className="mb-4 text-sm text-red-600">{error}</p>}

      {summary && <SummaryCards summary={summary} />}

      {summary && summary.price_coverage_warnings.length > 0 && (
        <div className="mt-4 rounded border border-yellow-400 bg-yellow-50 p-3 text-sm dark:bg-yellow-950">
          <strong>Missing prices:</strong>{" "}
          {summary.price_coverage_warnings
            .map((w) => `${w.provider}/${w.model}`)
            .join(", ")}{" "}
          -- <Link href="/settings/models" className="underline">fix in Settings → Models</Link>
        </div>
      )}

      <div className="mt-6 flex flex-wrap items-end gap-3">
        <label className="text-sm">
          From
          <input
            type="date"
            className="input ml-2"
            value={from}
            onChange={(e) => setFrom(e.target.value)}
          />
        </label>
        <label className="text-sm">
          To
          <input
            type="date"
            className="input ml-2"
            value={to}
            onChange={(e) => setTo(e.target.value)}
          />
        </label>
        <label className="text-sm">
          Group by
          <select
            className="input ml-2"
            value={groupBy}
            onChange={(e) => setGroupBy(e.target.value as GroupBy)}
          >
            {GROUP_BY_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {costs && groupBy === "day" && (
        <div className="mt-6">
          <DayBarChart groups={costs.groups} />
        </div>
      )}

      {costs && (
        <table className="mt-6 w-full border-collapse text-sm">
          <thead>
            <tr className="border-b border-zinc-300 text-left dark:border-zinc-700">
              <th className="py-2">{GROUP_BY_OPTIONS.find((o) => o.value === groupBy)?.label}</th>
              <th className="py-2 text-right">USD</th>
              <th className="py-2 text-right">Calls</th>
              <th className="py-2 text-right">Tokens in</th>
              <th className="py-2 text-right">Tokens out</th>
              <th className="py-2 text-right">Avg latency</th>
              <th className="py-2 text-right">Error rate</th>
            </tr>
          </thead>
          <tbody>
            {costs.groups.map((g) => (
              <tr key={g.key} className="border-b border-zinc-200 dark:border-zinc-800">
                <td className="py-2">
                  {groupBy === "run" ? (
                    <Link href={`/runs/${g.key}`} className="underline">
                      {g.label}
                    </Link>
                  ) : (
                    g.label
                  )}
                </td>
                <td className="py-2 text-right">{usd(g.usd)}</td>
                <td className="py-2 text-right">{g.calls}</td>
                <td className="py-2 text-right">{g.tokens_in}</td>
                <td className="py-2 text-right">{g.tokens_out}</td>
                <td className="py-2 text-right">
                  {g.avg_latency_ms !== null ? `${g.avg_latency_ms.toFixed(0)}ms` : "—"}
                </td>
                <td className="py-2 text-right">{(g.error_rate * 100).toFixed(1)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="mt-8 grid gap-6 sm:grid-cols-2">
        {summary && <BudgetsCard budgets={summary.budgets} onSaved={load} />}

        <div className="rounded border border-zinc-300 p-4 dark:border-zinc-700">
          <h2 className="mb-2 text-sm font-medium">Top runs by cost</h2>
          <ul className="space-y-1 text-sm">
            {(runCosts?.groups ?? []).slice(0, 10).map((g) => (
              <li key={g.key} className="flex justify-between">
                <Link href={`/runs/${g.key}`} className="underline">
                  {g.key}
                </Link>
                <span>{usd(g.usd)}</span>
              </li>
            ))}
            {runCosts && runCosts.groups.length === 0 && (
              <li className="text-zinc-500">No runs in this range.</li>
            )}
          </ul>
        </div>
      </div>
    </main>
  );
}
