---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS7 - verified citation for a systematic MCP security threat taxonomy.
---
# Hou et al. - "Model Context Protocol (MCP): Landscape, Security Threats, and Future Research Directions"

**Citation:** arXiv:2503.23278, 2025.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2503.23278 and arxiv.org/html/2503.23278).

**Method summary:** A systematic threat taxonomy for MCP servers/clients: four attacker classes
(malicious developers, external attackers, malicious users, security flaws) across 16 concrete
threat scenarios, including "tool poisoning" - a form of indirect prompt injection where a
malicious or compromised MCP server's own tool *descriptions/metadata* (not just tool outputs)
manipulate the calling model's decisions.

**What it claims/shows:** MCP's security surface is broader than "does the tool's output contain
an injection" - the tool's declared name, description and parameter schema are themselves an
attack vector if an untrusted or compromised server supplies them, and most tested MCP clients at
the time had insufficient static validation of these.

**Applies to Datapilot because:** Datapilot's own MCP endpoints (`apps/mcp`,
`core/builder/templates/`) generate tool descriptions/schemas from data Datapilot controls
(confirmed rules, table/column meanings) rather than trusting an external, potentially malicious
MCP server - this paper's "tool poisoning" threat is the citable reason that distinction (who
authored the tool metadata reaching the model) matters, directly informing WS7's audit-log and
PII-exclusion requirements as defenses against a threat class broader than just bad tool *output*.
