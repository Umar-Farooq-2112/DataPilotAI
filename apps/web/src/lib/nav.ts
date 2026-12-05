export interface NavItem {
  href: string;
  label: string;
  /** The spec that will fill this page in; shown on its placeholder (SPEC-003 R8). */
  spec: string;
}

export const NAV_ITEMS: NavItem[] = [
  { href: "/connections", label: "Connections", spec: "SPEC-005" },
  { href: "/knowledge-map", label: "Knowledge map", spec: "SPEC-008" },
  { href: "/suggestions", label: "Suggestions", spec: "SPEC-011" },
  { href: "/agents", label: "Agents", spec: "SPEC-011" },
  { href: "/mcp-endpoints", label: "MCP Endpoints", spec: "SPEC-016" },
  { href: "/models", label: "Models", spec: "SPEC-004" },
  { href: "/runs", label: "Runs", spec: "SPEC-007" },
  { href: "/approvals", label: "Approvals", spec: "SPEC-009" },
  { href: "/notifications", label: "Notifications", spec: "SPEC-010" },
  { href: "/costs", label: "Costs", spec: "SPEC-014" },
  { href: "/settings", label: "Settings", spec: "SPEC-004" },
];
