import json


files = ["airlines", "adventureworks",  "lahman", "chinook", "pagila", "tpch"]

for file in files:
    new= f"{file}_prompts"


    file = json.loads(open(f"tests/evals/fixtures/ws4_tasks/{file}.json").read())

    tasks = file["tasks"]

    tps = []

    for task in tasks:
        tps.append(task["tool_prompt"])


    print(json.dumps(tps, indent=4))

    with open(f"tests/evals/fixtures/ws4_tasks/{new}.json", "w") as f:
        json.dump(tps, f, indent=4)