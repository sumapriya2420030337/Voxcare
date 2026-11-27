import asyncio
import base64
import logging
import threading

import pytest
from starlette.websockets import WebSocketDisconnect

from app.database.database import SessionLocal
from app.main import active_voice_sessions
from app.models.models import CallSession


VALID_WEBM = b"\x1a\x45\xdf\xa3" + b"x" * 508


def stored_session(session_id):
    with SessionLocal() as db:
        return db.query(CallSession).filter(CallSession.session_id == session_id).one()


def receive_initial_greeting(websocket):
    messages = []
    while not messages or messages[-1]["type"] != "turn_complete":
        messages.append(websocket.receive_json())
    return messages


def test_voice_session_initializes_and_end_is_idempotent(client):
    response = client.post("/api/voice/sessions", json={})
    session_id = response.json()["session_id"]

    assert response.status_code == 200
    assert stored_session(session_id).status == "connecting"
    assert client.post(f"/api/voice/sessions/{session_id}/end").json()["status"] == "ended"
    first_end_time = stored_session(session_id).ended_at
    assert client.post(f"/api/voice/sessions/{session_id}/end").json()["status"] == "ended"
    assert stored_session(session_id).ended_at == first_end_time

    next_session = client.post("/api/voice/sessions", json={}).json()["session_id"]
    assert next_session != session_id
    assert stored_session(next_session).status == "connecting"


def test_websocket_connect_updates_session_and_disconnect_cleans_up(client):
    session_id = client.post("/api/voice/sessions", json={}).json()["session_id"]

    with client.websocket_connect(f"/ws/voice/{session_id}") as websocket:
        assert websocket.receive_json()["text"] == "Secure voice session connected."
        receive_initial_greeting(websocket)
        assert session_id in active_voice_sessions
        assert stored_session(session_id).status == "connected"

    assert session_id not in active_voice_sessions
    assert stored_session(session_id).status == "ended"
    assert stored_session(session_id).ended_at is not None


def test_websocket_sends_initial_greeting_and_speaks_it_once(client, monkeypatch):
    spoken = []

    async def synthesize(text):
        spoken.append(text)
        return b"greeting-audio"

    monkeypatch.setattr("app.main.text_to_speech", synthesize)
    session_id = client.post("/api/voice/sessions", json={}).json()["session_id"]

    with client.websocket_connect(f"/ws/voice/{session_id}") as websocket:
        messages = receive_initial_greeting(websocket)

    assert [message["type"] for message in messages] == [
        "system",
        "greeting_started",
        "assistant",
        "tts",
        "turn_complete",
    ]
    assert messages[0]["text"] == "Secure voice session connected."
    assert messages[2]["text"].startswith("Hello! Welcome to VoxCare.")
    assert messages[3]["greeting"] is True
    assert base64.b64decode(messages[3]["audio"]) == b"greeting-audio"
    assert spoken == [messages[2]["text"]]


def test_greeting_text_survives_tts_failure_and_connected_session_is_not_greeted_again(client, monkeypatch):
    async def failed_synthesis(_text):
        raise RuntimeError("TTS unavailable")

    monkeypatch.setattr("app.main.text_to_speech", failed_synthesis)
    session_id = client.post("/api/voice/sessions", json={}).json()["session_id"]

    with client.websocket_connect(f"/ws/voice/{session_id}") as websocket:
        messages = receive_initial_greeting(websocket)

    assert [message["type"] for message in messages] == [
        "system",
        "greeting_started",
        "assistant",
        "error",
        "turn_complete",
    ]
    assert messages[2]["text"].startswith("Hello! Welcome to VoxCare.")

    retry_id = client.post("/api/voice/sessions", json={}).json()["session_id"]
    with SessionLocal() as db:
        db.query(CallSession).filter(CallSession.session_id == retry_id).one().status = "connected"
        db.commit()
    with client.websocket_connect(f"/ws/voice/{retry_id}") as websocket:
        assert websocket.receive_json()["type"] == "system"
        assert websocket.receive_json()["type"] == "turn_complete"


