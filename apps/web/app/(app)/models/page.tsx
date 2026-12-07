"use client";

import { useEffect, useState } from "react";

import { ApiError, llm, type PriceOut, type ProviderOut, type RoutesBody } from "@/lib/api-client/llm";
import {
  Badge,
  Button,
  Dialog,
  EmptyState,
  ErrorState,
  FormField,
  Input,
  PageHeader,
  PasswordInput,
  Select,
  Table,
  Tabs,
} from "@/src/components/ui";

type Kind =
  | "openai"
  | "azure_openai"
  | "anthropic"
  | "gemini"
  | "openai_compatible"
  | "jev"
  | "fake";

const KIND_OPTIONS: { value: Kind; label: string }[] = [
  { value: "openai", label: "OpenAI" },
  { value: "azure_openai", label: "Azure OpenAI" },
  { value: "anthropic", label: "Anthropic" },
  { value: "gemini", label: "Gemini" },
  { value: "openai_compatible", label: "OpenAI-compatible (self-hosted)" },
  { value: "jev", label: "Jev (decision model)" },
  { value: "fake", label: "Fake (no network, for testing)" },
];

const KIND_LABEL: Record<Kind, string> = Object.fromEntries(
  KIND_OPTIONS.map((k) => [k.value, k.label]),
) as Record<Kind, string>;

interface FieldDef {
  key: string;
  label: string;
  hint?: string;
  placeholder?: string;
  required?: boolean;
  options?: string[];
}

const KIND_FIELDS: Record<Kind, FieldDef[]> = {
  openai: [
    { key: "model", label: "Model name", placeholder: "gpt-4o-mini", hint: "Used when you test this model. Optional." },
    { key: "base_url", label: "Base URL", hint: "Optional — only for a custom OpenAI-compatible endpoint." },
  ],
  azure_openai: [
    { key: "endpoint", label: "Endpoint", required: true, placeholder: "https://your-resource.openai.azure.com" },
    { key: "api_version", label: "API version", required: true, placeholder: "2024-10-21" },
    { key: "model", label: "Deployment name", required: true, hint: "The deployment this model calls, and what gets health-checked." },
  ],
  anthropic: [
    { key: "model", label: "Model name", placeholder: "claude-haiku-4-5", hint: "Used when you test this model. Optional." },
  ],
  gemini: [
    { key: "model", label: "Model name", placeholder: "gemini-2.5-flash", hint: "Used when you test this model. Optional." },
  ],
  openai_compatible: [
    { key: "base_url", label: "Base URL", required: true, placeholder: "http://localhost:11434/v1" },
    { key: "model", label: "Model name", hint: "Used when you test this model. Optional." },
  ],
  jev: [{ key: "gateway", label: "Gateway", required: true, options: ["vercel", "cloudflare"] }],
  fake: [],
};

const NEEDS_API_KEY: Record<Kind, boolean> = {
  openai: true,
  azure_openai: true,
  anthropic: true,
  gemini: true,
  openai_compatible: false,
  jev: true,
  fake: false,
};

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return `${err.code}: ${err.message}`;
  return err instanceof Error ? err.message : "unknown error";
}

export default function ModelsPage() {
  return (
    <main className="mx-auto max-w-4xl p-8">
      <PageHeader
        title="Models"
        description="LLM providers and models available to agents, suggestions and MCP tool generation."
      />
      <Tabs
        items={[
          { value: "providers", label: "Providers", content: <ProvidersTab /> },
          { value: "prices", label: "Prices", content: <PricesTab /> },
        ]}
      />
    </main>
  );
}

