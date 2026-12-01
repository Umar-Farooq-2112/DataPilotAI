"""The `Template` protocol (R3): one template file per `core/builder/templates/*.py` entry,
applied against a `KnowledgeMap`, scored with `core/builder/ranking.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from core.analyzer.queries import QueryExecutor
from core.builder.knowledge_map import KnowledgeMap

TemplateKind = Literal["agent", "mcp_tool", "workflow"]


@dataclass(frozen=True)
class Match:
    """One place a template applies (R3): the main table plus whatever else `generate`/`evidence`
    need, gathered by `applies()`."""

    table: str
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ScoreParts:
    """`score = impact * confidence * feasibility` (R4), each already clamped to `[0, 1]`."""

    impact: float
    confidence: float
    feasibility: float

    @property
    def total(self) -> float:
        return round(self.impact * self.confidence * self.feasibility, 3)


class Template(Protocol):
    """A v1 suggestion template (R3). `applies`/`generate`/`score` are pure; `evidence` is the one
    method allowed to run bounded aggregate queries, through the injected `QueryExecutor` (always
    `ctx.db` in production, never `core.db_gateway`/`core.connectors` directly)."""

    id: str
    kind: TemplateKind
    priority: int  # tie-break for R4's "ties break by template priority" (higher wins)

    def applies(self, km: KnowledgeMap) -> list[Match]: ...

    async def evidence(self, match: Match, executor: QueryExecutor) -> dict[str, Any]: ...

    def generate(self, match: Match, evidence: dict[str, Any]) -> dict[str, Any]: ...

    def score(self, match: Match, evidence: dict[str, Any], km: KnowledgeMap) -> ScoreParts: ...


__all__ = ["Match", "ScoreParts", "Template", "TemplateKind"]
