import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { EmptyState } from "./EmptyState";

describe("EmptyState", () => {
  it("renders a title and description", () => {
    render(
      <EmptyState
        title="No connections"
        description="Connect a database to get started."
      />,
    );
    expect(screen.getByText("No connections")).toBeInTheDocument();
    expect(
      screen.getByText("Connect a database to get started."),
    ).toBeInTheDocument();
  });
});
