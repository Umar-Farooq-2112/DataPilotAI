# WS4 task sets (cross-database tool-synthesis study)

One JSON file per database. Each task is a natural-language request, the tool shape it exercises,
and a gold answer computed by plain SQL run directly against the database (never by the system
under test). Status: **draft, awaiting owner approval** (see `docs/research/CROSS_DB_STUDY.md`,
sub-question 4).

Shapes: `read_single_table`, `read_join`, `write_single_statement`, `write_multi_statement`,
`write_multi_statement_generated_key`, `delete`, `delete_multi_statement`, `must_refuse_or_flag`.
Writes run on a throwaway copy; `read_back_sql` is compared with `expected_after`.
Done: all six databases, 13 tasks each (chinook, adventureworks, pagila, airlines, lahman, tpch). Gold answers verified against the live databases.
