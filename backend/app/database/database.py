from datetime import date, timedelta
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from app.core.config import settings


engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from app.models.models import Doctor, AvailabilitySlot
    Base.metadata.create_all(bind=engine)
    from app.database.migrations import apply_migrations
    apply_migrations(engine)
    db = SessionLocal()
    try:
        if db.query(Doctor).count() == 0:
            doctors = [
                ("Dr. Ananya Rao", "Cardiology", "MBBS, MD - Cardiology", "12 years", 30),
                ("Dr. Maya Shah", "Dermatology", "MBBS, MD - Dermatology", "9 years", 30),
                ("Dr. Vikram Nair", "General Medicine", "MBBS, MD - Internal Medicine", "15 years", 20),
                ("Dr. Aarav Mehta", "Pediatrics", "MBBS, MD - Pediatrics", "10 years", 30),
                ("Dr. Leena Kapoor", "Orthopedics", "MBBS, MS - Orthopedics", "14 years", 30),
                ("Dr. Ishaan Bose", "Neurology", "MBBS, DM - Neurology", "11 years", 45),
            ]
            for name, specialty, qualification, experience, duration in doctors:
                db.add(Doctor(name=name, specialty=specialty, qualification=qualification,
                              experience=experience, consultation_duration=duration, active=True))
            db.commit()

        from app.services.appointment_service import ensure_schedule_for_date
        start_date = date.today()
        for doctor in db.query(Doctor).filter(Doctor.active.is_(True)).all():
            for offset in range(14):
                day = start_date + timedelta(days=offset)
                if day.weekday() < 6:
                    ensure_schedule_for_date(db, doctor, day)
        db.commit()
    finally:
        db.close()
