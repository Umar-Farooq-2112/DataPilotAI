import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EdgeWhenLabel } from "./WorkflowEdgeLine";

// `EdgeWhenLabel` is the edge label content `WorkflowEdgeLine` renders inside React Flow's
// `EdgeLabelRenderer` portal; that portal only mounts inside a full `<ReactFlow>` tree, so it's
// tested here directly rather than through a hard-to-fake React Flow render.
describe("EdgeWhenLabel (SPEC-016 R14: visible edge delete + discoverable 'when')", () => {
  it("shows a '+ when' affordance when no condition is set, and a visible delete button", () => {
    const onDelete = vi.fn();
    render(<EdgeWhenLabel when={null} onWhenChange={vi.fn()} onDelete={onDelete} />);

    expect(screen.getByText("+ when")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Delete edge"));
    expect(onDelete).toHaveBeenCalled();
  });

  it("shows the existing when expression as the label and commits an edit on Enter", () => {
    const onWhenChange = vi.fn();
    render(<EdgeWhenLabel when="x > 1" onWhenChange={onWhenChange} onDelete={vi.fn()} />);

    expect(screen.getByText("x > 1")).toBeInTheDocument();

    fireEvent.click(screen.getByText("x > 1"));
    const input = screen.getByPlaceholderText("when expr");
    fireEvent.change(input, { target: { value: "y < 2" } });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(onWhenChange).toHaveBeenCalledWith("y < 2");
  });

  it("omits the delete button when the edge can't be deleted (the synthesized trigger edge)", () => {
    render(<EdgeWhenLabel when={null} onWhenChange={vi.fn()} />);
    expect(screen.queryByLabelText("Delete edge")).not.toBeInTheDocument();
  });
});
