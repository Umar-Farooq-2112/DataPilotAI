"use client";

import { use } from "react";

import { McpEndpointDetail } from "@/src/components/mcp/McpEndpointDetail";

export default function McpEndpointDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  return <McpEndpointDetail id={id} />;
}
