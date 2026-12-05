import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SegmentedProgress } from "./SegmentedProgress";

describe("SegmentedProgress", () => {
  it("renders the filled/total count", () => {
    render(<SegmentedProgress total={4} filled={2} />);
    expect(screen.getByText("2/4")).toBeInTheDocument();
  });

  it("renders nothing for a zero total", () => {
    const { container } = render(<SegmentedProgress total={0} filled={0} />);
    expect(container).toBeEmptyDOMElement();
  });
});
