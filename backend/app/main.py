import asyncio
import json
import base64
import binascii
import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from time import perf_counter
from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from starlette.websockets import WebSocketState
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.database import get_db, init_db, SessionLocal
from app.models.models import Doctor, Appointment, ActivityLog, CallSession
from app.services.appointment_service import availability, book_appointment, cancel_appointment, AppointmentError
from app.schemas.schemas import AppointmentCreate, AppointmentOut, CancelRequest, VoiceSessionCreate
from app.voice.pipeline import (
    process_text_with_groq,
    speech_to_text,
    text_to_speech,
    SpeechToTextError,
    voice_conversations,
    voice_pending_actions,
    voice_confirmed_phones,
)


logger = logging.getLogger(__name__)
MAX_AUDIO_MESSAGE_BYTES = 14 * 1024 * 1024
INITIAL_GREETING = (
    "Hello! Welcome to VoxCare. I'm your virtual healthcare assistant. "
    "I can help you book, manage, or cancel doctor appointments. How can I help you today?"
)


def _log_voice_event(event: str, turn_id: int, **metrics: int | float) -> None:
    details = " ".join(f"{name}={value}" for name, value in metrics.items())
    logger.info(
        "voice_turn event=%s turn_id=%s timestamp=%s %s",
        event,
        turn_id,
        datetime.now(timezone.utc).isoformat(),
        details,
    )


@dataclass
class ActiveVoiceSession:
    websocket: WebSocket
    loop: asyncio.AbstractEventLoop
    stopping: asyncio.Event = field(default_factory=asyncio.Event)
    processing_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    stop_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    processing_tasks: set[asyncio.Task] = field(default_factory=set)

    async def stop(self) -> None:
        if asyncio.get_running_loop() is not self.loop:
            future = asyncio.run_coroutine_threadsafe(self._stop_on_owner_loop(), self.loop)
            await asyncio.wrap_future(future)
            return
        await self._stop_on_owner_loop()

    async def _stop_on_owner_loop(self) -> None:
        async with self.stop_lock:
            if self.stopping.is_set():
                return
            self.stopping.set()
            tasks = list(self.processing_tasks)
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            self.processing_tasks.clear()
            if self.websocket.application_state == WebSocketState.CONNECTED:
                try:
                    await self.websocket.close(code=1000, reason="Call ended")
                except (OSError, RuntimeError, WebSocketDisconnect):
                    pass


