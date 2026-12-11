-- Correctly pairs composite FK columns in declaration order via pg_constraint's conkey/confkey
-- arrays (information_schema's constraint_column_usage loses this ordinal correspondence and
-- cross-joins composite-key columns).
SELECT
    cns.nspname AS child_schema,
    cl.relname AS child_table,
    array_agg(ca.attname ORDER BY k.ord) AS child_columns,
    pns.nspname AS parent_schema,
    pc.relname AS parent_table,
    array_agg(pa.attname ORDER BY k.ord) AS parent_columns
FROM pg_constraint con
JOIN pg_class cl ON cl.oid = con.conrelid
JOIN pg_namespace cns ON cns.oid = cl.relnamespace
JOIN pg_class pc ON pc.oid = con.confrelid
JOIN pg_namespace pns ON pns.oid = pc.relnamespace
JOIN LATERAL unnest(con.conkey, con.confkey) WITH ORDINALITY AS k(child_attnum, parent_attnum, ord)
    ON true
JOIN pg_attribute ca ON ca.attrelid = con.conrelid AND ca.attnum = k.child_attnum
JOIN pg_attribute pa ON pa.attrelid = con.confrelid AND pa.attnum = k.parent_attnum
WHERE con.contype = 'f'
GROUP BY con.oid, cns.nspname, cl.relname, pns.nspname, pc.relname
ORDER BY cns.nspname, cl.relname;
