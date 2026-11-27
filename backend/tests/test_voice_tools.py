import asyncio
import json
from datetime import date, timedelta
from types import SimpleNamespace

from app.database.database import SessionLocal
from app.models.models import Appointment
from app.voice.pipeline import (
    TOOLS,
    confirm_pending_voice_action,
    execute_session_tool,
    execute_tool,
    _confirmed_phone_from_history,
    process_text_with_groq,
    register_pipecat_tools,
    voice_confirmed_phones,
    voice_conversations,
    voice_pending_actions,
)


def future_weekday() -> date:
    day = date.today() + timedelta(days=1)
    while day.weekday() >= 6:
        day += timedelta(days=1)
    return day


def test_voice_availability_tool_returns_database_slots(client):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()

    result = execute_tool("check_doctor_availability", {
        "doctor_name": doctor["name"],
        "appointment_date": requested_date.isoformat(),
    })

    assert result["doctors"][0]["doctor_id"] == doctor["id"]
    assert result["doctors"][0]["consultation_duration"] == doctor["consultation_duration"]
    assert result["slots"]
    assert all(slot["doctor_id"] == doctor["id"] for slot in result["slots"])
    assert all(slot["appointment_date"] == requested_date.isoformat() for slot in result["slots"])
    assert all(slot["status"] == "available" for slot in result["slots"])


def test_voice_book_and_cancel_tools_persist_and_free_the_slot(client):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()
    slots = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()
    slot = slots[0]
    phone = "9876543210"

    booked = execute_tool("book_appointment", {
        "doctor_id": doctor["id"],
        "slot_id": slot["slot_id"],
        "patient_name": "Alex Morgan",
        "caller_phone": phone,
        "consultation_reason": "Routine consultation",
        "appointment_date": slot["appointment_date"],
        "start_time": slot["start_time"],
        "confirmed": True,
    })
    assert booked["success"] is True
    with SessionLocal() as db:
        assert db.query(Appointment).filter(
            Appointment.id == booked["appointment_id"],
            Appointment.caller_phone == phone,
            Appointment.status == "Confirmed",
        ).one()

    refreshed = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()
    assert next(item for item in refreshed if item["slot_id"] == slot["slot_id"])["status"] == "booked"

    cancelled = execute_tool("cancel_appointment", {
        "caller_phone": phone,
        "confirmed": True,
    })
    assert cancelled["success"] is True
    assert cancelled["status"] == "Cancelled"
    refreshed = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()
    assert next(item for item in refreshed if item["slot_id"] == slot["slot_id"])["status"] == "available"
    assert client.get(f"/api/appointments/{booked['appointment_id']}").json()["status"] == "Cancelled"


def test_voice_tools_are_registered_in_groq_and_pipecat():
    class FakeLLM:
        def __init__(self):
            self.registered = {}

        def register_function(self, name, handler):
            self.registered[name] = handler

    llm = FakeLLM()
    schemas = register_pipecat_tools(llm)
    expected_names = {
        "check_doctor_availability",
        "book_appointment",
        "cancel_appointment",
    }

    assert {tool["function"]["name"] for tool in TOOLS} == expected_names
    assert set(llm.registered) == expected_names
    assert {schema.name for schema in schemas} == expected_names
    assert all(schema.handler for schema in schemas)


def test_pipecat_booking_handler_requires_a_confirmed_follow_up(client):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()
    slot = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()[0]
    arguments = {
        "doctor_id": doctor["id"],
        "slot_id": slot["slot_id"],
        "patient_name": "Casey Example",
        "caller_phone": "5550106677",
        "consultation_reason": "Annual checkup",
        "appointment_date": slot["appointment_date"],
        "start_time": slot["start_time"],
        "confirmed": True,
    }

    class FakeLLM:
        def __init__(self):
            self.registered = {}

        def register_function(self, name, handler):
            self.registered[name] = handler

    llm = FakeLLM()
    register_pipecat_tools(llm)
    worker = object()

    async def invoke(messages):
        result = []

        async def result_callback(value):
            result.append(value)

        params = SimpleNamespace(
            function_name="book_appointment",
            arguments=arguments,
            pipeline_worker=worker,
            context=SimpleNamespace(messages=messages),
            result_callback=result_callback,
        )
        await llm.registered["book_appointment"](params)
        return result[0]

    preview = asyncio.run(invoke([{"role": "user", "content": "Please book this appointment"}]))
    assert preview["code"] == "phone_confirmation_required"
    assert client.get("/api/appointments").json() == []

    summary = asyncio.run(invoke([{"role": "user", "content": "Yes, I confirm"}]))
    assert summary["code"] == "confirmation_required"
    assert client.get("/api/appointments").json() == []

    booked = asyncio.run(invoke([{"role": "user", "content": "Yes, I confirm"}]))
    assert booked["success"] is True
    persisted = client.get(f"/api/appointments/{booked['appointment_id']}").json()
    assert persisted["patient_name"] == "Casey Example"


