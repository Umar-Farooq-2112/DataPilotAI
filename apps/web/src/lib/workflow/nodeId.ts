/** Generates a unique node id matching workflow.schema.json's NodeEntry id pattern
 * (`^[a-z][a-z0-9_]{0,39}$`), e.g. `db_read_2` (SPEC-016 R2). */
export function generateNodeId(type: string, existingIds: Iterable<string>): string {
  const existing = new Set(existingIds);
  let base = type.toLowerCase().replace(/[^a-z0-9_]/g, "_");
  if (!/^[a-z]/.test(base)) base = `n_${base}`;
  base = base.slice(0, 35) || "node";
  let n = 1;
  let id = `${base}_${n}`;
  while (existing.has(id)) {
    n += 1;
    id = `${base}_${n}`;
  }
  return id.slice(0, 40);
}
