"""The Postgres `Connector` implementation (SPEC-005): network safety, pooling, introspection,
the read path and the connection test checks. `psycopg` is imported only inside this package
(and `core/common/db.py`, for the platform database), never elsewhere (`.importlinter`)."""
