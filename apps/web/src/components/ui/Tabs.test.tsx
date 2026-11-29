import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Tabs } from "./Tabs";

const items = [
  { value: "a", label: "Tables", content: <p>Tables content</p> },
  { value: "b", label: "Rules", content: <p>Rules content</p> },
];

describe("Tabs", () => {
  it("shows the first tab's content by default", () => {
    render(<Tabs items={items} />);
    expect(screen.getByText("Tables content")).toBeInTheDocument();
  });

  it("switches tabs on click", () => {
    render(<Tabs items={items} />);
    fireEvent.click(screen.getByRole("tab", { name: "Rules" }));
    expect(screen.getByRole("tab", { name: "Rules" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("moves selection with ArrowRight/ArrowLeft", () => {
    render(<Tabs items={items} />);
    const tablist = screen.getByRole("tablist");
    fireEvent.keyDown(tablist, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Rules" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.keyDown(tablist, { key: "ArrowLeft" });
    expect(screen.getByRole("tab", { name: "Tables" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });
});
