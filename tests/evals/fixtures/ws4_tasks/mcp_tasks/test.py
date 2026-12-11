import json


files = ["airlines", "adventureworks",  "lahman", "chinook", "pagila", "tpch"]

for file in files:
    with open(f"tests/evals/fixtures/ws4_tasks/mcp_tasks/{file}.json", "w") as f:
        json.dump({}, f, indent=4)