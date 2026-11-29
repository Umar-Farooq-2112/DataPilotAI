import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Table } from "./Table";

interface Row {
  id: string;
  name: string;
}

const columns = [
  { key: "name", header: "Name", render: (row: Row) => row.name },
];

describe("Table", () => {
  it("renders rows", () => {
    render(
      <Table
        columns={columns}
        rows={[{ id: "1", name: "Pagila" }]}
        rowKey={(r) => r.id}
      />,
    );
    expect(screen.getByText("Pagila")).toBeInTheDocument();
  });

  it("shows the empty message when there are no rows", () => {
    render(
      <Table
        columns={columns}
        rows={[]}
        rowKey={(r) => r.id}
        emptyMessage="No connections yet."
      />,
    );
    expect(screen.getByText("No connections yet.")).toBeInTheDocument();
  });

  it("shows skeleton rows while loading", () => {
    const { container } = render(
      <Table columns={columns} rows={[]} rowKey={(r) => r.id} isLoading />,
    );
    expect(container.querySelectorAll("tbody tr")).toHaveLength(3);
  });
});
