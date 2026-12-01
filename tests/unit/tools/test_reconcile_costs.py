"""SPEC-014 R8/AC13: the CSV-parsing piece of `tools/reconcile_costs.py` -- the part that needs no
database. The ledger-vs-CSV comparison itself is covered by an integration test (needs a real
`cost_entries`/`model_prices` table; see tests/integration)."""

from pathlib import Path

from tools.reconcile_costs import load_csv_totals


def test_load_csv_totals_sums_across_days(tmp_path: Path) -> None:
    csv_path = tmp_path / "export.csv"
    csv_path.write_text(
        "date,model,input_tokens,output_tokens\n"
        "2026-11-01,gpt-5,1000,200\n"
        "2026-11-02,gpt-5,500,100\n"
        "2026-11-01,claude-5,2000,400\n",
        encoding="utf-8",
    )
    totals = load_csv_totals(str(csv_path))
    assert totals["gpt-5"].input_tokens == 1500
    assert totals["gpt-5"].output_tokens == 300
    assert totals["claude-5"].input_tokens == 2000


def test_load_csv_totals_empty_file(tmp_path: Path) -> None:
    csv_path = tmp_path / "export.csv"
    csv_path.write_text("date,model,input_tokens,output_tokens\n", encoding="utf-8")
    assert load_csv_totals(str(csv_path)) == {}
