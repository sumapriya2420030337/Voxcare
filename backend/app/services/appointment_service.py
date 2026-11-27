from datetime import date, datetime, time, timedelta
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError, OperationalError
from app.models.models import Appointment, AvailabilitySlot, ActivityLog, Doctor
from app.schemas.schemas import normalize_phone


BUSINESS_HOURS = ((time(9), time(12)), (time(14), time(17)))


class AppointmentError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def ensure_schedule_for_date(db: Session, doctor: Doctor, day: date) -> None:
    if day < date.today():
        return

    slots = db.query(AvailabilitySlot).filter(
        AvailabilitySlot.doctor_id == doctor.id,
        AvailabilitySlot.appointment_date == day,
    ).all()
    existing = {slot.start_time: slot for slot in slots}
    expected: set[time] = set()
    duration = timedelta(minutes=doctor.consultation_duration)
    for window_start, window_end in BUSINESS_HOURS:
        start = datetime.combine(day, window_start)
        end = datetime.combine(day, window_end)
        while start + duration <= end:
            slot_start = start.time()
            slot_end = (start + duration).time()
            expected.add(slot_start)
            slot = existing.get(slot_start)
            if slot is None:
                slot = AvailabilitySlot(
                    doctor_id=doctor.id,
                    appointment_date=day,
                    start_time=slot_start,
                    end_time=slot_end,
                    status="available",
                )
                db.add(slot)
            else:
                slot.end_time = slot_end
                slot.status = "booked" if has_confirmed_overlap(
                    db, doctor.id, day, slot_start, slot_end
                ) else "available"
            start += duration

    for slot in slots:
        if slot.start_time not in expected:
            if has_confirmed_overlap(db, doctor.id, day, slot.start_time, slot.end_time):
                slot.status = "booked"
            else:
                db.delete(slot)
    db.flush()


def has_confirmed_overlap(db: Session, doctor_id: int, day: date, start: time, end: time) -> bool:
    return db.query(Appointment.id).filter(
        Appointment.doctor_id == doctor_id,
        Appointment.appointment_date == day,
        Appointment.status == "Confirmed",
        Appointment.start_time < end,
        Appointment.end_time > start,
    ).first() is not None


def availability(db: Session, doctor_name: str | None = None, specialty: str | None = None,
                 appointment_date: date | None = None, include_booked: bool = True) -> list[dict]:
    today = date.today()
    doctors_query = db.query(Doctor).filter(Doctor.active.is_(True))
    if doctor_name:
        doctors_query = doctors_query.filter(Doctor.name.ilike(f"%{doctor_name}%"))
    if specialty:
        doctors_query = doctors_query.filter(Doctor.specialty.ilike(f"%{specialty}%"))
    doctors = doctors_query.order_by(Doctor.name).all()

    days = [appointment_date] if appointment_date else [
        today + timedelta(days=offset) for offset in range(14)
    ]
    for doctor in doctors:
        for day in days:
            if day is not None and day.weekday() < 6:
                ensure_schedule_for_date(db, doctor, day)
    db.commit()

    query = db.query(AvailabilitySlot).join(Doctor).filter(
        Doctor.active.is_(True),
    )
    if doctor_name:
        query = query.filter(Doctor.name.ilike(f"%{doctor_name}%"))
    if specialty:
        query = query.filter(Doctor.specialty.ilike(f"%{specialty}%"))
    if appointment_date:
        query = query.filter(AvailabilitySlot.appointment_date == appointment_date)
    else:
        query = query.filter(AvailabilitySlot.appointment_date >= today)
    query = query.order_by(AvailabilitySlot.appointment_date, AvailabilitySlot.start_time)
    result = []
    now = datetime.now()
    for slot in query.all():
        if datetime.combine(slot.appointment_date, slot.start_time) <= now:
            continue
        is_booked = has_confirmed_overlap(
            db, slot.doctor_id, slot.appointment_date, slot.start_time, slot.end_time
        )
        if is_booked and not include_booked:
            continue
        result.append({
            "slot_id": slot.id,
            "doctor_id": slot.doctor.id,
            "doctor_name": slot.doctor.name,
            "specialty": slot.doctor.specialty,
            "consultation_duration": slot.doctor.consultation_duration,
            "appointment_date": slot.appointment_date.isoformat(),
            "start_time": slot.start_time.strftime("%H:%M"),
            "end_time": slot.end_time.strftime("%H:%M"),
            "status": "booked" if is_booked else "available",
        })
    return result


def _validate_booking_details(
    db: Session,
    doctor_id: int,
    appointment_date: date,
    start_time: time,
    caller_phone: str,
    patient_name: str,
    consultation_reason: str,
    slot_id: int | None,
) -> tuple[Doctor, AvailabilitySlot, str, str, str]:
    try:
        phone = normalize_phone(caller_phone)
    except ValueError as exc:
        raise AppointmentError("invalid_phone", str(exc)) from exc
    name = patient_name.strip()
    reason = consultation_reason.strip()
    if not 2 <= len(name) <= 120:
        raise AppointmentError("invalid_patient_name", "Patient name must contain 2 to 120 characters")
    if not 1 <= len(reason) <= 500:
        raise AppointmentError("invalid_consultation_reason", "Consultation reason must contain 1 to 500 characters")

    doctor = db.query(Doctor).filter(Doctor.id == doctor_id, Doctor.active.is_(True)).first()
    if not doctor:
        raise AppointmentError("invalid_doctor", "The selected doctor is not available")
    if datetime.combine(appointment_date, start_time) <= datetime.now():
        raise AppointmentError("past_slot", "Appointments cannot be booked in the past")

    slot_query = db.query(AvailabilitySlot).filter(
        AvailabilitySlot.doctor_id == doctor_id,
        AvailabilitySlot.appointment_date == appointment_date,
        AvailabilitySlot.start_time == start_time,
        AvailabilitySlot.status == "available",
    )
    if slot_id:
        slot_query = slot_query.filter(AvailabilitySlot.id == slot_id)
    slot = slot_query.first()
    if not slot:
        raise AppointmentError("slot_unavailable", "The selected appointment slot is no longer available")
    if slot.end_time != (datetime.combine(appointment_date, start_time)
                         + timedelta(minutes=doctor.consultation_duration)).time():
        raise AppointmentError("invalid_slot_duration", "The selected slot does not match the doctor's consultation duration")
    if has_confirmed_overlap(db, doctor_id, appointment_date, slot.start_time, slot.end_time):
        raise AppointmentError("slot_unavailable", "The selected slot overlaps another confirmed appointment")
    return doctor, slot, phone, name, reason