function ProvidersTab() {
  const [providers, setProviders] = useState<ProviderOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<ProviderOut | "new" | null>(null);
  const [confirmDeleteName, setConfirmDeleteName] = useState<string | null>(null);
  const [rowStatus, setRowStatus] = useState<Record<string, string>>({});

  async function refresh() {
    try {
      setError(null);
      setProviders(await llm.listProviders());
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function handleTest(name: string) {
    setRowStatus((s) => ({ ...s, [name]: "testing..." }));
    try {
      const health = await llm.checkHealth(name);
      setRowStatus((s) => ({ ...s, [name]: health.ok ? "ok" : health.detail ?? "failed" }));
      await refresh();
    } catch (err) {
      setRowStatus((s) => ({ ...s, [name]: errorMessage(err) }));
    }
  }

  async function handleDelete(name: string) {
    try {
      await llm.deleteProvider(name);
      setConfirmDeleteName(null);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <div>
      <div className="mb-4 flex justify-end">
        <Button onClick={() => setEditing("new")}>Add model</Button>
      </div>

      {error ? (
        <div className="mb-6">
          <ErrorState description={error} onRetry={refresh} />
        </div>
      ) : null}

      {providers !== null && providers.length === 0 ? (
        <EmptyState
          title="No models yet"
          description="Add a model to let agents, suggestions and MCP tools actually call an LLM."
          action={<Button onClick={() => setEditing("new")}>Add model</Button>}
        />
      ) : (
        <Table
          columns={[
            { key: "name", header: "Name", render: (p: ProviderOut) => p.name },
            { key: "kind", header: "Provider", render: (p: ProviderOut) => KIND_LABEL[p.kind as Kind] ?? p.kind },
            { key: "model", header: "Model", render: (p: ProviderOut) => String(p.config.model ?? "—") },
            { key: "key", header: "Key", render: (p: ProviderOut) => (p.has_key ? "set" : "none") },
            {
              key: "health",
              header: "Health",
              render: (p: ProviderOut) =>
                rowStatus[p.name] ? (
                  <span className="text-xs text-muted-foreground">{rowStatus[p.name]}</span>
                ) : p.last_health ? (
                  <Badge tone={p.last_health.ok ? "success" : "danger"}>
                    {p.last_health.ok ? "ok" : "failed"}
                  </Badge>
                ) : (
                  <Badge tone="neutral">never checked</Badge>
                ),
            },
            {
              key: "actions",
              header: "",
              render: (p: ProviderOut) =>
                confirmDeleteName === p.name ? (
                  <span className="flex items-center justify-end gap-2">
                    <Button variant="danger" size="sm" onClick={() => handleDelete(p.name)}>
                      Confirm delete
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => setConfirmDeleteName(null)}>
                      Cancel
                    </Button>
                  </span>
                ) : (
                  <span className="flex items-center justify-end gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={rowStatus[p.name] === "testing..."}
                      onClick={() => handleTest(p.name)}
                    >
                      Test
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => setEditing(p)}>
                      Edit
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => setConfirmDeleteName(p.name)}>
                      Delete
                    </Button>
                  </span>
                ),
            },
          ]}
          rows={providers ?? []}
          rowKey={(p) => p.name}
          isLoading={providers === null}
        />
      )}

      {editing !== null ? (
        <AddModelDialog
          provider={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null);
            await refresh();
          }}
        />
      ) : null}
    </div>
  );
}

