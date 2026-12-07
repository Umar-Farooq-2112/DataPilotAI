"""The dev/test database registry (SPEC-020 R3, plan section 3).

Dev databases are used to tune; test databases are touched once per reported variant and
never used to pick a threshold. `tpch` and a BIRD/Spider subset are listed but marked
`available=False` until a follow-up workstream converts them to Postgres - keeping them in the
registry (rather than leaving them out) documents the plan's own intent without pretending
they're ready.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

DatabaseSplit = Literal["dev", "test"]


class DatabaseSpec(BaseModel):
    name: str
    split: DatabaseSplit
    available: bool = True
    note: str = ""


AVAILABLE_DATABASES: list[DatabaseSpec] = [
    DatabaseSpec(
        name="datapilot_store_small",
        split="dev",
        note="tools/datapilot_store/generate.py --scale small, self-generated ground truth",
    ),
    DatabaseSpec(name="pagila", split="dev", note="tools/seed/load.py::load_pagila"),
    DatabaseSpec(name="chinook", split="test", note="tools/seed/load.py::load_chinook"),
    DatabaseSpec(name="airlines", split="test", note="tools/seed/load.py::load_airlines"),
    DatabaseSpec(
        name="tpch",
        split="test",
        available=False,
        note="not yet converted to Postgres (RESEARCH_PLAN.md WS0 open question)",
    ),
    DatabaseSpec(
        name="bird_spider_subset",
        split="test",
        available=False,
        note="BIRD/Spider conversion to Postgres not yet done; conversion cost not yet assessed",
    ),
]

_BY_NAME = {db.name: db for db in AVAILABLE_DATABASES}


def get_database(name: str) -> DatabaseSpec:
    try:
        return _BY_NAME[name]
    except KeyError:
        raise KeyError(f"unknown database {name!r}; known: {sorted(_BY_NAME)}") from None


__all__ = ["DatabaseSpec", "DatabaseSplit", "AVAILABLE_DATABASES", "get_database"]
