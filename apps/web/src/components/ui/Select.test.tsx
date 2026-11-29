import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Select } from "./Select";

describe("Select", () => {
  it("renders options and reports the selected value", () => {
    render(
      <Select aria-label="Fruit" defaultValue="apple">
        <option value="apple">Apple</option>
        <option value="pear">Pear</option>
      </Select>,
    );
    const select = screen.getByLabelText("Fruit");
    expect(select).toHaveValue("apple");
    fireEvent.change(select, { target: { value: "pear" } });
    expect(select).toHaveValue("pear");
  });
});