app = FastAPI(title="VoxCare API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ConnectionManager:
    def __init__(self) -> None:
        self.active: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self.active.discard(websocket)

    async def broadcast(self, event: dict) -> None:
        stale: list[WebSocket] = []
        for websocket in list(self.active):
            try:
                await websocket.send_json(event)
            except Exception:
                stale.append(websocket)
        for websocket in stale:
            self.disconnect(websocket)


manager = ConnectionManager()
active_voice_sessions: dict[str, ActiveVoiceSession] = {}


def _update_call_session(session_id: str, status: str) -> None:
    with SessionLocal() as db:
        item = db.query(CallSession).filter(CallSession.session_id == session_id).first()
        if item:
            item.status = status
            if status == "ended" and item.ended_at is None:
                item.ended_at = datetime.utcnow()
            db.commit()


def _clear_voice_session_state(session_id: str) -> None:
    voice_conversations.pop(session_id, None)
    voice_pending_actions.pop(session_id, None)
    voice_confirmed_phones.pop(session_id, None)


async def _send_voice_message(runtime: ActiveVoiceSession, message: dict) -> bool:
    if runtime.stopping.is_set():
        return False
    try:
        await runtime.websocket.send_json(message)
        return True
    except (OSError, RuntimeError, WebSocketDisconnect):
        runtime.stopping.set()
        return False


async def _send_initial_greeting(runtime: ActiveVoiceSession) -> None:
    if not await _send_voice_message(runtime, {"type": "greeting_started"}):
        return
    if not await _send_voice_message(runtime, {
        "type": "assistant",
        "text": INITIAL_GREETING,
        "timestamp": datetime.utcnow().isoformat(),
    }):
        return

    try:
        tts_started_at = perf_counter()
        audio = await text_to_speech(INITIAL_GREETING)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Voice greeting TTS failed: %s", type(exc).__name__)
        await _send_voice_message(runtime, {
            "type": "error",
            "text": "The greeting is available as text, but audio playback could not be prepared.",
        })
    else:
        _log_voice_event(
            "greeting_tts_completed",
            0,
            duration_ms=round((perf_counter() - tts_started_at) * 1000),
            audio_bytes=len(audio),
        )
        await _send_voice_message(runtime, {
            "type": "tts",
            "audio": base64.b64encode(audio).decode("ascii"),
            "greeting": True,
        })
    finally:
        if not runtime.stopping.is_set():
            await _send_voice_message(runtime, {"type": "turn_complete"})


async def _process_voice_message(
    runtime: ActiveVoiceSession,
    session_id: str,
    message: dict,
) -> None:
    async with runtime.processing_lock:
        if runtime.stopping.is_set():
            return
        message_type = message.get("type")
        raw_turn_id = message.get("turn_id")
        turn_id = (
            raw_turn_id
            if isinstance(raw_turn_id, int)
            and not isinstance(raw_turn_id, bool)
            and 0 < raw_turn_id <= 999_999_999
            else 0
        )
        turn_started_at = perf_counter()
        try:
            if message_type == "caller_transcript":
                caller_text = message.get("text", "")
                if not isinstance(caller_text, str) or not caller_text.strip():
                    await _send_voice_message(runtime, {"type": "error", "text": "Enter a message before sending"})
                    return
                if len(caller_text) > 2000:
                    await _send_voice_message(runtime, {"type": "error", "text": "Messages must be 2,000 characters or fewer"})
                    return
                caller_text = caller_text.strip()
                await _send_voice_message(runtime, {
                    "type": "caller",
                    "text": caller_text,
                    "timestamp": datetime.utcnow().isoformat(),
                })
                reply = await process_text_with_groq(
                    caller_text,
                    session_id,
                    broadcast_voice_appointment_change,
                )
                if not runtime.stopping.is_set():
                    await _send_voice_message(runtime, {
                        "type": "assistant",
                        "text": reply,
                        "timestamp": datetime.utcnow().isoformat(),
                    })
            elif message_type == "audio":
                encoded = message.get("data", "")
                mime_type = message.get("mime_type", "")
                if not isinstance(encoded, str) or not encoded or len(encoded) > MAX_AUDIO_MESSAGE_BYTES:
                    await _send_voice_message(runtime, {
                        "type": "error",
                        "text": "That audio recording is empty or too large. Please try again.",
                    })
                    return
                try:
                    audio_bytes = base64.b64decode(encoded, validate=True)
                except (binascii.Error, ValueError):
                    await _send_voice_message(runtime, {
                        "type": "error",
                        "text": "The audio recording could not be read. Please try again.",
                    })
                    return
                _log_voice_event("audio_received", turn_id, audio_bytes=len(audio_bytes))
                transcription_started_at = perf_counter()
                transcript = await speech_to_text(audio_bytes, mime_type)
                _log_voice_event(
                    "transcription_completed",
                    turn_id,
                    duration_ms=round((perf_counter() - transcription_started_at) * 1000),
                )
                if transcript and not runtime.stopping.is_set():
                    await _send_voice_message(runtime, {
                        "type": "caller",
                        "text": transcript,
                        "timestamp": datetime.utcnow().isoformat(),
                    })
                    llm_started_at = perf_counter()
                    reply = await process_text_with_groq(
                        transcript,
                        session_id,
                        broadcast_voice_appointment_change,
                    )
                    _log_voice_event(
                        "llm_response_completed",
                        turn_id,
                        duration_ms=round((perf_counter() - llm_started_at) * 1000),
                    )
                    if not runtime.stopping.is_set():
                        await _send_voice_message(runtime, {
                            "type": "assistant",
                            "text": reply,
                            "timestamp": datetime.utcnow().isoformat(),
                        })
                        if settings.elevenlabs_api_key:
                            try:
                                tts_started_at = perf_counter()
                                audio = await text_to_speech(reply)
                            except asyncio.CancelledError:
                                raise
                            except Exception as exc:
                                logger.warning(
                                    "Voice TTS failed for session %s: %s",
                                    session_id,
                                    type(exc).__name__,
                                )
                                await _send_voice_message(runtime, {
                                    "type": "error",
                                    "text": "The reply is available as text, but audio playback could not be prepared.",
                                })
                            else:
                                _log_voice_event(
                                    "tts_completed",
                                    turn_id,
                                    duration_ms=round((perf_counter() - tts_started_at) * 1000),
                                    audio_bytes=len(audio),
                                )
                                await _send_voice_message(runtime, {
                                    "type": "tts",
                                    "audio": base64.b64encode(audio).decode("ascii"),
                                })
            elif message_type == "appointment_event":
                await manager.broadcast({
                    "type": "appointment_changed",
                    "action": message.get("action"),
                    "appointment": message.get("appointment"),
                })
        except asyncio.CancelledError:
            raise
        except SpeechToTextError as exc:
            await _send_voice_message(runtime, {
                "type": "error",
                "text": str(exc),
                "timestamp": datetime.utcnow().isoformat(),
            })
        except Exception as exc:
            logger.warning(
                "Voice processing failed for session %s: %s",
                session_id,
                type(exc).__name__,
            )
            await _send_voice_message(runtime, {
                "type": "error",
                "text": "The voice service could not process that message. Please try again.",
                "timestamp": datetime.utcnow().isoformat(),
            })
        finally:
            if message_type == "audio" and not runtime.stopping.is_set():
                _log_voice_event(
                    "turn_completed",
                    turn_id,
                    duration_ms=round((perf_counter() - turn_started_at) * 1000),
                )
                await _send_voice_message(runtime, {"type": "turn_complete"})


async def broadcast_voice_appointment_change(action: str, appointment_id: int) -> None:
    db = SessionLocal()
    try:
        item = db.query(Appointment).filter(Appointment.id == appointment_id).first()
        if not item:
            raise RuntimeError(f"Persisted appointment {appointment_id} could not be loaded for notification")
        payload = appointment_payload(item)
    finally:
        db.close()
    await manager.broadcast({"type": "appointment_changed", "action": action, "appointment": payload})


@app.on_event("startup")
def startup() -> None:
    init_db()


@app.on_event("shutdown")
async def shutdown_voice_sessions() -> None:
    sessions = list(active_voice_sessions.items())
    await asyncio.gather(*(runtime.stop() for _, runtime in sessions), return_exceptions=True)
    for session_id, _ in sessions:
        _clear_voice_session_state(session_id)
        _update_call_session(session_id, "ended")
    active_voice_sessions.clear()


def mask_phone(phone: str) -> str:
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) <= 4:
        return "*" * len(digits)
    return f"***-***-{digits[-4:]}"


