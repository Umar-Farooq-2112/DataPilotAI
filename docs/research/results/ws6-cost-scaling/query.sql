-- Per-database cost/latency/schema-size summary, run against the platform DB
-- (deploy/docker-compose.yml's postgres service) for every successful kb_* analysis run.
SELECT c.name,
       r.id as run_id,
       EXTRACT(EPOCH FROM (r.ended_at - r.started_at)) as duration_s,
       ce.table_count, ce.total_usd, ce.n_calls, ce.tokens_in, ce.tokens_out
FROM runs r
JOIN connections c ON r.input->>'connection_id' = c.id
JOIN LATERAL (
  SELECT count(*) as n_calls, sum(usd) as total_usd, sum(tokens_in) as tokens_in,
         sum(tokens_out) as tokens_out,
         (SELECT jsonb_array_length(snapshot->'tables') FROM schema_snapshots
          WHERE connection_id=c.id ORDER BY taken_at DESC LIMIT 1) as table_count
  FROM cost_entries WHERE run_id=r.id
) ce ON true
WHERE r.kind='analysis' AND r.status='succeeded' AND c.name != 'ecommerce'
ORDER BY ce.table_count ASC;

-- Total column count per database (schema "surface area"), same source snapshot.
SELECT c.name,
       (SELECT jsonb_array_length(snapshot->'tables') FROM schema_snapshots
        WHERE connection_id=c.id ORDER BY taken_at DESC LIMIT 1) as table_count,
       (SELECT sum(jsonb_array_length(t->'columns'))
        FROM schema_snapshots s, jsonb_array_elements(s.snapshot->'tables') t
        WHERE s.connection_id=c.id
          AND s.taken_at = (SELECT max(taken_at) FROM schema_snapshots WHERE connection_id=c.id)
       ) as total_columns
FROM connections c WHERE c.name != 'ecommerce'
ORDER BY total_columns ASC;

-- LLM call breakdown by pipeline stage ("purpose"), for a given run id - used to isolate
-- which stage drives the cost, rather than trusting a single aggregate number.
SELECT purpose, count(*) as n_calls, sum(usd) as usd, sum(tokens_in) as tok_in,
       sum(tokens_out) as tok_out
FROM cost_entries WHERE run_id = :run_id
GROUP BY purpose ORDER BY n_calls DESC;
