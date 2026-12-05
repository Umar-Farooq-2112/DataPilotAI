import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FilterPills } from "./FilterPills";

describe("FilterPills", () => {
  it("renders each option's label and count, marking the active one", () => {
    const onChange = vi.fn();
    render(
      <FilterPills
        options={[
          { key: "all", label: "All", count: 12 },
          { key: "live", label: "Live", count: 4 },
        ]}
        value="all"
        onChange={onChange}
      />,
    );
    expect(screen.getByText("All").closest("button")).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Live").closest("button")).toHaveAttribute("aria-selected", "false");
    expect(screen.getByText("12")).toBeInTheDocument();
  });

  it("calls onChange with the clicked option's key", async () => {
    const onChange = vi.fn();
    render(
      <FilterPills
        options={[
          { key: "all", label: "All", count: 12 },
          { key: "live", label: "Live", count: 4 },
        ]}
        value="all"
        onChange={onChange}
      />,
    );
    screen.getByText("Live").closest("button")!.click();
    expect(onChange).toHaveBeenCalledWith("live");
  });
});
