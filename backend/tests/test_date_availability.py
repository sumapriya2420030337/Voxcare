from datetime import date, time, timedelta

from app.database.database import SessionLocal, init_db
from app.models.models import Appointment, AvailabilitySlot


def next_weekday(start: date, offset: int) -> date:
    day = start + timedelta(days=offset)
    while day.weekday() >= 6:
        day += timedelta(days=1)
    return day


def test_future_date_availability_is_generated_and_persisted(client):
    doctor = next(
        doctor for doctor in client.get("/api/doctors").json()
        if doctor["consultation_duration"] == 45
    )
    appointment_date = next_weekday(date.today(), 35)
    path = f"/api/doctors/{doctor['id']}/availability?appointment_date={appointment_date.isoformat()}"

    slots = client.get(path).json()
    assert slots
    assert {slot["appointment_date"] for slot in slots} == {appointment_date.isoformat()}
    assert {slot["consultation_duration"] for slot in slots} == {45}
    assert all(slot["status"] == "available" for slot in slots)
    assert all(
        (int(slot["end_time"][:2]) * 60 + int(slot["end_time"][3:5]))
        - (int(slot["start_time"][:2]) * 60 + int(slot["start_time"][3:5])) == 45
        for slot in slots
    )

    slot_ids = [slot["slot_id"] for slot in slots]
    with SessionLocal() as db:
        assert db.query(AvailabilitySlot).filter(
            AvailabilitySlot.doctor_id == doctor["id"],
            AvailabilitySlot.appointment_date == appointment_date,
        ).count() == len(slots)

    init_db()
    refreshed = client.get(path).json()
    assert [slot["slot_id"] for slot in refreshed] == slot_ids


def test_past_date_has_no_available_slots(client):
    doctor_id = client.get("/api/doctors").json()[0]["id"]
    yesterday = date.today() - timedelta(days=1)
    response = client.get(
        f"/api/doctors/{doctor_id}/availability?appointment_date={yesterday.isoformat()}"
    )
    assert response.status_code == 200
    assert response.json() == []


def test_date_change_returns_only_requested_date(client):
    doctor_id = client.get("/api/doctors").json()[0]["id"]
    first_date = next_weekday(date.today(), 1)
    second_date = next_weekday(first_date, 1)

    first = client.get(
        f"/api/doctors/{doctor_id}/availability?appointment_date={first_date.isoformat()}"
    ).json()
    second = client.get(
        f"/api/doctors/{doctor_id}/availability?appointment_date={second_date.isoformat()}"
    ).json()

    assert first and second
    assert {slot["appointment_date"] for slot in first} == {first_date.isoformat()}
    assert {slot["appointment_date"] for slot in second} == {second_date.isoformat()}


def test_legacy_overlapping_appointment_blocks_duration_aligned_slots(client):
    doctor = next(
        doctor for doctor in client.get("/api/doctors").json()
        if doctor["consultation_duration"] == 45
    )
    appointment_date = next_weekday(date.today(), 1)
    with SessionLocal() as db:
        db.add(Appointment(
            doctor_id=doctor["id"],
            caller_phone="9876543210",
            appointment_date=appointment_date,
            start_time=time(9, 30),
            end_time=time(10, 15),
            status="Confirmed",
        ))
        db.commit()

    slots = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={appointment_date.isoformat()}"
    ).json()
    assert next(slot for slot in slots if slot["start_time"] == "09:00")["status"] == "booked"
    assert next(slot for slot in slots if slot["start_time"] == "09:45")["status"] == "booked"
