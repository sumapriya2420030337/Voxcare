from datetime import date, timedelta

from app.main import app
from app.voice.pipeline import execute_tool


def receive_initial_greeting(websocket):
    messages = []
    while not messages or messages[-1]["type"] != "turn_complete":
        messages.append(websocket.receive_json())
    return messages


def future_weekday() -> date:
    day = date.today() + timedelta(days=1)
    while day.weekday() >= 6:
        day += timedelta(days=1)
    return day


def test_voice_booking_and_cancellation_broadcast_changes(client, monkeypatch):
    doctor = client.get("/api/doctors").json()[0]
    appointment_date = future_weekday()
    slot = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={appointment_date.isoformat()}"
    ).json()[0]
    phone = "5550105678"
    state: dict[str, int] = {}

    async def process_text(text, session_id, on_appointment_change):
        if text == "book test appointment":
            result = execute_tool("book_appointment", {
                "doctor_id": doctor["id"],
                "slot_id": slot["slot_id"],
                "patient_name": "Broadcast Test",
                "caller_phone": phone,
                "consultation_reason": "Integration test",
                "appointment_date": slot["appointment_date"],
                "start_time": slot["start_time"],
                "confirmed": True,
            })
        else:
            result = execute_tool("cancel_appointment", {
                "appointment_id": state["appointment_id"],
                "caller_phone": phone,
                "confirmed": True,
            })
        assert result["success"] is True
        state["appointment_id"] = result["appointment_id"]
        await on_appointment_change(result["action"], result["appointment_id"])
        return "Done"

    monkeypatch.setattr("app.main.process_text_with_groq", process_text)
    session = client.post("/api/voice/sessions", json={}).json()

    with client.websocket_connect(f"/ws/voice/{session['session_id']}") as websocket:
        assert websocket.receive_json()["type"] == "system"
        receive_initial_greeting(websocket)
        websocket.send_json({"type": "caller_transcript", "text": "book test appointment"})
        assert websocket.receive_json()["type"] == "caller"
        booked_event = websocket.receive_json()
        assert booked_event["type"] == "appointment_changed"
        assert booked_event["action"] == "booked"
        assert booked_event["appointment"]["id"] == state["appointment_id"]
        assert websocket.receive_json()["type"] == "assistant"

        websocket.send_json({"type": "caller_transcript", "text": "cancel test appointment"})
        assert websocket.receive_json()["type"] == "caller"
        cancelled_event = websocket.receive_json()
        assert cancelled_event["type"] == "appointment_changed"
        assert cancelled_event["action"] == "cancelled"
        assert cancelled_event["appointment"]["status"] == "Cancelled"
        assert websocket.receive_json()["type"] == "assistant"

    appointment = client.get(f"/api/appointments/{state['appointment_id']}").json()
    assert appointment["status"] == "Cancelled"
    refreshed = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={appointment_date.isoformat()}"
    ).json()
    assert next(item for item in refreshed if item["slot_id"] == slot["slot_id"])["status"] == "available"
