import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Textarea } from "./Textarea";

describe("Textarea", () => {
  it("accepts multi-line text", () => {
    render(<Textarea aria-label="Notes" />);
    const textarea = screen.getByLabelText("Notes");
    fireEvent.change(textarea, { target: { value: "line one\nline two" } });
    expect(textarea).toHaveValue("line one\nline two");
  });
});