def appointment_payload(item: Appointment) -> dict:
    return {
        "id": item.id,
        "doctor_id": item.doctor_id,
        "doctor_name": item.doctor.name,
        "specialty": item.doctor.specialty,
        "consultation_duration": item.doctor.consultation_duration,
        "patient_name": item.patient_name,
        "caller_phone": mask_phone(item.caller_phone),
        "consultation_reason": item.consultation_reason,
        "appointment_date": item.appointment_date.isoformat(),
        "start_time": item.start_time.strftime("%H:%M"),
        "end_time": item.end_time.strftime("%H:%M"),
        "status": item.status,
        "can_cancel": (
            item.status == "Confirmed"
            and datetime.combine(item.appointment_date, item.start_time) > datetime.now()
        ),
        "created_at": item.created_at.isoformat(),
    }


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(__import__("sqlalchemy").text("SELECT 1"))
    return {"status": "healthy", "database": "connected", "version": "1.0.0"}


@app.get("/api/clinic/time")
def clinic_time():
    now = datetime.now().astimezone()
    return {"date": now.date().isoformat(), "time": now.strftime("%H:%M"), "timezone": now.tzname()}


@app.get("/api/doctors")
def doctors(specialty: str | None = None, search: str | None = None, db: Session = Depends(get_db)):
    query = db.query(Doctor).filter(Doctor.active.is_(True))
    if specialty:
        query = query.filter(Doctor.specialty.ilike(f"%{specialty}%"))
    if search:
        query = query.filter(Doctor.name.ilike(f"%{search}%"))
    return [{**{c.name: getattr(d, c.name) for c in Doctor.__table__.columns}} for d in query.order_by(Doctor.name).all()]


@app.get("/api/doctors/{doctor_id}")
def doctor_detail(doctor_id: int, db: Session = Depends(get_db)):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(404, "Doctor not found")
    return {c.name: getattr(doctor, c.name) for c in Doctor.__table__.columns}


@app.get("/api/doctors/{doctor_id}/availability")
def doctor_availability(doctor_id: int, appointment_date: date | None = None, db: Session = Depends(get_db)):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id, Doctor.active.is_(True)).first()
    if not doctor:
        raise HTTPException(404, "Doctor not found")
    return availability(db, doctor_name=doctor.name, appointment_date=appointment_date, include_booked=True)


