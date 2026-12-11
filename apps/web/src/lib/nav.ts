export interface NavItem {
  href: string;
  label: string;
  /** The spec that will fill this page in; shown on its placeholder (SPEC-003 R8). */
  spec: string;
  /** Kept visible when NEXT_PUBLIC_MCP_ONLY_MODE is set; items without it are hidden because their
   * API routes 404 in that mode (apps/api/deps.py's require_not_mcp_only_mode). Runs and
   * Approvals stay on: an MCP write needing approval must be decidable (SPEC-022). */
  mcpOnly?: boolean;
}

const ALL_NAV_ITEMS: NavItem[] = [
  { href: "/connections", label: "Connections", spec: "SPEC-005", mcpOnly: true },
  { href: "/knowledge-map", label: "Knowledge map", spec: "SPEC-008", mcpOnly: true },
  { href: "/suggestions", label: "Suggestions", spec: "SPEC-011" },
  { href: "/agents", label: "Agents", spec: "SPEC-011" },
  { href: "/mcp-endpoints", label: "MCP Endpoints", spec: "SPEC-016", mcpOnly: true },
  { href: "/models", label: "Models", spec: "SPEC-004", mcpOnly: true },
  { href: "/runs", label: "Runs", spec: "SPEC-007", mcpOnly: true },
  { href: "/approvals", label: "Approvals", spec: "SPEC-009", mcpOnly: true },
  { href: "/notifications", label: "Notifications", spec: "SPEC-010" },
  { href: "/costs", label: "Costs", spec: "SPEC-014" },
  { href: "/settings", label: "Settings", spec: "SPEC-004", mcpOnly: true },
];

export const NAV_ITEMS: NavItem[] =
  process.env.NEXT_PUBLIC_MCP_ONLY_MODE === "true"
    ? ALL_NAV_ITEMS.filter((item) => item.mcpOnly)
    : ALL_NAV_ITEMS;
