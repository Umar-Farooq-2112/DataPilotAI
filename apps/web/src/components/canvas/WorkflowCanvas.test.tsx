import { fireEvent, render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";

import type { NodeCatalogEntry } from "@/lib/api-client/nodes";
import type { WorkflowDefinition } from "@/src/lib/workflow/types";

import { WorkflowCanvas } from "./WorkflowCanvas";

// React Flow measures nodes via ResizeObserver, which jsdom doesn't implement.
beforeAll(() => {
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  (globalThis as any).ResizeObserver = ResizeObserverStub;
});

const catalog: NodeCatalogEntry[] = [
  {
    type: "condition",
    kind: "block",
    version: 1,
    category: "flow",
    display_name: "Condition",
    description: "Branches on an expression.",
    side_effects: "none",
    config_schema: { type: "object", properties: { expr: { type: "string" } } },
    output_schema: {},
    example: {},
  },
];

function definition(): WorkflowDefinition {
  return {
    schema_version: 1,
    name: "wf",
    trigger: { type: "manual", config: {} },
    nodes: [{ id: "n1", type: "condition", version: 1, config: { expr: "true" } }],
    edges: [],
  };
}

describe("WorkflowCanvas (SPEC-016 R12: inspector as overlay)", () => {
  it("opens the inspector as an absolutely-positioned overlay over the canvas, not a static column", () => {
    render(
      <WorkflowCanvas
        definition={definition()}
        onChange={vi.fn()}
        catalog={catalog}
        validation={null}
      />,
    );

    expect(screen.queryByTestId("node-inspector")).not.toBeInTheDocument();

    fireEvent.click(screen.getByText("condition (n1)"));

    const inspector = screen.getByTestId("node-inspector");
    expect(inspector).toBeInTheDocument();
    expect(inspector.className).toContain("absolute");
  });

  it("closes the inspector overlay via its Close button", () => {
    render(
      <WorkflowCanvas
        definition={definition()}
        onChange={vi.fn()}
        catalog={catalog}
        validation={null}
      />,
    );

    fireEvent.click(screen.getByText("condition (n1)"));
    expect(screen.getByTestId("node-inspector")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByTestId("node-inspector")).not.toBeInTheDocument();
  });
});

describe("WorkflowCanvas (SPEC-016 R14: execution status overlay and edge delete)", () => {
  it("shows a node's run status as a badge when nodeStatuses is provided", () => {
    render(
      <WorkflowCanvas
        definition={definition()}
        onChange={vi.fn()}
        catalog={catalog}
        validation={null}
        nodeStatuses={new Map([["n1", "failed"]])}
      />,
    );
    expect(screen.getByText("failed")).toBeInTheDocument();
  });

  it("routes a node click to onExecutionNodeClick instead of opening the config inspector when a run is selected", () => {
    const onExecutionNodeClick = vi.fn();
    render(
      <WorkflowCanvas
        definition={definition()}
        onChange={vi.fn()}
        catalog={catalog}
        validation={null}
        nodeStatuses={new Map([["n1", "succeeded"]])}
        onExecutionNodeClick={onExecutionNodeClick}
      />,
    );

    fireEvent.click(screen.getByText("condition (n1)"));
    expect(onExecutionNodeClick).toHaveBeenCalledWith("n1");
    expect(screen.queryByTestId("node-inspector")).not.toBeInTheDocument();
  });

});
