import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SettingsIndex } from "./SettingsIndex";

describe("SettingsIndex", () => {
  it("links to all three real settings subpages (SPEC-016 R9, AC8)", () => {
    render(<SettingsIndex />);
    for (const href of [
      "/settings/system",
      "/settings/notifications",
      "/settings/components",
    ]) {
      expect(screen.getByRole("link", { name: new RegExp(href.split("/").pop()!, "i") })).toHaveAttribute(
        "href",
        href,
      );
    }
  });
});
