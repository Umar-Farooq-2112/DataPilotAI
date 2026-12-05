/** A minimal JSON-Schema-to-form model for node config schemas (SPEC-016 R5).
 *
 * Handles flat and one-level-nested object schemas built from string/number/integer/boolean
 * fields (with `enum` support) and `anyOf: [T, null]` optionality — the shape of most of today's
 * node configs. Anything else (arrays, free-form maps/`additionalProperties` schemas, `oneOf`/
 * `discriminator` unions, more than one level of nesting) is reported as unsupported so the
 * caller can fall back to a raw JSON textarea for that node's config, per R5.
 */

export interface JsonSchema {
  type?: string | string[];
  properties?: Record<string, JsonSchema>;
  required?: string[];
  enum?: unknown[];
  anyOf?: JsonSchema[];
  oneOf?: JsonSchema[];
  discriminator?: unknown;
  $ref?: string;
  default?: unknown;
  additionalProperties?: boolean | JsonSchema;
  title?: string;
  $defs?: Record<string, JsonSchema>;
}

export type LeafType = "string" | "number" | "integer" | "boolean";

export interface LeafField {
  kind: "leaf";
  path: string[];
  title: string;
  type: LeafType;
  enumValues?: string[];
  nullable: boolean;
  default?: unknown;
}

export interface GroupField {
  kind: "group";
  path: string[];
  title: string;
  fields: LeafField[];
}

export type FieldSpec = LeafField | GroupField;

function resolveRef(schema: JsonSchema, defs: Record<string, JsonSchema>): JsonSchema {
  if (!schema.$ref) return schema;
  const key = schema.$ref.replace(/^#\/\$defs\//, "");
  return defs[key] ?? schema;
}

/** Unwraps `anyOf: [T, {type: "null"}]` (the common "optional field" shape) to `T`. */
function unwrapNullable(schema: JsonSchema, defs: Record<string, JsonSchema>): {
  schema: JsonSchema;
  nullable: boolean;
} {
  const resolved = resolveRef(schema, defs);
  if (resolved.anyOf && resolved.anyOf.length === 2) {
    const nullBranch = resolved.anyOf.find((b) => b.type === "null");
    const other = resolved.anyOf.find((b) => b.type !== "null");
    if (nullBranch && other) {
      return { schema: resolveRef(other, defs), nullable: true };
    }
  }
  return { schema: resolved, nullable: false };
}

function leafFromSchema(
  path: string[],
  key: string,
  raw: JsonSchema,
  defs: Record<string, JsonSchema>,
): LeafField | null {
  const { schema, nullable } = unwrapNullable(raw, defs);
  if (schema.oneOf || schema.discriminator) return null;
  const type = Array.isArray(schema.type) ? schema.type[0] : schema.type;
  if (type !== "string" && type !== "number" && type !== "integer" && type !== "boolean") {
    return null;
  }
  return {
    kind: "leaf",
    path: [...path, key],
    title: schema.title ?? key,
    type,
    enumValues: schema.enum?.map((v) => String(v)),
    nullable,
    default: schema.default,
  };
}

/** Builds the form field list for a node's config schema, or `null` if the schema is too
 * complex for this renderer (caller should fall back to raw JSON). */
export function buildFieldSpecs(rootSchema: JsonSchema): FieldSpec[] | null {
  const defs = rootSchema.$defs ?? {};
  if (rootSchema.oneOf || rootSchema.anyOf || rootSchema.discriminator) return null;
  const type = Array.isArray(rootSchema.type) ? rootSchema.type[0] : rootSchema.type;
  if (type && type !== "object") return null;
  const properties = rootSchema.properties ?? {};

  const specs: FieldSpec[] = [];
  for (const [key, rawProp] of Object.entries(properties)) {
    const { schema: prop } = unwrapNullable(rawProp, defs);
    const propType = Array.isArray(prop.type) ? prop.type[0] : prop.type;

    if (propType === "object" && !prop.additionalProperties) {
      // One level of nesting only: the nested object's own properties must all be leaves.
      const nestedProps = prop.properties ?? {};
      const nestedFields: LeafField[] = [];
      for (const [nestedKey, nestedRaw] of Object.entries(nestedProps)) {
        const leaf = leafFromSchema([key], nestedKey, nestedRaw, defs);
        if (!leaf) return null;
        nestedFields.push(leaf);
      }
      if (Object.keys(nestedProps).length === 0 && prop.additionalProperties !== false) {
        // Opaque free-form object (no fixed properties) — unsupported.
        return null;
      }
      specs.push({ kind: "group", path: [key], title: prop.title ?? key, fields: nestedFields });
      continue;
    }

    const leaf = leafFromSchema([], key, rawProp, defs);
    if (!leaf) return null;
    specs.push(leaf);
  }
  return specs;
}

export function getAtPath(obj: Record<string, unknown>, path: string[]): unknown {
  let cur: unknown = obj;
  for (const segment of path) {
    if (typeof cur !== "object" || cur === null) return undefined;
    cur = (cur as Record<string, unknown>)[segment];
  }
  return cur;
}

export function setAtPath(
  obj: Record<string, unknown>,
  path: string[],
  value: unknown,
): Record<string, unknown> {
  if (path.length === 0) return obj;
  const [head, ...rest] = path;
  if (rest.length === 0) {
    return { ...obj, [head]: value };
  }
  const nested = (obj[head] as Record<string, unknown> | undefined) ?? {};
  return { ...obj, [head]: setAtPath(nested, rest, value) };
}

/** A best-effort default `config` for a freshly dropped node: `default`s from the schema where
 * present, otherwise a benign empty value per leaf type, so the form renders without crashing. */
export function defaultConfigFor(rootSchema: JsonSchema): Record<string, unknown> {
  const specs = buildFieldSpecs(rootSchema);
  const config: Record<string, unknown> = {};
  if (!specs) return config;
  const required = new Set(rootSchema.required ?? []);
  for (const spec of specs) {
    if (spec.kind === "leaf") {
      if (spec.default !== undefined) {
        config[spec.path[0]] = spec.default;
      } else if (required.has(spec.path[0])) {
        config[spec.path[0]] =
          spec.type === "boolean" ? false : spec.type === "string" ? "" : 0;
      }
    }
  }
  return config;
}
