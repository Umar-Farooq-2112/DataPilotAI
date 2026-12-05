import { describe, expect, it } from "vitest";

import { addEdge, addNode, deleteNode } from "./mutations";
import type { JsonSchema } from "./schemaForm";
import type { WorkflowDefinition } from "./types";

function baseDefinition(): WorkflowDefinition {
  return {
    schema_version: 1,
    name: "test workflow",
    trigger: { type: "manual", config: {} },
    nodes: [
      { id: "db_read_1", type: "db_read", version: 1, config: { sql: "select 1" } },
      { id: "notify_1", type: "notify", version: 1, config: { channel: "in_app" } },
    ],
    edges: [{ from: "db_read_1", to: "notify_1", when: null }],
  };
}

const conditionSchema: JsonSchema = {
  type: "object",
  properties: { expr: { type: "string", title: "Expr" } },
  required: ["expr"],
};

describe("addNode (R2: palette drag-to-add)", () => {
  it("appends a NodeEntry with a unique id matching the schema's id pattern and a default config", () => {
    const def = baseDefinition();
    const next = addNode(def, "condition", conditionSchema);

    expect(next.nodes).toHaveLength(3);
    const added = next.nodes[2];
    expect(added.type).toBe("condition");
    expect(added.id).toMatch(/^[a-z][a-z0-9_]{0,39}$/);
    expect(added.config).toEqual({ expr: "" });
    // No edges are added for a freshly dropped node.
    expect(next.edges).toEqual(def.edges);
  });

  it("generates a distinct id when one of that type already exists", () => {
    const def = addNode(baseDefinition(), "condition", conditionSchema);
    const again = addNode(def, "condition", conditionSchema);
    const ids = again.nodes.filter((n) => n.type === "condition").map((n) => n.id);
    expect(new Set(ids).size).toBe(2);
  });

  it("does not mutate the original definition (immutable)", () => {
    const def = baseDefinition();
    const originalNodeCount = def.nodes.length;
    addNode(def, "condition", conditionSchema);
    expect(def.nodes).toHaveLength(originalNodeCount);
  });
});

describe("addEdge (R4: edge creation)", () => {
  it("adds an EdgeEntry between two existing nodes", () => {
    const def = addNode(baseDefinition(), "condition", conditionSchema);
    const newNodeId = def.nodes[2].id;
    const next = addEdge(def, "notify_1", newNodeId);

    expect(next.edges).toHaveLength(2);
    expect(next.edges).toContainEqual({ from: "notify_1", to: newNodeId, when: null });
  });

  it("is a no-op from the synthesized trigger node id (not a real edge source)", () => {
    const def = baseDefinition();
    const next = addEdge(def, "__trigger__", "db_read_1");
    expect(next).toBe(def);
  });

  it("does not duplicate an edge that already exists", () => {
    const def = baseDefinition();
    const next = addEdge(def, "db_read_1", "notify_1");
    expect(next.edges).toHaveLength(1);
  });
});

describe("deleteNode (R4: deletion cascades to edges)", () => {
  it("removes the node and every edge incident to it", () => {
    const def = baseDefinition();
    const next = deleteNode(def, "notify_1");

    expect(next.nodes.map((n) => n.id)).toEqual(["db_read_1"]);
    expect(next.edges).toEqual([]);
  });

  it("leaves unrelated nodes and edges untouched", () => {
    const def = addEdge(addNode(baseDefinition(), "condition", conditionSchema), "notify_1", "condition_1");
    const next = deleteNode(def, "db_read_1");

    expect(next.nodes.map((n) => n.id)).toEqual(["notify_1", "condition_1"]);
    // The edge from db_read_1 is gone; the edge into the new condition node survives.
    expect(next.edges).toEqual([{ from: "notify_1", to: "condition_1", when: null }]);
  });
});
