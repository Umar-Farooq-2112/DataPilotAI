import { describe, expect, it } from "vitest";

import { addNode, updateNodeLabel } from "./mutations";
import type { JsonSchema } from "./schemaForm";
import type { WorkflowDefinition } from "./types";

/** Mirrors exactly what the agent detail page's two sub-tabs do to the shared `definition`
 * object (SPEC-016 R6): the JSON tab serializes it to text and parses edits back; the canvas
 * mutates it directly and re-serializes for the JSON tab to display. Both must agree. */
function serialize(definition: WorkflowDefinition): string {
  return JSON.stringify(definition, null, 2);
}
function parse(text: string): WorkflowDefinition {
  return JSON.parse(text) as WorkflowDefinition;
}

const schema: JsonSchema = {
  type: "object",
  properties: { expr: { type: "string" } },
  required: ["expr"],
};

function baseDefinition(): WorkflowDefinition {
  return {
    schema_version: 1,
    name: "wf",
    trigger: { type: "manual", config: {} },
    nodes: [{ id: "n1", type: "condition", version: 1, config: { expr: "true" } }],
    edges: [],
  };
}

describe("Canvas/JSON parity (R6)", () => {
  it("an edit made via a canvas mutation is reflected when the definition is serialized for the JSON tab", () => {
    const definition = baseDefinition();
    const afterCanvasEdit = addNode(definition, "condition", schema);

    const jsonTabText = serialize(afterCanvasEdit);
    const reparsed = parse(jsonTabText);

    expect(reparsed.nodes).toHaveLength(2);
    expect(reparsed).toEqual(afterCanvasEdit);
  });

  it("an edit made via the JSON tab's text is the same object the canvas would render", () => {
    const definition = baseDefinition();
    const edited = parse(serialize(definition).replace('"true"', '"false"'));

    // The canvas reads `definition.nodes[*].config` directly — no separate copy to go stale.
    expect(edited.nodes[0].config?.expr).toBe("false");
    expect(edited.nodes).toHaveLength(definition.nodes.length);
  });

  it("round-trips a node label change (inspector form) through JSON text and back unchanged", () => {
    const definition = baseDefinition();
    const labeled = updateNodeLabel(definition, "n1", "My condition");

    const roundTripped = parse(serialize(labeled));
    expect(roundTripped.nodes[0].label).toBe("My condition");
    expect(roundTripped).toEqual(labeled);
  });
});