function AddModelDialog({
  provider,
  onClose,
  onSaved,
}: {
  provider: ProviderOut | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(provider?.name ?? "");
  const [kind, setKind] = useState<Kind>((provider?.kind as Kind) ?? "openai");
  const [fields, setFields] = useState<Record<string, string>>(
    Object.fromEntries(
      Object.entries(provider?.config ?? {}).map(([k, v]) => [k, String(v ?? "")]),
    ),
  );
  const [apiKey, setApiKey] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isEdit = provider !== null;
  const fieldDefs = KIND_FIELDS[kind];

  async function handleSave() {
    setSaving(true);
    setError(null);
    try {
      const config: Record<string, string> = {};
      for (const def of fieldDefs) {
        const value = fields[def.key]?.trim();
        if (value) config[def.key] = value;
      }
      await llm.putProvider(name.trim(), {
        kind,
        config,
        api_key: apiKey || undefined,
        enabled: true,
      });
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  const canSave =
    name.trim().length > 0 &&
    fieldDefs.every((def) => !def.required || fields[def.key]?.trim()) &&
    (isEdit || !NEEDS_API_KEY[kind] || apiKey.trim().length > 0);

  return (
    <Dialog
      open
      onClose={onClose}
      title={isEdit ? `Edit ${provider.name}` : "Add model"}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={!canSave} loading={saving}>
            {isEdit ? "Save" : "Add model"}
          </Button>
        </>
      }
    >
      <div className="flex max-h-[60vh] flex-col gap-4 overflow-y-auto pr-1">
        {error ? <ErrorState description={error} /> : null}
        <FormField
          label="Name"
          hint="How this model is identified everywhere else in the app. Lowercase letters, numbers, - and _ only."
        >
          <Input
            value={name}
            disabled={isEdit}
            onChange={(e) =>
              setName(e.target.value.toLowerCase().replace(/[^a-z0-9_-]+/g, "-"))
            }
            placeholder="e.g. azure-gpt4o"
          />
        </FormField>
        <FormField label="Provider">
          <Select
            value={kind}
            disabled={isEdit}
            onChange={(e) => {
              setKind(e.target.value as Kind);
              setFields({});
            }}
          >
            {KIND_OPTIONS.map((k) => (
              <option key={k.value} value={k.value}>
                {k.label}
              </option>
            ))}
          </Select>
        </FormField>
        {fieldDefs.map((def) =>
          def.options ? (
            <FormField key={def.key} label={def.label} hint={def.hint}>
              <Select
                value={fields[def.key] ?? def.options[0]}
                onChange={(e) => setFields((f) => ({ ...f, [def.key]: e.target.value }))}
              >
                {def.options.map((o) => (
                  <option key={o} value={o}>
                    {o}
                  </option>
                ))}
              </Select>
            </FormField>
          ) : (
            <FormField key={def.key} label={def.label} hint={def.hint}>
              <Input
                value={fields[def.key] ?? ""}
                placeholder={def.placeholder}
                onChange={(e) => setFields((f) => ({ ...f, [def.key]: e.target.value }))}
              />
            </FormField>
          ),
        )}
        {NEEDS_API_KEY[kind] ? (
          <FormField
            label="API key"
            hint={isEdit ? "Leave blank to keep the existing key." : undefined}
          >
            <PasswordInput value={apiKey} onChange={(e) => setApiKey(e.target.value)} />
          </FormField>
        ) : null}
      </div>
    </Dialog>
  );
}

function missingPriceDescriptions(
  providers: ProviderOut[],
  routes: RoutesBody,
  prices: PriceOut[],
): string[] {
  const providerKindByName = new Map(providers.map((p) => [p.name, p.kind]));
  const priced = new Set(prices.map((p) => `${p.provider_kind}/${p.model}`));
  const missing = new Set<string>();
  for (const entries of Object.values(routes)) {
    for (const entry of entries) {
      const kind = providerKindByName.get(entry.provider);
      if (!kind || kind === "fake") continue;
      const key = `${kind}/${entry.model}`;
      if (!priced.has(key)) missing.add(key);
    }
  }
  return [...missing];
}

function PricesTab() {
  const [prices, setPrices] = useState<PriceOut[] | null>(null);
  const [missing, setMissing] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<PriceOut | "new" | null>(null);

  async function refreshPrices() {
    try {
      setError(null);
      const [priceRows, providers, routes] = await Promise.all([
        llm.listPrices(),
        llm.listProviders(),
        llm.getRoutes(),
      ]);
      setPrices(priceRows);
      setMissing(missingPriceDescriptions(providers, routes, priceRows));
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  useEffect(() => {
    // refreshPrices() awaits before calling any setState, so this is a normal fetch-on-mount,
    // not a synchronous cascading render.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    refreshPrices();
  }, []);

  return (
    <div>
      <div className="mb-4 flex justify-end">
        <Button onClick={() => setEditing("new")}>Add price</Button>
      </div>

      {error ? (
        <div className="mb-6">
          <ErrorState description={error} onRetry={refreshPrices} />
        </div>
      ) : null}

      {missing.length > 0 ? (
        <div className="mb-4 flex flex-col gap-2">
          {missing.map((key) => (
            <Badge key={key} tone="warning">
              {key.replace("/", " / ")} has no price (configured route, no cost tracked)
            </Badge>
          ))}
        </div>
      ) : null}

      {prices !== null && prices.length === 0 ? (
        <EmptyState
          title="No prices yet"
          description="Add a price so this model's cost is tracked instead of showing $0."
          action={<Button onClick={() => setEditing("new")}>Add price</Button>}
        />
      ) : (
        <Table
          columns={[
            { key: "provider_kind", header: "Provider kind", render: (p: PriceOut) => p.provider_kind },
            { key: "model", header: "Model", render: (p: PriceOut) => p.model },
            { key: "input", header: "Input $/Mtok", render: (p: PriceOut) => String(p.input_per_mtok) },
            { key: "output", header: "Output $/Mtok", render: (p: PriceOut) => String(p.output_per_mtok) },
            {
              key: "cached_input",
              header: "Cached input $/Mtok",
              render: (p: PriceOut) => String(p.cached_input_per_mtok),
            },
            {
              key: "effective_from",
              header: "Effective from",
              render: (p: PriceOut) => new Date(p.effective_from).toISOString().slice(0, 10),
            },
            {
              key: "actions",
              header: "",
              render: (p: PriceOut) => (
                <span className="flex justify-end">
                  <Button variant="ghost" size="sm" onClick={() => setEditing(p)}>
                    Edit
                  </Button>
                </span>
              ),
            },
          ]}
          rows={prices ?? []}
          rowKey={(p) => `${p.provider_kind}/${p.model}/${p.effective_from}`}
          isLoading={prices === null}
        />
      )}

      {editing !== null ? (
        <AddPriceDialog
          price={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={async () => {
            setEditing(null);
            await refreshPrices();
          }}
        />
      ) : null}
    </div>
  );
}

function AddPriceDialog({
  price,
  onClose,
  onSaved,
}: {
  price: PriceOut | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const isEdit = price !== null;
  const [providerKind, setProviderKind] = useState<Kind>((price?.provider_kind as Kind) ?? "azure_openai");
  const [model, setModel] = useState(price?.model ?? "");
  const [inputPerMtok, setInputPerMtok] = useState(String(price?.input_per_mtok ?? ""));
  const [outputPerMtok, setOutputPerMtok] = useState(String(price?.output_per_mtok ?? ""));
  const [cachedInputPerMtok, setCachedInputPerMtok] = useState(
    String(price?.cached_input_per_mtok ?? "0"),
  );
  const [effectiveFrom, setEffectiveFrom] = useState(
    price ? new Date(price.effective_from).toISOString().slice(0, 10) : new Date().toISOString().slice(0, 10),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSave() {
    setSaving(true);
    setError(null);
    try {
      await llm.putPrices([
        {
          provider_kind: providerKind,
          model: model.trim(),
          input_per_mtok: Number(inputPerMtok),
          output_per_mtok: Number(outputPerMtok),
          cached_input_per_mtok: Number(cachedInputPerMtok || "0"),
          effective_from: new Date(effectiveFrom).toISOString(),
        },
      ]);
      onSaved();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  const canSave =
    model.trim().length > 0 &&
    inputPerMtok.trim().length > 0 &&
    outputPerMtok.trim().length > 0 &&
    !Number.isNaN(Number(inputPerMtok)) &&
    !Number.isNaN(Number(outputPerMtok));

  return (
    <Dialog
      open
      onClose={onClose}
      title={isEdit ? `Edit price for ${price.provider_kind}/${price.model}` : "Add price"}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={!canSave} loading={saving}>
            {isEdit ? "Save" : "Add price"}
          </Button>
        </>
      }
    >
      <div className="flex max-h-[60vh] flex-col gap-4 overflow-y-auto pr-1">
        {error ? <ErrorState description={error} /> : null}
        <FormField label="Provider kind">
          <Select
            value={providerKind}
            disabled={isEdit}
            onChange={(e) => setProviderKind(e.target.value as Kind)}
          >
            {KIND_OPTIONS.map((k) => (
              <option key={k.value} value={k.value}>
                {k.label}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField label="Model" hint="The exact model/deployment name billed by the provider.">
          <Input value={model} disabled={isEdit} onChange={(e) => setModel(e.target.value)} />
        </FormField>
        <FormField label="Input $/Mtok" hint="Cost per 1,000,000 input tokens.">
          <Input
            type="number"
            step="any"
            value={inputPerMtok}
            onChange={(e) => setInputPerMtok(e.target.value)}
          />
        </FormField>
        <FormField label="Output $/Mtok" hint="Cost per 1,000,000 output tokens.">
          <Input
            type="number"
            step="any"
            value={outputPerMtok}
            onChange={(e) => setOutputPerMtok(e.target.value)}
          />
        </FormField>
        <FormField label="Cached input $/Mtok" hint="Optional - defaults to 0.">
          <Input
            type="number"
            step="any"
            value={cachedInputPerMtok}
            onChange={(e) => setCachedInputPerMtok(e.target.value)}
          />
        </FormField>
        <FormField label="Effective from">
          <Input type="date" value={effectiveFrom} onChange={(e) => setEffectiveFrom(e.target.value)} />
        </FormField>
      </div>
    </Dialog>
  );
}
