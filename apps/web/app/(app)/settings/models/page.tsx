"use client";

import { useEffect, useState } from "react";

import {
  ApiError,
  llm,
  type PriceOut,
  type ProviderOut,
  type RouteEntry,
  type RoutesBody,
  type TestResponse,
} from "@/lib/api-client/llm";

const KINDS = [
  "openai",
  "azure_openai",
  "anthropic",
  "gemini",
  "openai_compatible",
  "jev",
  "fake",
] as const;
const TIERS = ["small", "mid", "top", "decide"] as const;

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return `${err.code}: ${err.message}`;
  return err instanceof Error ? err.message : "unknown error";
}

export default function ModelsSettingsPage() {
  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-10 p-8 text-black dark:text-zinc-50">
      <h1 className="text-2xl font-semibold">Settings &rsaquo; Models</h1>
      <ProvidersSection />
      <RoutesSection />
      <PricesSection />
      <TestSection />
    </main>
  );
}

function ProvidersSection() {
  const [providers, setProviders] = useState<ProviderOut[]>([]);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<(typeof KINDS)[number]>("fake");
  const [apiKey, setApiKey] = useState("");
  const [status, setStatus] = useState("");

  const refresh = () =>
    llm
      .listProviders()
      .then(setProviders)
      .catch((e) => setStatus(errorMessage(e)));
  useEffect(() => {
    refresh();
  }, []);

  const save = async () => {
    setStatus("saving...");
    try {
      await llm.putProvider(name, {
        kind,
        config: {},
        enabled: true,
        api_key: apiKey || undefined,
      });
      setApiKey("");
      setStatus("saved");
      refresh();
    } catch (e) {
      setStatus(errorMessage(e));
    }
  };

  const checkHealth = async (providerName: string) => {
    setStatus(`checking ${providerName}...`);
    try {
      const health = await llm.checkHealth(providerName);
      setStatus(
        `${providerName}: ${health.ok ? "ok" : (health.detail ?? "not ok")}`,
      );
      refresh();
    } catch (e) {
      setStatus(errorMessage(e));
    }
  };

  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-lg font-medium">Providers</h2>
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b text-left">
            <th className="py-1">Name</th>
            <th>Kind</th>
            <th>Key set</th>
            <th>Enabled</th>
            <th>Last health</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {providers.map((p) => (
            <tr key={p.name} className="border-b">
              <td className="py-1">{p.name}</td>
              <td>{p.kind}</td>
              <td>{p.has_key ? "yes" : "no"}</td>
              <td>{p.enabled ? "yes" : "no"}</td>
              <td>
                {p.last_health
                  ? p.last_health.ok
                    ? "ok"
                    : "failed"
                  : "never checked"}
              </td>
              <td>
                <button
                  className="underline"
                  onClick={() => checkHealth(p.name)}
                >
                  Check health
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col text-sm">
          Name
          <input
            className="border px-2 py-1"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label className="flex flex-col text-sm">
          Kind
          <select
            className="border px-2 py-1"
            value={kind}
            onChange={(e) => setKind(e.target.value as (typeof KINDS)[number])}
          >
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col text-sm">
          API key (write-only)
          <input
            type="password"
            className="border px-2 py-1"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
          />
        </label>
        <button className="border px-3 py-1" onClick={save} disabled={!name}>
          Add / update
        </button>
      </div>
      {status && (
        <p className="text-sm text-zinc-600 dark:text-zinc-400">{status}</p>
      )}
    </section>
  );
}

function RoutesSection() {
  const [routes, setRoutes] = useState<RoutesBody>({});
  const [status, setStatus] = useState("");

  useEffect(() => {
    llm
      .getRoutes()
      .then(setRoutes)
      .catch((e) => setStatus(errorMessage(e)));
  }, []);

  const updateEntry = (
    tier: string,
    index: number,
    patch: Partial<RouteEntry>,
  ) => {
    setRoutes((prev) => {
      const entries = [...(prev[tier] ?? [])];
      entries[index] = { ...entries[index], ...patch };
      return { ...prev, [tier]: entries };
    });
  };

  const addEntry = (tier: string) => {
    setRoutes((prev) => ({
      ...prev,
      [tier]: [
        ...(prev[tier] ?? []),
        { provider: "", model: "", mode: "generate" },
      ],
    }));
  };

  const removeEntry = (tier: string, index: number) => {
    setRoutes((prev) => ({
      ...prev,
      [tier]: (prev[tier] ?? []).filter((_, i) => i !== index),
    }));
  };

  const move = (tier: string, index: number, delta: number) => {
    setRoutes((prev) => {
      const entries = [...(prev[tier] ?? [])];
      const target = index + delta;
      if (target < 0 || target >= entries.length) return prev;
      [entries[index], entries[target]] = [entries[target], entries[index]];
      return { ...prev, [tier]: entries };
    });
  };

  const save = async () => {
    setStatus("saving...");
    try {
      await llm.putRoutes(routes);
      setStatus("saved");
    } catch (e) {
      setStatus(errorMessage(e));
    }
  };

  return (
    <section className="flex flex-col gap-4">
      <h2 className="text-lg font-medium">Routes</h2>
      {TIERS.map((tier) => (
        <div key={tier} className="flex flex-col gap-1 border p-3">
          <h3 className="font-mono text-sm uppercase">{tier}</h3>
          {(routes[tier] ?? []).map((entry, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2 text-sm">
              <input
                className="border px-1"
                placeholder="provider"
                value={entry.provider}
                onChange={(e) =>
                  updateEntry(tier, i, { provider: e.target.value })
                }
              />
              <input
                className="border px-1"
                placeholder="model"
                value={entry.model}
                onChange={(e) =>
                  updateEntry(tier, i, { model: e.target.value })
                }
              />
              <select
                className="border px-1"
                value={entry.mode ?? "generate"}
                onChange={(e) =>
                  updateEntry(tier, i, {
                    mode: e.target.value as RouteEntry["mode"],
                  })
                }
              >
                <option value="generate">generate</option>
                <option value="structured_generate">structured_generate</option>
                <option value="decide">decide</option>
              </select>
              <button onClick={() => move(tier, i, -1)}>&uarr;</button>
              <button onClick={() => move(tier, i, 1)}>&darr;</button>
              <button onClick={() => removeEntry(tier, i)}>remove</button>
            </div>
          ))}
          <button
            className="w-fit border px-2 py-0.5 text-sm"
            onClick={() => addEntry(tier)}
          >
            + add fallback
          </button>
        </div>
      ))}
      <button className="w-fit border px-3 py-1" onClick={save}>
        Save routes
      </button>
      {status && (
        <p className="text-sm text-zinc-600 dark:text-zinc-400">{status}</p>
      )}
    </section>
  );
}

function PricesSection() {
  const [prices, setPrices] = useState<PriceOut[]>([]);
  const [status, setStatus] = useState("");

  useEffect(() => {
    llm
      .listPrices()
      .then(setPrices)
      .catch((e) => setStatus(errorMessage(e)));
  }, []);

  return (
    <section className="flex flex-col gap-2">
      <h2 className="text-lg font-medium">Prices</h2>
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b text-left">
            <th className="py-1">Kind</th>
            <th>Model</th>
            <th>Input / Mtok</th>
            <th>Output / Mtok</th>
            <th>Cached input / Mtok</th>
            <th>Effective from</th>
          </tr>
        </thead>
        <tbody>
          {prices.map((p) => (
            <tr
              key={`${p.provider_kind}:${p.model}:${p.effective_from}`}
              className="border-b"
            >
              <td className="py-1">{p.provider_kind}</td>
              <td>{p.model}</td>
              <td>${p.input_per_mtok}</td>
              <td>${p.output_per_mtok}</td>
              <td>${p.cached_input_per_mtok}</td>
              <td>{p.effective_from}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {prices.length === 0 && (
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          No prices configured yet; a route with no matching price records $0
          cost with a<code>missing_price</code> warning (R5).
        </p>
      )}
      {status && (
        <p className="text-sm text-zinc-600 dark:text-zinc-400">{status}</p>
      )}
    </section>
  );
}

function TestSection() {
  const [tier, setTier] = useState<"small" | "mid" | "top">("small");
  const [prompt, setPrompt] = useState("Say hello in five words.");
  const [result, setResult] = useState<TestResponse | null>(null);
  const [status, setStatus] = useState("");

  const run = async () => {
    setStatus("running...");
    setResult(null);
    try {
      const response = await llm.test({ tier, prompt });
      setResult(response);
      setStatus("");
    } catch (e) {
      setStatus(errorMessage(e));
    }
  };

  return (
    <section className="flex flex-col gap-2">
      <h2 className="text-lg font-medium">Test</h2>
      <div className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col text-sm">
          Tier
          <select
            className="border px-2 py-1"
            value={tier}
            onChange={(e) => setTier(e.target.value as "small" | "mid" | "top")}
          >
            <option value="small">small</option>
            <option value="mid">mid</option>
            <option value="top">top</option>
          </select>
        </label>
        <label className="flex flex-1 flex-col text-sm">
          Prompt
          <input
            className="border px-2 py-1"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
          />
        </label>
        <button className="border px-3 py-1" onClick={run}>
          Test
        </button>
      </div>
      {status && (
        <p className="text-sm text-zinc-600 dark:text-zinc-400">{status}</p>
      )}
      {result && (
        <div className="flex flex-col gap-1 border p-3 text-sm">
          <p>
            <strong>Response:</strong> {result.text}
          </p>
          <p>
            <strong>Provider/model:</strong> {result.provider} / {result.model}
          </p>
          <p>
            <strong>Tokens:</strong> {result.usage_input_tokens} in /{" "}
            {result.usage_output_tokens} out
          </p>
          <p>
            <strong>Cost:</strong> ${result.usd} &middot;{" "}
            <strong>Latency:</strong> {result.latency_ms}ms
          </p>
          <p>
            <strong>Attempts:</strong>
          </p>
          <ul className="list-disc pl-5">
            {result.attempts.map((a, i) => (
              <li key={i}>
                {a.provider}/{a.model}: {a.status}
                {a.error_class ? ` (${a.error_class})` : ""} - ${a.usd}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
