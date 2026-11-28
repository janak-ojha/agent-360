"""Small, transactional upgrade for the original one-tool-per-run schema."""
from sqlalchemy import inspect
from sqlalchemy.schema import CreateTable


def allow_multiple_tool_calls(engine, table):
    constraints = [c for c in inspect(engine).get_unique_constraints(table.name)
                   if c["column_names"] == ["run_id"]]
    if not constraints:
        return
    if engine.dialect.name == "sqlite":
        # SQLite autoindexes cannot be dropped. Rebuild only this table, keeping
        # IDs intact so notes, approvals, and existing checkpoints still match.
        connection = engine.raw_connection()
        try:
            connection.commit()
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute("BEGIN IMMEDIATE")
            # Recheck under the write lock in case another startup upgraded it.
            unique_run = any(row[2] and [col[2] for col in connection.execute(
                'PRAGMA index_info("' + row[1].replace('"', '""') + '")')]
                == ["run_id"] for row in list(connection.execute("PRAGMA index_list(tool_calls)")))
            if unique_run:
                ddl = str(CreateTable(table).compile(engine)).replace(
                    "CREATE TABLE tool_calls", "CREATE TABLE tool_calls_upgrade", 1)
                connection.execute(ddl)
                columns = ", ".join('"' + col.name + '"' for col in table.columns)
                connection.execute(f"INSERT INTO tool_calls_upgrade ({columns}) SELECT {columns} FROM tool_calls")
                connection.execute("DROP TABLE tool_calls")
                connection.execute("ALTER TABLE tool_calls_upgrade RENAME TO tool_calls")
                connection.execute("CREATE INDEX ix_tool_calls_run_id ON tool_calls(run_id)")
                if connection.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Tool-call upgrade failed its foreign-key check")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.close()
    elif engine.dialect.name == "postgresql":
        quote = engine.dialect.identifier_preparer.quote
        with engine.begin() as connection:
            for constraint in constraints:
                connection.exec_driver_sql(f"ALTER TABLE tool_calls DROP CONSTRAINT IF EXISTS {quote(constraint['name'])}")
            connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_tool_calls_run_id ON tool_calls(run_id)")
    else:
        raise RuntimeError("Upgrade of legacy tool-call storage is supported on SQLite and PostgreSQL")
