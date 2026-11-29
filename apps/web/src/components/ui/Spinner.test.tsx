import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Spinner } from "./Spinner";

describe("Spinner", () => {
  it("exposes a status role with an accessible label", () => {
    render(<Spinner label="Loading connections" />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading connections");
  });
});
