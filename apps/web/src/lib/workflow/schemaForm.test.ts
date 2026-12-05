import { describe, expect, it } from "vitest";

import { buildFieldSpecs, defaultConfigFor, type JsonSchema } from "./schemaForm";

describe("buildFieldSpecs (R5: minimal schema-to-form renderer)", () => {
  it("builds leaf fields for a flat schema (e.g. ApprovalV1Config)", () => {
    const schema: JsonSchema = {
      type: "object",
      properties: {
        message: { type: "string", title: "Message" },
        timeout: { type: "string", title: "Timeout", default: "7d" },
        on_timeout: { type: "string", enum: ["reject", "expire"], default: "reject" },
      },
      required: ["message"],
    };
    const specs = buildFieldSpecs(schema);
    expect(specs).not.toBeNull();
    expect(specs?.map((s) => s.path.join("."))).toEqual(["message", "timeout", "on_timeout"]);
  });

  it("falls back (returns null) for a root-level discriminated union (e.g. NotifyV1Config)", () => {
    const schema: JsonSchema = {
      oneOf: [{ type: "object" }, { type: "object" }],
      discriminator: { propertyName: "channel" },
    };
    expect(buildFieldSpecs(schema)).toBeNull();
  });

  it("falls back for an array-valued property (e.g. DecideV1Config.questions)", () => {
    const schema: JsonSchema = {
      type: "object",
      properties: {
        input: { type: "string" },
        questions: { type: "array" },
      },
      required: ["input", "questions"],
    };
    expect(buildFieldSpecs(schema)).toBeNull();
  });

  it("falls back for a free-form map property (e.g. DbReadV1Config.params)", () => {
    const schema: JsonSchema = {
      type: "object",
      properties: {
        sql: { type: "string" },
        params: { type: "object", additionalProperties: true },
      },
      required: ["sql"],
    };
    expect(buildFieldSpecs(schema)).toBeNull();
  });

  it("supports one level of object nesting with flat scalar fields", () => {
    const schema: JsonSchema = {
      type: "object",
      properties: {
        budget: {
          type: "object",
          properties: { max_usd_per_run: { type: "number", title: "Max USD" } },
          required: ["max_usd_per_run"],
        },
      },
    };
    const specs = buildFieldSpecs(schema);
    expect(specs).not.toBeNull();
    expect(specs?.[0]).toMatchObject({ kind: "group", path: ["budget"] });
  });
});

describe("defaultConfigFor", () => {
  it("fills schema defaults and benign values for required fields with no default", () => {
    const schema: JsonSchema = {
      type: "object",
      properties: {
        expr: { type: "string" },
        tier: { type: "string", default: "small" },
      },
      required: ["expr"],
    };
    expect(defaultConfigFor(schema)).toEqual({ expr: "", tier: "small" });
  });
});
