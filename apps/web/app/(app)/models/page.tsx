"use client";

import { useEffect, useState } from "react";

import { ApiError, llm, type ProviderOut } from "@/lib/api-client/llm";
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
    <main className="mx-auto max-w-4xl p-8">
      <PageHeader
        title="Models"
        description="LLM providers and models available to agents, suggestions and MCP tool generation."
        actions={<Button onClick={() => setEditing("new")}>Add model</Button>}
      />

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
    </main>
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
