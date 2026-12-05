"use client";

import {
  FormField,
  Input,
  Select,
  Textarea,
} from "@/src/components/ui";
import {
  buildFieldSpecs,
  getAtPath,
  setAtPath,
  type FieldSpec,
  type JsonSchema,
  type LeafField,
} from "@/src/lib/workflow/schemaForm";

export interface SchemaFormProps {
  schema: JsonSchema;
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
}

function LeafControl({
  field,
  value,
  onChange,
}: {
  field: LeafField;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  if (field.enumValues) {
    return (
      <Select
        value={value == null ? "" : String(value)}
        onChange={(e) => onChange(e.target.value)}
      >
        {field.nullable && <option value="">(none)</option>}
        {field.enumValues.map((v) => (
          <option key={v} value={v}>
            {v}
          </option>
        ))}
      </Select>
    );
  }
  if (field.type === "boolean") {
    return (
      <input
        type="checkbox"
        checked={Boolean(value)}
        onChange={(e) => onChange(e.target.checked)}
        className="h-4 w-4 accent-primary"
      />
    );
  }
  if (field.type === "number" || field.type === "integer") {
    return (
      <Input
        type="number"
        value={value == null ? "" : String(value)}
        onChange={(e) => {
          const raw = e.target.value;
          if (raw === "") {
            onChange(field.nullable ? null : 0);
            return;
          }
          onChange(field.type === "integer" ? parseInt(raw, 10) : parseFloat(raw));
        }}
      />
    );
  }
  return (
    <Input
      value={value == null ? "" : String(value)}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

/** The minimal schema-to-form renderer (R5): flat and one-level-nested object schemas from
 * string/number/integer/boolean fields (incl. `enum`). The caller is responsible for falling
 * back to raw JSON when `buildFieldSpecs` returns `null` for a schema this can't represent. */
export function SchemaForm({ schema, value, onChange }: SchemaFormProps) {
  const specs = buildFieldSpecs(schema);
  if (!specs) return null;

  function renderLeaf(field: LeafField) {
    const current = getAtPath(value, field.path);
    return (
      <FormField key={field.path.join(".")} label={field.title}>
        <LeafControl
          field={field}
          value={current}
          onChange={(v) => onChange(setAtPath(value, field.path, v))}
        />
      </FormField>
    );
  }

  function renderSpec(spec: FieldSpec) {
    if (spec.kind === "leaf") return renderLeaf(spec);
    return (
      <fieldset key={spec.path.join(".")} className="rounded-md border border-border p-2">
        <legend className="px-1 text-xs font-medium text-muted-foreground">{spec.title}</legend>
        <div className="flex flex-col gap-2">{spec.fields.map(renderLeaf)}</div>
      </fieldset>
    );
  }

  if (specs.length === 0) {
    return <p className="text-xs text-muted-foreground">This node type takes no config.</p>;
  }

  return <div className="flex flex-col gap-3">{specs.map(renderSpec)}</div>;
}

/** Scoped raw-JSON fallback for a single node's `config` (R5) — never the whole definition. */
export function RawConfigFallback({
  value,
  onChange,
}: {
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
}) {
  return (
    <FormField
      label="Config (JSON)"
      hint="This node type's config is too complex for the form renderer; edit it as JSON."
    >
      <Textarea
        defaultValue={JSON.stringify(value, null, 2)}
        className="h-48 font-mono text-xs"
        onBlur={(e) => {
          try {
            onChange(JSON.parse(e.target.value));
          } catch {
            // Invalid JSON mid-edit: leave `value` unchanged, same philosophy as the JSON tab.
          }
        }}
      />
    </FormField>
  );
}
