-- Creates dp_reader (SELECT only) and dp_writer (SELECT, INSERT, UPDATE, DELETE + sequence USAGE; no TRUNCATE, no DDL; SPEC-022 R12)
-- on the current database, and applies them to tables loaded later too (R9).
-- Password placeholders are substituted by tools/seed/common.py before this runs; never logged.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dp_reader') THEN
        CREATE ROLE dp_reader LOGIN PASSWORD '{{reader_password}}';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dp_writer') THEN
        CREATE ROLE dp_writer LOGIN PASSWORD '{{writer_password}}';
    END IF;
END
$$;

-- Some sample dumps (e.g. Pagila) re-grant CREATE on `public` to PUBLIC, which would let
-- dp_writer create tables by inheritance regardless of its own grants below. Revoke it
-- explicitly so "no DDL" holds no matter what the loaded schema script did.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO dp_reader, dp_writer;

GRANT SELECT ON ALL TABLES IN SCHEMA public TO dp_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO dp_reader;

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO dp_writer;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO dp_writer;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO dp_writer;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO dp_writer;
