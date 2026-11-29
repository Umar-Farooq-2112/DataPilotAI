import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Tooltip } from "./Tooltip";

describe("Tooltip", () => {
  it("shows the label on focus and is wired via aria-describedby", () => {
    render(
      <Tooltip label="Opens in a new tab">
        <button>Docs</button>
      </Tooltip>,
    );
    const trigger = screen.getByRole("button", { name: "Docs" });
    const describedBy = trigger.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();

    fireEvent.focus(trigger);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Opens in a new tab");
    expect(screen.getByRole("tooltip").id).toBe(describedBy);
  });
});
