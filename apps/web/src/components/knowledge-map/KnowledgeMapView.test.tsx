import { fireEvent, render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it } from "vitest";

import type { KnowledgeItemOut } from "@/lib/api-client/knowledge-map";

import { KnowledgeMapView } from "./KnowledgeMapView";

// React Flow measures nodes via ResizeObserver, which jsdom doesn't implement.
beforeAll(() => {
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  (globalThis as any).ResizeObserver = ResizeObserverStub;
});

function item(partial: Partial<KnowledgeItemOut> & Pick<KnowledgeItemOut, "kind" | "subject">): KnowledgeItemOut {
  return {
    id: `ki_${partial.subject}`,
    connection_id: "conn_1",
    snapshot_id: "snap_1",
    title: partial.subject,
    body: {},
    evidence: {},
    confidence: 1,
    status: "suggested",
    edited_by_user: false,
    decided_by: null,
    decided_at: null,
    ...partial,
  };
}

describe("KnowledgeMapView", () => {
  const tableMeanings = [
    item({ kind: "table_meaning", subject: "orders", body: { description: "Orders", role: "fact" } }),
  ];
  const columnMeanings = [
    item({
      kind: "column_meaning",
      subject: "orders.status",
      body: { description: "Order status", semantic_type: "status", pii: false },
    }),
  ];

  it("renders a node for every table (R8, AC7)", () => {
    render(
      <KnowledgeMapView
        tableMeanings={tableMeanings}
        columnMeanings={columnMeanings}
        relationships={[]}
        rules={[]}
      />,
    );
    expect(screen.getByTestId("table-node-orders")).toBeInTheDocument();
  });

  it("opens the table's detail panel on click (R8)", () => {
    render(
      <KnowledgeMapView
        tableMeanings={tableMeanings}
        columnMeanings={columnMeanings}
        relationships={[]}
        rules={[]}
      />,
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("table-node-orders"));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toBeInTheDocument();
    expect(screen.getAllByText("status")).toHaveLength(2);
  });
});
