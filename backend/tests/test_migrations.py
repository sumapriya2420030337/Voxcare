import sqlite3

from sqlalchemy import create_engine, text

from app.database.migrations import apply_migrations


def test_patient_details_migration_preserves_existing_appointments(tmp_path):
    database_path = tmp_path / "legacy.sqlite"
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("""
            CREATE TABLE appointments (
                id INTEGER PRIMARY KEY,
                caller_phone VARCHAR(20) NOT NULL,
                status VARCHAR(20) NOT NULL
            )
        """)
        connection.execute(
            "INSERT INTO appointments (id, caller_phone, status) VALUES (7, '9876543210', 'Confirmed')"
        )
        connection.commit()
    finally:
        connection.close()

    engine = create_engine(f"sqlite:///{database_path}")
    try:
        apply_migrations(engine)
        apply_migrations(engine)

        with engine.connect() as migrated:
            row = migrated.execute(
                text("SELECT id, caller_phone, status, patient_name, consultation_reason FROM appointments")
            ).one()
            applied = migrated.execute(text("SELECT COUNT(*) FROM schema_migrations")).scalar_one()

        assert row == (7, "9876543210", "Confirmed", None, None)
        assert applied == 1
    finally:
        engine.dispose()
