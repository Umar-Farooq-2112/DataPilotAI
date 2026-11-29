import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Card, CardDescription, CardHeader, CardTitle } from "./Card";

describe("Card", () => {
  it("renders a title and description inside a card", () => {
    render(
      <Card>
        <CardHeader>
          <CardTitle>Connections</CardTitle>
          <CardDescription>Your database connections.</CardDescription>
        </CardHeader>
      </Card>,
    );
    expect(screen.getByText("Connections")).toBeInTheDocument();
    expect(screen.getByText("Your database connections.")).toBeInTheDocument();
  });
});
