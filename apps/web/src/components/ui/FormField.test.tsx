import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FormField } from "./FormField";
import { Input } from "./Input";

describe("FormField", () => {
  it("associates the label with the control", () => {
    render(
      <FormField label="Email">
        <Input />
      </FormField>,
    );
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
  });

  it("shows a hint and wires it via aria-describedby", () => {
    render(
      <FormField label="Email" hint="We'll never share it.">
        <Input />
      </FormField>,
    );
    const input = screen.getByLabelText("Email");
    expect(screen.getByText("We'll never share it.")).toBeInTheDocument();
    expect(input.getAttribute("aria-describedby")).toContain("hint");
  });

  it("shows an error, marks the field invalid, and hides the hint", () => {
    render(
      <FormField label="Email" hint="hint text" error="Required">
        <Input />
      </FormField>,
    );
    const input = screen.getByLabelText("Email");
    expect(screen.getByRole("alert")).toHaveTextContent("Required");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(screen.queryByText("hint text")).not.toBeInTheDocument();
  });
});
