import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StatusDot } from "./StatusDot";

describe("StatusDot", () => {
  it("renders a visible text label, not color alone", () => {
    render(<StatusDot tone="success" label="Connected" />);
    expect(screen.getByText("Connected")).toBeInTheDocument();
  });
});