@app.get("/api/appointments", response_model=list[AppointmentOut])
def appointments(status: str | None = None, doctor_id: int | None = None,
                 search: str | None = None, upcoming: bool = False, db: Session = Depends(get_db)):
    query = db.query(Appointment)
    if status:
        query = query.filter(Appointment.status == status)
    if doctor_id:
        query = query.filter(Appointment.doctor_id == doctor_id)
    if search:
        query = query.join(Doctor).filter(Doctor.name.ilike(f"%{search}%"))
    if upcoming:
        today = date.today()
        now = datetime.now().time()
        query = query.filter(
            Appointment.status == "Confirmed",
            or_(
                Appointment.appointment_date > today,
                and_(Appointment.appointment_date == today, Appointment.start_time > now),
            ),
        )
    return [appointment_payload(item) for item in query.order_by(Appointment.appointment_date.desc(), Appointment.start_time.desc()).all()]


@app.get("/api/appointments/{appointment_id}", response_model=AppointmentOut)
def appointment_detail(appointment_id: int, db: Session = Depends(get_db)):
    item = db.query(Appointment).filter(Appointment.id == appointment_id).first()
    if not item:
        raise HTTPException(404, "Appointment not found")
    return appointment_payload(item)


@app.post(
    "/api/appointments",
    status_code=201,
    response_model=AppointmentOut,
    summary="Create a confirmed appointment",
    description=(
        "Requires patient name, a 10–15 digit phone number, consultation reason, "
        "doctor, future date, available slot, and explicit confirmation. "
        "Returns HTTP 409 when the slot is no longer available."
    ),
)
async def create_appointment(payload: AppointmentCreate, db: Session = Depends(get_db)):
    try:
        item = book_appointment(
            db,
            payload.doctor_id,
            payload.appointment_date,
            payload.start_time,
            payload.caller_phone,
            payload.patient_name,
            payload.consultation_reason,
            payload.confirmed,
            payload.slot_id,
        )
    except AppointmentError as exc:
        if exc.code == "invalid_doctor":
            status = 404
        elif exc.code in {"double_booking", "slot_unavailable", "booking_conflict"}:
            status = 409
        else:
            status = 400
        raise HTTPException(status, exc.message)
    await manager.broadcast({"type": "appointment_changed", "action": "booked", "appointment": appointment_payload(item)})
    return appointment_payload(item)


@app.post("/api/appointments/{appointment_id}/cancel")
async def cancel(payload: CancelRequest, appointment_id: int, db: Session = Depends(get_db)):
    item = db.query(Appointment).filter(Appointment.id == appointment_id).first()
    if not item:
        raise HTTPException(404, "Appointment not found")
    if not payload.confirmed:
        raise HTTPException(400, "Explicit confirmation is required before cancellation")
    try:
        item = cancel_appointment(db, appointment_id, payload.caller_phone, True)
    except AppointmentError as exc:
        raise HTTPException(400, exc.message)
    await manager.broadcast({"type": "appointment_changed", "action": "cancelled", "appointment": appointment_payload(item)})
    return appointment_payload(item)


@app.get("/api/dashboard/stats")
def dashboard_stats(db: Session = Depends(get_db)):
    today = date.today()
    return {
        "total_doctors": db.query(Doctor).filter(Doctor.active.is_(True)).count(),
        "todays_appointments": db.query(Appointment).filter(
            Appointment.appointment_date == today, Appointment.status == "Confirmed"
        ).count(),
        "available_slots": len(availability(db, include_booked=False)),
        "completed_appointments": db.query(Appointment).filter(Appointment.status == "Completed").count(),
    }


@app.get("/api/activity")
def activity(db: Session = Depends(get_db)):
    items = db.query(ActivityLog).order_by(ActivityLog.created_at.desc()).limit(12).all()
    return [{"id": i.id, "event_type": i.event_type, "description": i.description,
             "created_at": i.created_at.isoformat()} for i in items]


@app.post("/api/voice/sessions")
def create_voice_session(payload: VoiceSessionCreate, db: Session = Depends(get_db)):
    session_id = str(uuid.uuid4())
    db.add(CallSession(session_id=session_id, status="connecting"))
    db.commit()
    return {"session_id": session_id, "websocket_url": f"/ws/voice/{session_id}",
            "caller_phone": payload.caller_phone}


