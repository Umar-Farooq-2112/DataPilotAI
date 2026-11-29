import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Skeleton } from "./Skeleton";

describe("Skeleton", () => {
  it("renders a hidden placeholder block", () => {
    const { container } = render(<Skeleton className="h-4 w-full" />);
    const element = container.firstChild as HTMLElement;
    expect(element).toHaveAttribute("aria-hidden", "true");
  });
});
