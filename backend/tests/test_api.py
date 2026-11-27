from concurrent.futures import ThreadPoolExecutor
from datetime import date, time, timedelta
from threading import Barrier

from app.database.database import SessionLocal
from app.services.appointment_service import AppointmentError, book_appointment

def booking_payload(client, caller_phone="9876543210"):
    doctor = client.get("/api/doctors").json()[0]
    slot = client.get(f"/api/doctors/{doctor['id']}/availability").json()[0]
    return {
        "doctor_id": doctor["id"],
        "slot_id": slot["slot_id"],
        "caller_phone": caller_phone,
        "patient_name": "Alex Morgan",
        "consultation_reason": "Routine heart health consultation",
        "appointment_date": slot["appointment_date"],
        "start_time": slot["start_time"],
        "confirmed": True,
    }


def test_health_and_doctors(client):
    assert client.get("/api/health").status_code == 200
    response = client.get("/api/doctors")
    assert response.status_code == 200
    assert len(response.json()) == 6


def test_cors_allows_running_vite_origin(client):
    origin = "http://127.0.0.1:5174"
    response = client.options("/api/voice/sessions", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    })

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


def test_availability_and_booking(client):
    payload = booking_payload(client)
    response = client.post("/api/appointments", json=payload)
    assert response.status_code == 201
    appointment = client.get(f"/api/appointments/{response.json()['id']}").json()
    assert appointment["patient_name"] == payload["patient_name"]
    assert appointment["consultation_reason"] == payload["consultation_reason"]
    assert appointment["caller_phone"] == "***-***-3210"


def test_invalid_phone_and_missing_confirmation(client):
    payload = booking_payload(client)
    payload["caller_phone"] = "123"
    bad = client.post("/api/appointments", json=payload)
    assert bad.status_code == 422
    payload = booking_payload(client)
    payload["confirmed"] = False
    unconfirmed = client.post("/api/appointments", json=payload)
    assert unconfirmed.status_code == 400


def test_booking_requires_patient_name_and_reason(client):
    payload = booking_payload(client)
    payload.pop("patient_name")
    payload.pop("consultation_reason")
    response = client.post("/api/appointments", json=payload)
    assert response.status_code == 422


def test_booking_rejects_past_date_and_invalid_doctor(client):
    payload = booking_payload(client)
    payload["appointment_date"] = (date.today() - timedelta(days=1)).isoformat()
    assert client.post("/api/appointments", json=payload).status_code == 400

    payload = booking_payload(client)
    payload["doctor_id"] = 99999
    assert client.post("/api/appointments", json=payload).status_code == 404


def test_double_booking_prevention(client):
    payload = booking_payload(client)
    assert client.post("/api/appointments", json=payload).status_code == 201
    payload["caller_phone"] = "9123456780"
    assert client.post("/api/appointments", json=payload).status_code == 409


def test_concurrent_booking_requests_reserve_only_one_slot(client):
    payload = booking_payload(client)
    barrier = Barrier(2)

    def book(phone):
        with SessionLocal() as db:
            barrier.wait(timeout=5)
            try:
                book_appointment(
                    db,
                    payload["doctor_id"],
                    date.fromisoformat(payload["appointment_date"]),
                    time.fromisoformat(payload["start_time"]),
                    phone,
                    payload["patient_name"],
                    payload["consultation_reason"],
                    confirmed=True,
                    slot_id=payload["slot_id"],
                )
                return "booked"
            except AppointmentError as exc:
                return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(book, ("9876543210", "9123456780")))

    assert results.count("booked") == 1
    assert results.count("slot_unavailable") + results.count("double_booking") == 1


def test_cancel_and_unauthorized(client):
    booked = client.post("/api/appointments", json=booking_payload(client)).json()
    unauthorized = client.post(f"/api/appointments/{booked['id']}/cancel", json={
        "caller_phone": "9123456780", "confirmed": True,
    })
    assert unauthorized.status_code == 400
    cancelled = client.post(f"/api/appointments/{booked['id']}/cancel", json={
        "caller_phone": "9876543210", "confirmed": True,
    })
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "Cancelled"
    twice = client.post(f"/api/appointments/{booked['id']}/cancel", json={
        "caller_phone": "9876543210", "confirmed": True,
    })
    assert twice.status_code == 400