def test_cancel_tool_requires_appointment_selection_when_phone_has_multiple(client):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()
    slots = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()
    phone = "9123456780"

    for slot in slots[:2]:
        booked = execute_tool("book_appointment", {
            "doctor_id": doctor["id"],
            "slot_id": slot["slot_id"],
            "patient_name": "Alex Morgan",
            "caller_phone": phone,
            "consultation_reason": "Routine consultation",
            "appointment_date": slot["appointment_date"],
            "start_time": slot["start_time"],
            "confirmed": True,
        })
        assert booked["success"] is True

    result = execute_tool("cancel_appointment", {"caller_phone": phone, "confirmed": True})
    assert result["success"] is False
    assert result["code"] == "appointment_selection_required"
    assert len(result["appointments"]) == 2


def test_cancel_tool_returns_appointment_details_before_mutating(client):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()
    slot = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()[0]
    booked = execute_tool("book_appointment", {
        "doctor_id": doctor["id"],
        "slot_id": slot["slot_id"],
        "patient_name": "Alex Morgan",
        "caller_phone": "5550101234",
        "consultation_reason": "Routine consultation",
        "appointment_date": slot["appointment_date"],
        "start_time": slot["start_time"],
        "confirmed": True,
    })

    pending = execute_tool("cancel_appointment", {
        "appointment_id": booked["appointment_id"],
        "caller_phone": "5550101234",
        "confirmed": False,
    })
    assert pending["code"] == "confirmation_required"
    assert pending["appointment"]["appointment_id"] == booked["appointment_id"]
    assert client.get(f"/api/appointments/{booked['appointment_id']}").json()["status"] == "Confirmed"


def test_chat_booking_waits_for_explicit_confirmation_and_persists_details(client):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()
    slot = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()[0]
    session_id = "chat-booking-confirmation-test"
    arguments = {
        "doctor_id": doctor["id"],
        "slot_id": slot["slot_id"],
        "patient_name": "Jamie Example",
        "caller_phone": "5550102233",
        "consultation_reason": "Persistent cough",
        "appointment_date": slot["appointment_date"],
        "start_time": slot["start_time"],
        "confirmed": True,
    }

    preview = execute_session_tool("book_appointment", arguments, session_id)
    assert preview["code"] == "phone_confirmation_required"
    assert preview["caller_phone"] == "5550102233"
    assert client.get("/api/appointments").json() == []

    assert confirm_pending_voice_action(session_id, "Maybe later") is None
    summary = confirm_pending_voice_action(session_id, "Yes, I confirm")
    assert summary["code"] == "confirmation_required"
    assert summary["appointment"]["patient_name"] == "Jamie Example"
    assert client.get("/api/appointments").json() == []

    booked = confirm_pending_voice_action(session_id, "Yes, I confirm")
    assert booked["success"] is True
    persisted = client.get(f"/api/appointments/{booked['appointment_id']}").json()
    assert persisted["patient_name"] == "Jamie Example"
    assert persisted["consultation_reason"] == "Persistent cough"
    assert session_id not in voice_pending_actions


def test_chat_cancellation_waits_for_explicit_confirmation(client):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()
    slot = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()[0]
    session_id = "chat-cancel-confirmation-test"
    phone = "5550104455"
    booked = execute_tool("book_appointment", {
        "doctor_id": doctor["id"],
        "slot_id": slot["slot_id"],
        "patient_name": "Taylor Example",
        "caller_phone": phone,
        "consultation_reason": "Follow-up visit",
        "appointment_date": slot["appointment_date"],
        "start_time": slot["start_time"],
        "confirmed": True,
    })

    pending = execute_session_tool("cancel_appointment", {
        "appointment_id": booked["appointment_id"],
        "caller_phone": phone,
        "confirmed": True,
    }, session_id)
    assert pending["code"] == "phone_confirmation_required"
    assert client.get(f"/api/appointments/{booked['appointment_id']}").json()["status"] == "Confirmed"

    summary = confirm_pending_voice_action(session_id, "Yes, I confirm")
    assert summary["code"] == "confirmation_required"
    assert summary["appointment"]["appointment_id"] == booked["appointment_id"]
    assert client.get(f"/api/appointments/{booked['appointment_id']}").json()["status"] == "Confirmed"

    cancelled = confirm_pending_voice_action(session_id, "Yes, cancel it")
    assert cancelled["success"] is True
    assert client.get(f"/api/appointments/{booked['appointment_id']}").json()["status"] == "Cancelled"


