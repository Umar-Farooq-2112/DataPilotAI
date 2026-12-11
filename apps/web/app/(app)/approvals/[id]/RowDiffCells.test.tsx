import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RowDiffCells } from "./RowDiffCells";

function renderRow(row: Parameters<typeof RowDiffCells>[0]["row"], generatedKeys?: string[]) {
  return render(
    <table>
      <tbody>
        <RowDiffCells row={row} generatedKeys={generatedKeys} />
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

  it("labels a database-generated insert key 'assigned when applied'", () => {
    renderRow({ pk: { id: 5 }, before: null, after: { id: 5, qty: 2 }, changed_columns: [] }, ["id"]);
    expect(screen.getAllByText(/assigned when applied/)).toHaveLength(2);
    expect(screen.queryByText("id: 5")).toBeNull();
    expect(screen.getByText("qty: 2")).toBeInTheDocument();
  });

  it("shows the value when the insert names the key itself", () => {
    renderRow({ pk: { id: 5 }, before: null, after: { id: 5 }, changed_columns: [] }, []);
    expect(screen.getByText("id: 5")).toBeInTheDocument();
    expect(screen.queryByText(/assigned when applied/)).toBeNull();
  });

  it("leaves an update row unchanged", () => {
    renderRow({ pk: { id: 1 }, before: { status: "a" }, after: { status: "b" }, changed_columns: ["status"] });
    expect(screen.queryByText(/assigned when applied/)).toBeNull();
  });
});
