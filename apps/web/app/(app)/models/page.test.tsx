import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { listProviders, listPrices, putPrices, getRoutes } = vi.hoisted(() => ({
  listProviders: vi.fn(async () => [
    {
      name: "azure-gpt5-mini",
      kind: "azure_openai",
      config: { model: "gpt-5-mini" },
      has_key: true,
      enabled: true,
      last_health: null,
    },
  ]),
  listPrices: vi.fn(async () => [
    {
      provider_kind: "fake",
      model: "fake-model",
      input_per_mtok: 0.1,
      output_per_mtok: 0.2,
      cached_input_per_mtok: 0.05,
      effective_from: "2026-01-01T00:00:00Z",
    },
  ]),
  putPrices: vi.fn(async (body: unknown[]) => body),
  getRoutes: vi.fn(async () => ({
    mid: [{ provider: "azure-gpt5-mini", model: "gpt-5-mini", mode: "generate" }],
  })),
}));

vi.mock("@/lib/api-client/llm", () => ({
  ApiError: class ApiError extends Error {
    code = "error";
  },
  llm: {
    listProviders,
    putProvider: vi.fn(),
    deleteProvider: vi.fn(),
    checkHealth: vi.fn(),
    getRoutes,
    putRoutes: vi.fn(),
    listPrices,
    putPrices,
    test: vi.fn(),
  },
}));

import ModelsPage from "./page";

describe("ModelsPage Prices tab (SPEC-004 R8)", () => {
  it("lists existing prices", async () => {
    render(<ModelsPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Prices" }));

    expect(await screen.findByText("fake-model")).toBeInTheDocument();
    expect(screen.getByText("0.1")).toBeInTheDocument();
  });

  it("adds a price via the dialog and refreshes the list", async () => {
    render(<ModelsPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Prices" }));
    fireEvent.click(await screen.findByRole("button", { name: "Add price" }));

    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Provider kind"), {
      target: { value: "azure_openai" },
    });
    fireEvent.change(within(dialog).getByLabelText("Model"), {
      target: { value: "gpt-5-mini" },
    });
    fireEvent.change(within(dialog).getByLabelText("Input $/Mtok"), {
      target: { value: "1.5" },
    });
    fireEvent.change(within(dialog).getByLabelText("Output $/Mtok"), {
      target: { value: "6" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add price" }));

    await waitFor(() => expect(putPrices).toHaveBeenCalledTimes(1));
    expect(putPrices.mock.calls[0][0]).toMatchObject([
      { provider_kind: "azure_openai", model: "gpt-5-mini", input_per_mtok: 1.5, output_per_mtok: 6 },
    ]);
  });

  it("warns about a configured route with no matching price", async () => {
    render(<ModelsPage />);
    fireEvent.click(await screen.findByRole("tab", { name: "Prices" }));

    expect(
      await screen.findByText(/azure_openai \/ gpt-5-mini.*no price/i),
    ).toBeInTheDocument();
  });
});