@app.post("/api/voice/sessions/{session_id}/end")
async def end_voice_session(session_id: str, db: Session = Depends(get_db)):
    item = db.query(CallSession).filter(CallSession.session_id == session_id).first()
    if not item:
        raise HTTPException(404, "Call session not found")
    if item.status != "ended":
        item.status = "ended"
        item.ended_at = datetime.utcnow()
        db.commit()
    runtime = active_voice_sessions.pop(session_id, None)
    if runtime:
        await runtime.stop()
    _clear_voice_session_state(session_id)
    return {"session_id": session_id, "status": "ended"}


@app.get("/api/settings/status")
def settings_status():
    groq_configured = bool(settings.groq_api_key)
    elevenlabs_configured = bool(settings.elevenlabs_api_key)
    return {
        "backend": "online",
        "database": "connected",
        "groq": "configured" if groq_configured else "missing_credentials",
        "stt": "configured" if elevenlabs_configured else "missing_credentials",
        "tts": "configured" if elevenlabs_configured else "missing_credentials",
        "groq_model": settings.groq_model,
        "elevenlabs_stt_model": settings.elevenlabs_stt_model,
        "elevenlabs_tts_model": settings.elevenlabs_tts_model,
    }


@app.websocket("/ws/voice/{session_id}")
async def voice_socket(websocket: WebSocket, session_id: str):
    await manager.connect(websocket)
    runtime = ActiveVoiceSession(websocket, asyncio.get_running_loop())
    if session_id in active_voice_sessions:
        await websocket.close(code=1008, reason="Voice session is already connected")
        manager.disconnect(websocket)
        return
    active_voice_sessions[session_id] = runtime
    try:
        send_greeting = False
        with SessionLocal() as db:
            call_session = db.query(CallSession).filter(CallSession.session_id == session_id).first()
            if not call_session or call_session.status == "ended":
                await runtime.stop()
                return
            send_greeting = call_session.status == "connecting"
            call_session.status = "connected"
            db.commit()

        await _send_voice_message(runtime, {
            "type": "system",
            "text": "Secure voice session connected.",
            "timestamp": datetime.utcnow().isoformat(),
        })
        if send_greeting:
            await _send_initial_greeting(runtime)
        else:
            await _send_voice_message(runtime, {"type": "turn_complete"})
        while not runtime.stopping.is_set():
            frame = await websocket.receive()
            if frame.get("type") == "websocket.disconnect":
                break
            raw = frame.get("text")
            if raw is not None:
                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    await _send_voice_message(runtime, {"type": "error", "text": "Invalid voice message"})
                    continue
            else:
                audio_data = frame.get("bytes", b"")
                if len(audio_data) > MAX_AUDIO_MESSAGE_BYTES:
                    await _send_voice_message(runtime, {
                        "type": "error",
                        "text": "That audio recording is too large. Please try a shorter message.",
                    })
                    continue
                message = {
                    "type": "audio",
                    "mime_type": "audio/webm",
                    "data": base64.b64encode(audio_data).decode("ascii"),
                }

            if not isinstance(message, dict):
                await _send_voice_message(runtime, {"type": "error", "text": "Invalid voice message"})
                continue
            message_type = message.get("type")
            if message_type not in {"caller_transcript", "audio", "appointment_event"}:
                await _send_voice_message(runtime, {"type": "error", "text": "Unsupported voice message"})
                continue
            if len(runtime.processing_tasks) >= 4:
                await _send_voice_message(runtime, {
                    "type": "error",
                    "text": "The assistant is still processing. Please wait before speaking again.",
                })
                continue

            task = asyncio.create_task(_process_voice_message(runtime, session_id, message))
            runtime.processing_tasks.add(task)

            def finish_processing(completed: asyncio.Task) -> None:
                runtime.processing_tasks.discard(completed)
                if not completed.cancelled() and completed.exception():
                    logger.error(
                        "Voice task failed for session %s",
                        session_id,
                        exc_info=(
                            type(completed.exception()),
                            completed.exception(),
                            completed.exception().__traceback__,
                        ),
                    )

            task.add_done_callback(finish_processing)
    except WebSocketDisconnect:
        pass
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Voice socket failed for session %s: %s", session_id, type(exc).__name__)
    finally:
        await runtime.stop()
        if active_voice_sessions.get(session_id) is runtime:
            active_voice_sessions.pop(session_id, None)
        manager.disconnect(websocket)
        _clear_voice_session_state(session_id)
        _update_call_session(session_id, "ended")