def test_chat_cancellation_requires_phone_and_appointment_selection(client):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()
    slots = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()
    phone = "5550108899"
    appointments = []
    for slot in slots[:2]:
        appointments.append(execute_tool("book_appointment", {
            "doctor_id": doctor["id"],
            "slot_id": slot["slot_id"],
            "patient_name": "Multiple Appointment Test",
            "caller_phone": phone,
            "consultation_reason": "Follow-up",
            "appointment_date": slot["appointment_date"],
            "start_time": slot["start_time"],
            "confirmed": True,
        }))

    session_id = "chat-cancel-selection-test"
    phone_prompt = execute_session_tool("cancel_appointment", {
        "caller_phone": phone,
        "confirmed": True,
    }, session_id)
    assert phone_prompt["code"] == "phone_confirmation_required"

    selection = confirm_pending_voice_action(session_id, "Yes, that is correct")
    assert selection["code"] == "appointment_selection_required"
    selected_id = appointments[1]["appointment_id"]
    rejected = execute_session_tool("cancel_appointment", {
        "appointment_id": 999999,
        "caller_phone": phone,
        "confirmed": True,
    }, session_id)
    assert rejected["code"] == "appointment_selection_required"

    summary = execute_session_tool("cancel_appointment", {
        "appointment_id": selected_id,
        "caller_phone": phone,
        "confirmed": True,
    }, session_id)
    assert summary["code"] == "confirmation_required"
    assert summary["appointment"]["appointment_id"] == selected_id
    cancelled = confirm_pending_voice_action(session_id, "Yes, cancel it")
    assert cancelled["success"] is True
    assert cancelled["appointment_id"] == selected_id
    assert client.get(f"/api/appointments/{appointments[0]['appointment_id']}").json()["status"] == "Confirmed"
    assert client.get(f"/api/appointments/{selected_id}").json()["status"] == "Cancelled"


def test_chat_accepts_phone_confirmation_from_assistant_readback(client):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()
    slot = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()[0]
    phone = "5550109988"
    booked = execute_tool("book_appointment", {
        "doctor_id": doctor["id"],
        "slot_id": slot["slot_id"],
        "patient_name": "Phone Confirmation Test",
        "caller_phone": phone,
        "consultation_reason": "Follow-up",
        "appointment_date": slot["appointment_date"],
        "start_time": slot["start_time"],
        "confirmed": True,
    })
    session_id = "chat-phone-readback-test"
    history = [
        {
            "role": "assistant",
            "content": "I heard phone number 5 5 5 0 1 0 9 9 8 8. Is that correct?",
        },
        {"role": "user", "content": "Yes, that number is correct"},
        {"role": "assistant", "content": ""},
    ]

    assert _confirmed_phone_from_history(history, "Yes, that number is correct") == phone
    assert _confirmed_phone_from_history(history, "No, that is wrong") is None
    voice_confirmed_phones[session_id] = phone

    summary = execute_session_tool("cancel_appointment", {
        "appointment_id": booked["appointment_id"],
        "caller_phone": phone,
        "confirmed": False,
    }, session_id)
    assert summary["code"] == "confirmation_required"
    assert summary["appointment"]["appointment_id"] == booked["appointment_id"]
    assert client.get(f"/api/appointments/{booked['appointment_id']}").json()["status"] == "Confirmed"

    cancelled = confirm_pending_voice_action(session_id, "Yes, cancel it")
    assert cancelled["success"] is True
    assert client.get(f"/api/appointments/{booked['appointment_id']}").json()["status"] == "Cancelled"


def test_groq_repeats_tool_calls_with_registered_tools_until_action_preview(client, monkeypatch):
    doctor = client.get("/api/doctors").json()[0]
    requested_date = future_weekday()
    slot = client.get(
        f"/api/doctors/{doctor['id']}/availability?appointment_date={requested_date.isoformat()}"
    ).json()[0]
    book_arguments = {
        "doctor_id": doctor["id"],
        "slot_id": slot["slot_id"],
        "patient_name": "Tool Loop Test",
        "caller_phone": "5550107766",
        "consultation_reason": "Annual checkup",
        "appointment_date": slot["appointment_date"],
        "start_time": slot["start_time"],
        "confirmed": False,
    }

    def call(name, arguments):
        return SimpleNamespace(
            id=f"call-{name}",
            function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
        )

    responses = [
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=None,
            tool_calls=[call("check_doctor_availability", {
                "doctor_name": doctor["name"],
                "appointment_date": requested_date.isoformat(),
            })],
        ))]),
        SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=None,
            tool_calls=[call("book_appointment", book_arguments)],
        ))]),
    ]

    class FakeGroq:
        def __init__(self, api_key):
            self.requests = []
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        async def create(self, **kwargs):
            self.requests.append(kwargs)
            return responses.pop(0)

        async def close(self):
            pass

    fake_client = FakeGroq("test-key")
    monkeypatch.setattr("app.voice.pipeline.AsyncGroq", lambda api_key: fake_client)
    monkeypatch.setattr("app.voice.pipeline.settings.groq_api_key", "test-key")
    session_id = "groq-tool-loop-test"
    try:
        reply = asyncio.run(process_text_with_groq(
            "Book this slot for Tool Loop Test, phone 5550107766, annual checkup.",
            session_id,
        ))
        assert len(fake_client.requests) == 2
        assert all(request["tools"] for request in fake_client.requests)
        assert "Is that correct?" in reply
        assert client.get("/api/appointments").json() == []
    finally:
        voice_conversations.pop(session_id, None)
        voice_pending_actions.pop(session_id, None)
        voice_confirmed_phones.pop(session_id, None)
