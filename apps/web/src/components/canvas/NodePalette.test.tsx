import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { NodeCatalogEntry } from "@/lib/api-client/nodes";

import { NodePalette, PALETTE_DRAG_MIME } from "./NodePalette";

const entries: NodeCatalogEntry[] = [
  {
    type: "db_read",
    kind: "block",
    version: 1,
    category: "data",
    display_name: "Read from database",
    description: "Runs a read-only SQL query.",
    side_effects: "reads_database",
    config_schema: {},
    output_schema: {},
    example: {},
  },
  {
    type: "manual",
    kind: "trigger",
    version: 1,
    category: "trigger",
    display_name: "Manual trigger",
    description: "Started by a person.",
    side_effects: "none",
    config_schema: {},
    output_schema: {},
    example: {},
  },
];

describe("NodePalette", () => {
  it("groups block node types by category and excludes trigger-kind entries (R2, R7)", () => {
    render(<NodePalette entries={entries} />);
    expect(screen.getByText("Read from database")).toBeInTheDocument();
    expect(screen.queryByText("Manual trigger")).not.toBeInTheDocument();
    expect(screen.getByText("data")).toBeInTheDocument();
  });

  it("collapses to a thin strip and expands back (SPEC-016 R12)", () => {
    render(<NodePalette entries={entries} />);
    expect(screen.getByText("Node palette")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("palette-collapse"));
    expect(screen.queryByText("Node palette")).not.toBeInTheDocument();
    expect(screen.queryByText("Read from database")).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId("palette-expand"));
    expect(screen.getByText("Node palette")).toBeInTheDocument();
    expect(screen.getByText("Read from database")).toBeInTheDocument();
  });

  it("puts the node type on the drag event so a drop can add that NodeEntry type", () => {
    render(<NodePalette entries={entries} />);
    const item = screen.getByTestId("palette-item-db_read");

    const data: Record<string, string> = {};
    const dataTransfer = {
      setData: (type: string, value: string) => {
        data[type] = value;
      },
      effectAllowed: "",
    };

    item.dispatchEvent(
      Object.assign(new Event("dragstart", { bubbles: true }), { dataTransfer }),
    );

    expect(data[PALETTE_DRAG_MIME]).toBe("db_read");
  });
});
