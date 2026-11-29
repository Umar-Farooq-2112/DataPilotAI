import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { JsonViewer } from "./JsonViewer";

describe("JsonViewer", () => {
  it("renders primitive values and nested keys", () => {
    render(<JsonViewer data={{ name: "Pagila", port: 5432 }} />);
    expect(screen.getByText(/"Pagila"/)).toBeInTheDocument();
    expect(screen.getByText(/5432/)).toBeInTheDocument();
  });

  it("collapses and expands a nested object", () => {
    render(<JsonViewer data={{ nested: { deep: { value: 1 } } }} />);
    // depth < 2 is open by default, so "deep" (depth 2) starts collapsed.
    const toggle = screen.getByRole("button", { name: /deep/ });
    expect(
      screen.queryByText("value:", { exact: false }),
    ).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(screen.getByText("value:", { exact: false })).toBeInTheDocument();
  });

  it("has a copy button", () => {
    render(<JsonViewer data={{ a: 1 }} />);
    expect(screen.getByRole("button", { name: "Copy" })).toBeInTheDocument();
  });
});
