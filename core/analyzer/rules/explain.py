"""The one model call a rule ever gets (SPEC-008 R7): a one-sentence plain-English explanation of
an already-mined, already-checked `MinedRule`. The model never decides what the rule is or whether
it holds - only `core/analyzer/rules/miners.py`'s deterministic code does that; this module just
asks the `small` tier to phrase it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.analyzer.rules.models import MinedRule

PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "kb_rule_explanation.v1.md"
RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"explanation": {"type": "string"}},
    "required": ["explanation"],
}


def build_explanation_payload(rule: MinedRule) -> dict[str, Any]:
    return {
        "type": rule.type,
        "table": rule.table,
        "columns": rule.columns,
        "params": rule.params,
        "soft": rule.soft,
        "support": rule.evidence.support,
        "violations": rule.evidence.violations,
    }


async def explain_rule(llm: Any, rule: MinedRule) -> MinedRule:
    prompt_template = PROMPT_PATH.read_text(encoding="utf-8")
    payload = build_explanation_payload(rule)
    prompt = prompt_template.replace(
        "{data}", json.dumps(payload, default=str, separators=(",", ":"))
    )
    result = await llm.generate(
        "small",
        prompt=prompt,
        response_schema=RESPONSE_SCHEMA,
        max_output_tokens=128,
        purpose="analyzer.rules",
    )
    explanation = result["output"]["explanation"]
    return rule.model_copy(update={"explanation": explanation})


__all__ = ["PROMPT_PATH", "RESPONSE_SCHEMA", "build_explanation_payload", "explain_rule"]
