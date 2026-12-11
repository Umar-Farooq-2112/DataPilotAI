import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RowDiffCells } from "./RowDiffCells";

function renderRow(row: Parameters<typeof RowDiffCells>[0]["row"]) {
  return render(
    <table>
      <tbody>
        <RowDiffCells row={row} />
      </tbody>
    </table>,
  );
}

describe("RowDiffCells", () => {
  it("renders a deleted row (after = null) as deleted and shows the before values", () => {
    renderRow({ pk: { id: 7 }, before: { id: 7, status: "open" }, after: null, changed_columns: [] });
    expect(screen.getByText("(deleted)")).toBeInTheDocument();
    expect(screen.getByText('status: "open"')).toBeInTheDocument();
  });

  it("still renders an updated row's after values", () => {
    renderRow({
      pk: { id: 1 },
      before: { status: "open" },
      after: { status: "shipped" },
      changed_columns: ["status"],
    });
    expect(screen.getByText('status: "shipped"')).toBeInTheDocument();
    expect(screen.queryByText("(deleted)")).toBeNull();
  });
});
