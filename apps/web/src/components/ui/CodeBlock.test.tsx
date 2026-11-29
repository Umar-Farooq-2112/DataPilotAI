import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CodeBlock } from "./CodeBlock";

describe("CodeBlock", () => {
  it("renders the code text and a copy button", () => {
    render(<CodeBlock code="SELECT 1;" language="sql" />);
    expect(screen.getByText("SELECT 1;")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy" })).toBeInTheDocument();
  });
});
