export interface NavItem {
  href: string;
  label: string;
  /** The spec that will fill this page in; shown on its placeholder (SPEC-003 R8). */
  spec: string;
  /** Hidden when NEXT_PUBLIC_MCP_ONLY_MODE is set - its backing API routes 404 in that mode too
   * (see apps/api/deps.py's require_not_mcp_only_mode), so there'd be nothing to show anyway. */
  mcpOnly?: boolean;
}

const ALL_NAV_ITEMS: NavItem[] = [
  { href: "/connections", label: "Connections", spec: "SPEC-005", mcpOnly: true },
  { href: "/knowledge-map", label: "Knowledge map", spec: "SPEC-008", mcpOnly: true },
  { href: "/suggestions", label: "Suggestions", spec: "SPEC-011" },
  { href: "/agents", label: "Agents", spec: "SPEC-011" },
  { href: "/mcp-endpoints", label: "MCP Endpoints", spec: "SPEC-016", mcpOnly: true },
  { href: "/models", label: "Models", spec: "SPEC-004", mcpOnly: true },
  { href: "/runs", label: "Runs", spec: "SPEC-007" },
  { href: "/approvals", label: "Approvals", spec: "SPEC-009" },
  { href: "/notifications", label: "Notifications", spec: "SPEC-010" },
  { href: "/costs", label: "Costs", spec: "SPEC-014" },
  { href: "/settings", label: "Settings", spec: "SPEC-004", mcpOnly: true },
];

export const NAV_ITEMS: NavItem[] =
  process.env.NEXT_PUBLIC_MCP_ONLY_MODE === "true"
    ? ALL_NAV_ITEMS.filter((item) => item.mcpOnly)
    : ALL_NAV_ITEMS;