def test_end_cancels_pending_stt_closes_only_its_socket_and_repeats_safely(client, monkeypatch):
    started = threading.Event()
    cancelled = threading.Event()

    async def pending_stt(_audio_bytes, _mime_type):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr("app.main.speech_to_text", pending_stt)
    ending_id = client.post("/api/voice/sessions", json={}).json()["session_id"]
    other_id = client.post("/api/voice/sessions", json={}).json()["session_id"]
    encoded_audio = base64.b64encode(VALID_WEBM).decode("ascii")

    with client.websocket_connect(f"/ws/voice/{other_id}") as other_socket:
        assert other_socket.receive_json()["type"] == "system"
        receive_initial_greeting(other_socket)
        with client.websocket_connect(f"/ws/voice/{ending_id}") as ending_socket:
            assert ending_socket.receive_json()["type"] == "system"
            receive_initial_greeting(ending_socket)
            ending_socket.send_json({
                "type": "audio",
                "mime_type": "audio/webm;codecs=opus",
                "data": encoded_audio,
            })
            assert started.wait(2)

            response = client.post(f"/api/voice/sessions/{ending_id}/end")
            assert response.status_code == 200
            assert cancelled.wait(2)
            assert ending_id not in active_voice_sessions
            assert other_id in active_voice_sessions
            with pytest.raises(WebSocketDisconnect):
                ending_socket.receive_json()

            assert client.post(f"/api/voice/sessions/{ending_id}/end").status_code == 200
            assert client.post(f"/api/voice/sessions/{other_id}/end").status_code == 200

    assert ending_id not in active_voice_sessions
    assert other_id not in active_voice_sessions
    assert stored_session(ending_id).status == "ended"
    assert stored_session(other_id).status == "ended"


def test_abrupt_websocket_disconnect_cancels_in_flight_stt(client, monkeypatch):
    started = threading.Event()
    cancelled = threading.Event()

    async def pending_stt(_audio_bytes, _mime_type):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr("app.main.speech_to_text", pending_stt)
    session_id = client.post("/api/voice/sessions", json={}).json()["session_id"]

    with client.websocket_connect(f"/ws/voice/{session_id}") as websocket:
        websocket.receive_json()
        receive_initial_greeting(websocket)
        websocket.send_json({
            "type": "audio",
            "mime_type": "audio/webm",
            "data": base64.b64encode(VALID_WEBM).decode("ascii"),
        })
        assert started.wait(2)

    assert cancelled.wait(2)
    assert session_id not in active_voice_sessions
    assert stored_session(session_id).status == "ended"


def test_three_audio_turns_each_produce_one_response_and_safe_timing_logs(client, monkeypatch, caplog):
    received_audio = []

    async def transcribe(audio_bytes, mime_type):
        received_audio.append((audio_bytes, mime_type))
        return f"test utterance {len(received_audio)}"

    async def reply_to_text(_text, _session_id, _broadcast):
        return "Test assistant response"

    async def synthesize(_text):
        return b"test-mp3-audio"

    monkeypatch.setattr("app.main.speech_to_text", transcribe)
    monkeypatch.setattr("app.main.process_text_with_groq", reply_to_text)
    monkeypatch.setattr("app.main.text_to_speech", synthesize)
    monkeypatch.setattr("app.main.settings.elevenlabs_api_key", "test-key")
    session_id = client.post("/api/voice/sessions", json={}).json()["session_id"]

    with caplog.at_level(logging.INFO, logger="app.main"):
        with client.websocket_connect(f"/ws/voice/{session_id}") as websocket:
            assert websocket.receive_json()["type"] == "system"
            receive_initial_greeting(websocket)
            for turn_id, payload_size in enumerate((700, 5_000, 180_000), start=1):
                audio = b"\x1a\x45\xdf\xa3" + bytes([turn_id]) * payload_size
                websocket.send_json({
                    "type": "audio",
                    "mime_type": "audio/webm",
                    "data": base64.b64encode(audio).decode("ascii"),
                    "turn_id": turn_id,
                })
                messages = [websocket.receive_json() for _ in range(4)]

                assert [message["type"] for message in messages] == [
                    "caller", "assistant", "tts", "turn_complete",
                ]
                assert messages[0]["text"] == f"test utterance {turn_id}"
                assert messages[1]["text"] == "Test assistant response"

    assert [len(audio) for audio, _mime_type in received_audio] == [704, 5_004, 180_004]
    assert caplog.text.count("event=audio_received") == 3
    assert caplog.text.count("event=transcription_completed") == 3
    assert caplog.text.count("event=llm_response_completed") == 3
    assert caplog.text.count("event=tts_completed") == 3
    assert caplog.text.count("event=turn_completed") == 3
    assert "timestamp=" in caplog.text
    assert "test utterance" not in caplog.text
    assert "Test assistant response" not in caplog.text
    assert "test-key" not in caplog.text