def preview_appointment(
    db: Session,
    doctor_id: int,
    appointment_date: date,
    start_time: time,
    caller_phone: str,
    patient_name: str,
    consultation_reason: str,
    slot_id: int | None = None,
) -> dict:
    doctor, slot, phone, name, reason = _validate_booking_details(
        db, doctor_id, appointment_date, start_time, caller_phone, patient_name,
        consultation_reason, slot_id,
    )
    return {
        "doctor_id": doctor.id,
        "doctor_name": doctor.name,
        "specialty": doctor.specialty,
        "consultation_duration": doctor.consultation_duration,
        "patient_name": name,
        "caller_phone": phone,
        "consultation_reason": reason,
        "appointment_date": appointment_date.isoformat(),
        "start_time": slot.start_time.strftime("%H:%M"),
        "end_time": slot.end_time.strftime("%H:%M"),
    }


def book_appointment(
    db: Session,
    doctor_id: int,
    appointment_date: date,
    start_time: time,
    caller_phone: str,
    patient_name: str,
    consultation_reason: str,
    confirmed: bool = False,
    slot_id: int | None = None,
) -> Appointment:
    if not confirmed:
        raise AppointmentError("confirmation_required", "Explicit confirmation is required before booking")

    try:
        if db.bind and db.bind.dialect.name == "sqlite" and not db.in_transaction():
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        doctor, slot, phone, name, reason = _validate_booking_details(
            db, doctor_id, appointment_date, start_time, caller_phone,
            patient_name, consultation_reason, slot_id,
        )
        slot.status = "booked"
        appointment = Appointment(
            doctor_id=doctor_id,
            patient_name=name,
            caller_phone=phone,
            consultation_reason=reason,
            appointment_date=appointment_date,
            start_time=start_time,
            end_time=slot.end_time,
            status="Confirmed",
        )
        db.add(appointment)
        db.add(ActivityLog(event_type="appointment_booked",
                           description=f"Appointment booked with {doctor.name} at {start_time.strftime('%I:%M %p')}"))
        db.commit()
        db.refresh(appointment)
        return appointment
    except IntegrityError:
        db.rollback()
        raise AppointmentError("double_booking", "This slot was just booked by another caller")
    except OperationalError as exc:
        db.rollback()
        doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
        end_time = (
            datetime.combine(appointment_date, start_time)
            + timedelta(minutes=doctor.consultation_duration)
        ).time() if doctor else start_time
        if has_confirmed_overlap(db, doctor_id, appointment_date, start_time, end_time):
            raise AppointmentError("double_booking", "This slot was just booked by another caller") from exc
        raise AppointmentError("booking_conflict", "This slot could not be reserved right now. Please try again") from exc


def cancel_appointment(db: Session, appointment_id: int, caller_phone: str, confirmed: bool = False) -> Appointment:
    if not confirmed:
        raise AppointmentError("confirmation_required", "Explicit confirmation is required before cancellation")
    phone = normalize_phone(caller_phone)
    appointment = db.query(Appointment).filter(
        Appointment.id == appointment_id,
        Appointment.caller_phone == phone,
    ).first()
    if not appointment:
        raise AppointmentError("appointment_not_found", "No appointment matching that phone number was found")
    if appointment.status == "Cancelled":
        raise AppointmentError("already_cancelled", "This appointment is already cancelled")
    if appointment.status != "Confirmed":
        raise AppointmentError("not_cancellable", "Only confirmed appointments can be cancelled")
    if datetime.combine(appointment.appointment_date, appointment.start_time) <= datetime.now():
        raise AppointmentError("not_cancellable", "Past appointments cannot be cancelled")

    appointment.status = "Cancelled"
    slot = db.query(AvailabilitySlot).filter(
        AvailabilitySlot.doctor_id == appointment.doctor_id,
        AvailabilitySlot.appointment_date == appointment.appointment_date,
        AvailabilitySlot.start_time == appointment.start_time,
    ).first()
    if slot:
        slot.status = "available"
    db.add(ActivityLog(event_type="appointment_cancelled",
                       description=f"Appointment {appointment.id} with {appointment.doctor.name} was cancelled"))
    db.commit()
    db.refresh(appointment)
    return appointment


def appointments_for_phone(db: Session, caller_phone: str) -> list[Appointment]:
    phone = normalize_phone(caller_phone)
    return db.query(Appointment).filter(
        Appointment.caller_phone == phone,
        Appointment.status == "Confirmed",
    ).order_by(Appointment.appointment_date, Appointment.start_time).all()
