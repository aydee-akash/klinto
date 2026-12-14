from db.migrate import migrate


def test_migrations_apply_and_are_idempotent(db):
    schemas = {r[0] for r in db.execute("select schema_name from information_schema.schemata")}
    assert "truth" in schemas
    assert migrate(db) == []  # second run applies nothing
