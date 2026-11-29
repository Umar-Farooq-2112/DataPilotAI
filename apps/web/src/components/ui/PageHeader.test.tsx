import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PageHeader } from "./PageHeader";

describe("PageHeader", () => {
  it("renders a title, description and actions", () => {
    render(
      <PageHeader
        title="Connections"
        description="Manage your databases."
        actions={<button>Add</button>}
      />,
    );
    expect(
      screen.getByRole("heading", { name: "Connections" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Manage your databases.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add" })).toBeInTheDocument();
  });
});
