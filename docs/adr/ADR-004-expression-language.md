---
status: approved
owner: core/workflows
last_reviewed: 2026-11-29
purpose: Record the decision to use a small, hand-written, safe expression grammar instead of JSONPath+CEL.
---
# ADR-004: Expression language for `condition` and parameter paths

**Status:** accepted
**Date:** 2026-11-29
**Decided in:** SPEC-006

## Context
`condition.expr` needs to evaluate a boolean over workflow data; `for_each.items`, `transform.source`,
`decide.input`, `ai_step.inputs` values and template fields need to reference earlier nodes' outputs
by path. Datapilot's guardrails are **code, not prompts**, and must **fail closed**: whatever
evaluates these expressions runs against data read from a customer database (DATA, never
instructions) and is reachable from AI-generated workflow JSON, so it must never be able to execute
arbitrary host code, read arbitrary Python objects, or consume unbounded time/memory. Two options
were on the table: adopt existing tools (JSONPath for paths, CEL — Common Expression Language — for
boolean logic), or write a small grammar and parser ourselves.

## Decision
Build a small, statically analyzable grammar (comparisons, `and`/`or`/`not`, arithmetic, string
concatenation, list membership, and a closed set of seven pure functions) with a hand-written
recursive-descent parser in `core/workflows/expressions.py`. There is no `eval`, no `exec` and no
third-party expression evaluator. Every path segment is resolved by plain dict/list lookups against
a context built by the caller from already-validated node outputs — never by `getattr` on arbitrary
Python objects — so there is nothing resembling a class or a module to reach even for adversarial
input (`__import__`, attribute access on builtins). Hard limits are enforced at parse/evaluate time:
expression length <= 500 characters, AST depth <= 20 (measured on the actual parsed tree, so it also
catches "huge repetition" via long chains, not just literal parenthesis nesting), and an evaluation
step cap of 1,000. A companion static `check()` validates paths against a `Scope` built from the
workflow's tree structure (R6) before anything runs, catching unresolved paths and out-of-scope
fields at validation time, not at run time.

## Consequences
We own the grammar, parser, evaluator, static checker and their test corpus (unit tests plus
Hypothesis fuzzing for crash/limit adherence) instead of relying on an audited third-party library's
security properties. In exchange we get: a grammar sized exactly to what workflows need (no
regex/string-formatting functions, no recursion, no user-defined functions), static scope-checking
that understands Datapilot's tree-shaped workflow graph (ancestors, loop bodies) which a generic
CEL/JSONPath integration would not provide out of the box, and error types (`ExpressionSyntaxError`,
`PathNotFound`, `ExpressionTypeError`) that map directly to the validator's error codes
(`bad_expression`, `unresolved_path`, `scope_violation`). The cost is more code to maintain as the
node catalog grows; if a future spec needs real recursion, user-defined functions or a much larger
grammar, revisit this decision.

## Alternatives considered
- **CEL (Common Expression Language):** a mature, widely used, specifically sandboxed expression
  language (used by Kubernetes admission policies, among others). Rejected for v1: the Python
  ecosystem's CEL implementations are less mature than Go's, pulling one in would be a new
  dependency with its own type system to bridge to our Pydantic models, and we would still need to
  write the path/scope static-analysis layer ourselves on top of it, which is most of this spec's
  actual complexity.
- **JSONPath (for paths) + a small boolean library (for `condition`):** splits one concept (a
  reference into workflow data) across two different syntaxes and two different libraries, each
  with their own escaping/edge-case rules, and still does not give us the scope-aware static check
  this spec needs.
- **A restricted `eval` (e.g. `eval(expr, {"__builtins__": {}}, context)`):** a well-known
  anti-pattern — restricted-builtins `eval` sandboxes in Python have a long history of escapes via
  object introspection (`().__class__.__bases__`, etc.), which directly violates the "fail closed"
  hard rule.
