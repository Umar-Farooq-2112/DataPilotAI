import { describe, expect, it } from "vitest";

import type { KnowledgeItemOut } from "@/lib/api-client/knowledge-map";

import { buildKnowledgeMapGraph } from "./toFlow";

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

describe("buildKnowledgeMapGraph", () => {
  const tableMeanings = [
    item({ kind: "table_meaning", subject: "orders", body: { description: "Orders", role: "fact" } }),
    item({ kind: "table_meaning", subject: "customers", body: { description: "Customers", role: "dimension" } }),
    item({ kind: "table_meaning", subject: "payments", body: { description: "Payments", role: "fact" } }),
  ];
  const columnMeanings = [
    item({
      kind: "column_meaning",
      subject: "customers.email",
      body: { description: "Email address", semantic_type: "email", pii: true },
    }),
  ];
  const relationships = [
    item({
      kind: "relationship",
      subject: "orders(customer_id)->customers(id)",
      title: "orders -> customers",
      body: { source: "declared" },
      confidence: 1.0,
    }),
    item({
      kind: "relationship",
      subject: "orders(ship_customer_id)->customers(id)",
      title: "orders -> customers",
      body: { source: "inferred" },
      confidence: 0.87,
    }),
  ];
  const rules = [
    item({
      kind: "rule",
      subject: "orders:not_null:status:abc123",
      title: "orders.status is never null",
      body: { table: "orders", type: "not_null", columns: ["status"], soft: false },
    }),
    item({
      kind: "rule",
      subject: "payments:column_comparison:amount:def456",
      title: "payments.amount matches the order total",
      body: { table: "payments", type: "column_comparison", columns: ["amount"], soft: true },
      evidence: {
        support: 1000,
        violations: 12,
        violation_rate: 0.012,
        sample_violations: [{ payment_id: 7, amount: 150, order_total: 100 }],
      },
    }),
  ];

  it("renders one node per table and one edge per relationship", () => {
    const { nodes, edges } = buildKnowledgeMapGraph({ tableMeanings, columnMeanings, relationships, rules });
    expect(nodes.map((n) => n.id).sort()).toEqual(["customers", "orders", "payments"]);
    expect(edges).toHaveLength(2);
  });

  it("marks declared relationships solid and inferred ones dashed with their confidence", () => {
    const { edges } = buildKnowledgeMapGraph({ tableMeanings, columnMeanings, relationships, rules });
    const declared = edges.find((e) => e.data?.source === "declared");
    const inferred = edges.find((e) => e.data?.source === "inferred");
    expect(declared?.source).toBe("orders");
    expect(declared?.target).toBe("customers");
    expect(inferred?.data?.confidence).toBeCloseTo(0.87);
  });

  it("collects each table's columns (with PII flags) and rules into its detail", () => {
    const { tableDetails } = buildKnowledgeMapGraph({ tableMeanings, columnMeanings, relationships, rules });
    const customers = tableDetails.get("customers");
    expect(customers?.columns).toEqual([
      { name: "email", description: "Email address", semanticType: "email", pii: true },
    ]);
    const orders = tableDetails.get("orders");
    expect(orders?.rules).toEqual([
      {
        title: "orders.status is never null",
        type: "not_null",
        columns: ["status"],
        soft: false,
        confidence: 1,
        support: 0,
        violations: 0,
        violationRate: 0,
        sampleViolations: [],
      },
    ]);
  });

  it("carries a rule's violation evidence - including sample violating rows - into its detail", () => {
    const { tableDetails } = buildKnowledgeMapGraph({ tableMeanings, columnMeanings, relationships, rules });
    const payments = tableDetails.get("payments");
    expect(payments?.rules).toEqual([
      expect.objectContaining({
        support: 1000,
        violations: 12,
        violationRate: 0.012,
        sampleViolations: [{ payment_id: 7, amount: 150, order_total: 100 }],
      }),
    ]);
  });
});
