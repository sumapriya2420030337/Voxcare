from sqlalchemy import Engine, inspect, text


PATIENT_DETAILS_MIGRATION = "0001_patient_appointment_details"


def apply_migrations(engine: Engine) -> None:
    if engine.dialect.name != "sqlite":
        raise RuntimeError("The configured VoxCare database migration currently supports SQLite only")

    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        if "appointments" not in tables:
            raise RuntimeError("The appointments table must exist before applying VoxCare migrations")

        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version VARCHAR(80) PRIMARY KEY,
                applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        already_applied = connection.execute(
            text("SELECT 1 FROM schema_migrations WHERE version = :version"),
            {"version": PATIENT_DETAILS_MIGRATION},
        ).first()
        columns = {column["name"] for column in inspect(connection).get_columns("appointments")}

        if not already_applied:
            if "patient_name" not in columns:
                connection.execute(text(
                    "ALTER TABLE appointments ADD COLUMN patient_name VARCHAR(120)"
                ))
            if "consultation_reason" not in columns:
                connection.execute(text(
                    "ALTER TABLE appointments ADD COLUMN consultation_reason VARCHAR(500)"
                ))
            connection.execute(
                text("INSERT INTO schema_migrations (version) VALUES (:version)"),
                {"version": PATIENT_DETAILS_MIGRATION},
            )


if __name__ == "__main__":
    from app.database.database import engine

    apply_migrations(engine)
    print(f"Applied database migrations through {PATIENT_DETAILS_MIGRATION}")
