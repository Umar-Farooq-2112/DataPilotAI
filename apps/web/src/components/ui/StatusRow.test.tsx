import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StatusRow } from "./StatusRow";

describe("StatusRow", () => {
  it("renders the label and the trailing status word", () => {
    render(<StatusRow tone="done" label="Data collection" trailing="Done" />);
    expect(screen.getByText("Data collection")).toBeInTheDocument();
    expect(screen.getByText("Done")).toBeInTheDocument();
  });
});
