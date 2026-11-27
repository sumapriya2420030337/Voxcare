import asyncio
import json
import logging
import re
from datetime import date, time
from collections.abc import Awaitable, Callable
import httpx
from groq import AsyncGroq
from app.core.config import settings
from app.database.database import SessionLocal
from app.models.models import Appointment, Doctor
from app.schemas.schemas import normalize_phone
from app.services.appointment_service import (
    AppointmentError,
    appointments_for_phone,
    availability,
    book_appointment,
    cancel_appointment,
    preview_appointment,
)

logger = logging.getLogger(__name__)
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MIN_AUDIO_BYTES = 512
STT_MAX_ATTEMPTS = 3
SUPPORTED_AUDIO_TYPES = {
    "audio/webm": ("webm", b"\x1a\x45\xdf\xa3"),
    "audio/ogg": ("ogg", b"OggS"),
    "audio/wav": ("wav", b"RIFF"),
    "audio/x-wav": ("wav", b"RIFF"),
    "audio/mpeg": ("mp3", b""),
    "audio/mp3": ("mp3", b""),
    "audio/mp4": ("mp4", b""),
}


class SpeechToTextError(RuntimeError):
    """A safe, user-facing speech recognition failure."""


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_doctor_availability",
            "description": "Check available doctor appointment slots.",
            "parameters": {
                "type": "object",
                "properties": {
                    "doctor_name": {"type": "string"},
                    "specialty": {"type": "string"},
                    "appointment_date": {"type": "string", "format": "date"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": "With confirmed=false, prepare and validate a booking preview without saving it. Book only after explicit confirmation of that exact preview.",
            "parameters": {
                "type": "object",
                "properties": {
                    "doctor_id": {"type": "integer"},
                    "slot_id": {"type": "integer"},
                    "patient_name": {"type": "string"},
                    "caller_phone": {"type": "string"},
                    "consultation_reason": {"type": "string"},
                    "appointment_date": {"type": "string", "format": "date"},
                    "start_time": {"type": "string"},
                    "confirmed": {"type": "boolean"},
                },
                "required": [
                    "doctor_id", "slot_id", "patient_name", "caller_phone",
                    "consultation_reason", "appointment_date", "start_time", "confirmed",
                ],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_appointment",
            "description": "With confirmed=false, look up appointments for the caller's phone and return candidate details without changing records. Cancel only with confirmed=true after the caller confirms the selected appointment.",
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {"type": "integer"},
                    "caller_phone": {"type": "string"},
                    "confirmed": {"type": "boolean"},
                },
                "required": ["caller_phone", "confirmed"],
            },
        },
    },
]


SYSTEM_PROMPT = """You are VoxCare, a friendly, professional AI receptionist for a medical clinic.
Ask one question at a time. Be warm, clear and concise. Identify the caller only by a phone number they provide.
Before booking or cancelling, read the caller's phone number back digit by digit and obtain a separate explicit confirmation that the number is correct.
For booking, collect the patient's full name, phone number, consultation reason, requested doctor or specialty, date, and time. Confirm the phone number before checking actual availability; never invent a doctor or slot.
After the number is confirmed, check availability. Before replying with an appointment summary, you must call book_appointment with confirmed=false to get a validated backend preview. Do not draft or invent the summary yourself; repeat only the returned preview, then ask for separate explicit appointment confirmation.
Only after the caller clearly confirms that exact summary should you proceed; the system independently verifies each confirmation and the slot before saving.
For cancellation, confirm the phone number before looking up appointments. Then call cancel_appointment with confirmed=false and no appointment_id to find matches without changing records. If multiple match, ask which appointment. Read the selected appointment back and ask for separate cancellation confirmation.
Never say an appointment was booked or cancelled unless the backend confirms success.
Never invent doctors or slots. Never provide diagnosis or treatment advice. For emergencies, redirect to emergency services.
Use exactly the available tools for availability, booking and cancellation."""


def register_pipecat_tools(llm) -> list:
    """Register the appointment tools on a Pipecat LLM service and return their schemas."""
    from pipecat.adapters.llm.schemas.function_schema import FunctionSchema

    async def handle_tool(params) -> None:
        session_id = str(id(params.pipeline_worker))
        messages = getattr(params.context, "messages", [])
        caller_text = next(
            (
                message.get("content", "")
                for message in reversed(messages)
                if isinstance(message, dict) and message.get("role") == "user"
            ),
            "",
        )
        if not isinstance(caller_text, str):
            caller_text = ""
        pending = voice_pending_actions.get(session_id)
        result = None
        if pending and pending["tool_name"] == params.function_name:
            result = advance_pending_voice_action(session_id, caller_text)
        elif not pending:
            phone = _confirmed_phone_from_history(messages, caller_text)
            if phone:
                voice_confirmed_phones[session_id] = phone
        if result is None:
            result = execute_session_tool(params.function_name, dict(params.arguments), session_id)
        await params.result_callback(result)

    schema_definitions = {
        "check_doctor_availability": (
            "Find matching active doctors and their actual available slots.",
            {
                "doctor_name": {"type": "string", "description": "Doctor name or partial name"},
                "specialty": {"type": "string", "description": "Specialty or partial specialty"},
                "appointment_date": {"type": "string", "format": "date"},
            },
            [],
        ),
        "book_appointment": (
            "With confirmed=false, prepare and validate a booking preview without saving it. Book only after the caller explicitly confirms that exact preview.",
            {
                "doctor_id": {"type": "integer"},
                "slot_id": {"type": "integer"},
                "patient_name": {"type": "string"},
                "caller_phone": {"type": "string"},
                "consultation_reason": {"type": "string"},
                "appointment_date": {"type": "string", "format": "date"},
                "start_time": {"type": "string"},
                "confirmed": {"type": "boolean"},
            },
            [
                "doctor_id", "slot_id", "patient_name", "caller_phone",
                "consultation_reason", "appointment_date", "start_time", "confirmed",
            ],
        ),
        "cancel_appointment": (
            "With confirmed=false, look up appointments for the caller's phone and return candidate details without changing records. Cancel only with confirmed=true after the caller confirms the selected appointment.",
            {
                "appointment_id": {"type": "integer"},
                "caller_phone": {"type": "string"},
                "confirmed": {"type": "boolean"},
            },
            ["caller_phone", "confirmed"],
        ),
    }
    schemas = []
    for name, (description, properties, required) in schema_definitions.items():
        llm.register_function(name, handle_tool)
        schemas.append(FunctionSchema(name, description, properties, required, handler=handle_tool))
    return schemas


def build_pipecat_services(aiohttp_session):
    """Build the current Pipecat service objects for Groq, ElevenLabs and Silero VAD."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.services.elevenlabs.stt import ElevenLabsSTTService, ElevenLabsSTTSettings
    from pipecat.services.elevenlabs.tts import ElevenLabsTTSService, ElevenLabsTTSSettings
    from pipecat.services.groq.llm import GroqLLMService, GroqLLMSettings

    stt = ElevenLabsSTTService(
        api_key=settings.elevenlabs_api_key,
        aiohttp_session=aiohttp_session,
        model=settings.elevenlabs_stt_model,
        settings=ElevenLabsSTTSettings(model=settings.elevenlabs_stt_model),
    ) if settings.elevenlabs_api_key else None
    tts = ElevenLabsTTSService(
        api_key=settings.elevenlabs_api_key,
        voice_id=settings.elevenlabs_voice_id,
        model=settings.elevenlabs_tts_model,
        settings=ElevenLabsTTSSettings(
            model=settings.elevenlabs_tts_model,
            voice=settings.elevenlabs_voice_id,
        ),
    ) if settings.elevenlabs_api_key else None
    llm = GroqLLMService(
        api_key=settings.groq_api_key,
        settings=GroqLLMSettings(
            model=settings.groq_model,
            system_instruction=SYSTEM_PROMPT,
        ),
    ) if settings.groq_api_key else None
    tools = register_pipecat_tools(llm) if llm else []
    vad = SileroVADAnalyzer()
    return {"vad": vad, "stt": stt, "llm": llm, "tts": tts, "tools": tools}


def _audio_extension(audio_bytes: bytes, mime_type: str) -> tuple[str, str]:
    normalized_type = mime_type.split(";", 1)[0].strip().lower()
    audio_format = SUPPORTED_AUDIO_TYPES.get(normalized_type)
    if not audio_format:
        raise SpeechToTextError("This audio format is not supported. Please try again.")

    extension, signature = audio_format
    if signature and not audio_bytes.startswith(signature):
        raise SpeechToTextError("The audio recording is incomplete. Please try speaking again.")
    if normalized_type == "audio/wav" and audio_bytes[8:12] != b"WAVE":
        raise SpeechToTextError("The audio recording is incomplete. Please try speaking again.")
    if normalized_type in {"audio/mpeg", "audio/mp3"} and not (
        audio_bytes.startswith(b"ID3")
        or (len(audio_bytes) > 1 and audio_bytes[0] == 0xFF and audio_bytes[1] & 0xE0 == 0xE0)
    ):
        raise SpeechToTextError("The audio recording is incomplete. Please try speaking again.")
    if normalized_type == "audio/mp4" and b"ftyp" not in audio_bytes[:16]:
        raise SpeechToTextError("The audio recording is incomplete. Please try speaking again.")
    return normalized_type, extension


def _elevenlabs_error_details(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = response.text
    if isinstance(body, dict):
        detail = body.get("detail", body)
        if isinstance(detail, dict):
            fields = (
                detail.get("type"),
                detail.get("code"),
                detail.get("message"),
                detail.get("status"),
                detail.get("request_id"),
                detail.get("param"),
            )
            return " ".join(str(field) for field in fields if field)[:500]
        return str(detail)[:500]
    return str(body)[:500]


async def speech_to_text(audio_bytes: bytes, mime_type: str = "audio/webm") -> str:
    if not settings.elevenlabs_api_key:
        raise SpeechToTextError("Speech recognition is not configured. Please use chat instead.")
    if not audio_bytes or len(audio_bytes) < MIN_AUDIO_BYTES:
        raise SpeechToTextError("That recording was too short. Please speak for a moment and try again.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise SpeechToTextError("That recording is too large. Please try a shorter message.")

    normalized_type, extension = _audio_extension(audio_bytes, mime_type)
    async with httpx.AsyncClient(timeout=30) as client:
        for attempt in range(STT_MAX_ATTEMPTS):
            try:
                response = await client.post(
                    "https://api.elevenlabs.io/v1/speech-to-text",
                    headers={"xi-api-key": settings.elevenlabs_api_key},
                    data={"model_id": settings.elevenlabs_stt_model},
                    files={"file": (f"caller.{extension}", audio_bytes, normalized_type)},
                )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt + 1 < STT_MAX_ATTEMPTS:
                    await asyncio.sleep(0.25 * (2 ** attempt))
                    continue
                logger.warning("ElevenLabs STT network failure after %s attempts: %s", STT_MAX_ATTEMPTS, type(exc).__name__)
                raise SpeechToTextError("Speech recognition is temporarily unavailable. Please try again.") from exc

            if response.status_code == 429 or response.status_code >= 500:
                if attempt + 1 < STT_MAX_ATTEMPTS:
                    await asyncio.sleep(0.25 * (2 ** attempt))
                    continue

            if response.is_error:
                details = _elevenlabs_error_details(response).replace(
                    settings.elevenlabs_api_key,
                    "[REDACTED]",
                )
                logger.warning(
                    "ElevenLabs STT rejected audio status=%s model=%s details=%s",
                    response.status_code,
                    settings.elevenlabs_stt_model,
                    details,
                )
                if response.status_code == 429 or response.status_code >= 500:
                    raise SpeechToTextError(
                        "Speech recognition is temporarily unavailable. Please try again."
                    )
                raise SpeechToTextError(
                    "I couldn't understand that audio. Please try speaking again."
                )

            try:
                result = response.json()
            except ValueError as exc:
                raise SpeechToTextError("Speech recognition returned an invalid response. Please try again.") from exc
            transcript = result.get("text", "")
            return transcript.strip() if isinstance(transcript, str) else ""

    raise SpeechToTextError("Speech recognition is temporarily unavailable. Please try again.")


async def text_to_speech(text: str) -> bytes:
    if not settings.elevenlabs_api_key:
        raise RuntimeError("ElevenLabs credentials are not configured")
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{settings.elevenlabs_voice_id}",
            headers={"xi-api-key": settings.elevenlabs_api_key, "accept": "audio/mpeg"},
            json={"text": text, "model_id": settings.elevenlabs_tts_model,
                  "voice_settings": {"stability": 0.45, "similarity_boost": 0.75}},
        )
        if response.is_error:
            details = _elevenlabs_error_details(response).replace(
                settings.elevenlabs_api_key,
                "[REDACTED]",
            )
            logger.warning(
                "ElevenLabs TTS request failed status=%s model=%s details=%s",
                response.status_code,
                settings.elevenlabs_tts_model,
                details,
            )
        response.raise_for_status()
        return response.content


def execute_tool(name: str, arguments: dict) -> dict:
    db = SessionLocal()
    try:
        if name == "check_doctor_availability":
            from datetime import date
            appointment_date = date.fromisoformat(arguments["appointment_date"]) if arguments.get("appointment_date") else None
            doctors = db.query(Doctor).filter(Doctor.active.is_(True))
            if arguments.get("doctor_name"):
                doctors = doctors.filter(Doctor.name.ilike(f"%{arguments['doctor_name']}%"))
            if arguments.get("specialty"):
                doctors = doctors.filter(Doctor.specialty.ilike(f"%{arguments['specialty']}%"))
            matches = doctors.order_by(Doctor.name).all()
            slots = availability(
                db,
                arguments.get("doctor_name"),
                arguments.get("specialty"),
                appointment_date,
                include_booked=False,
            )
            return {
                "doctors": [{
                    "doctor_id": doctor.id,
                    "doctor_name": doctor.name,
                    "specialty": doctor.specialty,
                    "qualification": doctor.qualification,
                    "experience": doctor.experience,
                    "consultation_duration": doctor.consultation_duration,
                } for doctor in matches],
                "slots": slots,
            }
        if name == "book_appointment":
            from datetime import date, time
            booking_details = (
                int(arguments["doctor_id"]),
                date.fromisoformat(arguments["appointment_date"]),
                time.fromisoformat(arguments["start_time"]),
                arguments["caller_phone"],
                arguments["patient_name"],
                arguments["consultation_reason"],
                int(arguments["slot_id"]),
            )
            if not arguments.get("confirmed"):
                return {
                    "success": False,
                    "code": "confirmation_required",
                    "appointment": preview_appointment(db, *booking_details),
                }
            item = book_appointment(
                db,
                *booking_details[:6],
                confirmed=True,
                slot_id=booking_details[6],
            )
            persisted = db.query(type(item)).filter(type(item).id == item.id).first()
            if not persisted:
                return {"success": False, "error": "The appointment could not be verified after saving"}
            return {
                "success": True,
                "action": "booked",
                "appointment_id": persisted.id,
                "doctor_name": persisted.doctor.name,
                "patient_name": persisted.patient_name,
                "consultation_reason": persisted.consultation_reason,
                "appointment_date": persisted.appointment_date.isoformat(),
                "start_time": persisted.start_time.strftime("%H:%M"),
                "end_time": persisted.end_time.strftime("%H:%M"),
            }
        if name == "cancel_appointment":
            phone = arguments["caller_phone"]
            if not arguments.get("appointment_id"):
                matches = appointments_for_phone(db, phone)
                if len(matches) > 1:
                    return {"success": False, "code": "appointment_selection_required", "appointments": [{
                        "appointment_id": item.id,
                        "doctor_name": item.doctor.name,
                        "specialty": item.doctor.specialty,
                        "appointment_date": item.appointment_date.isoformat(),
                        "start_time": item.start_time.strftime("%H:%M"),
                    } for item in matches]}
                if not matches:
                    return {"success": False, "code": "appointment_not_found", "error": "No confirmed appointment matches that phone number"}
                appointment_id = matches[0].id
            else:
                appointment_id = int(arguments["appointment_id"])
            if not arguments.get("confirmed"):
                appointment = db.query(Appointment).filter(
                    Appointment.id == appointment_id,
                    Appointment.caller_phone == phone,
                    Appointment.status == "Confirmed",
                ).first()
                if not appointment:
                    return {"success": False, "code": "appointment_not_found", "error": "No confirmed appointment matches those details"}
                return {
                    "success": False,
                    "code": "confirmation_required",
                    "appointment": {
                        "appointment_id": appointment.id,
                        "caller_phone": appointment.caller_phone,
                        "doctor_name": appointment.doctor.name,
                        "specialty": appointment.doctor.specialty,
                        "appointment_date": appointment.appointment_date.isoformat(),
                        "start_time": appointment.start_time.strftime("%H:%M"),
                    },
                }
            item = cancel_appointment(
                db, appointment_id, phone, bool(arguments.get("confirmed")),
            )
            persisted = db.query(type(item)).filter(type(item).id == item.id).first()
            if not persisted or persisted.status != "Cancelled":
                return {"success": False, "error": "The cancellation could not be verified after saving"}
            return {
                "success": True,
                "action": "cancelled",
                "appointment_id": persisted.id,
                "doctor_name": persisted.doctor.name,
                "appointment_date": persisted.appointment_date.isoformat(),
                "start_time": persisted.start_time.strftime("%H:%M"),
                "status": persisted.status,
            }
        return {"error": "Unknown tool"}
    except AppointmentError as exc:
        return {"success": False, "code": exc.code, "error": exc.message}
    except (KeyError, TypeError, ValueError):
        return {
            "success": False,
            "code": "invalid_arguments",
            "error": "Required appointment details are missing or invalid",
        }
    finally:
        db.close()


voice_conversations: dict[str, list[dict]] = {}
voice_pending_actions: dict[str, dict] = {}
voice_confirmed_phones: dict[str, str] = {}


def _is_explicit_confirmation(text: str) -> bool:
    normalized = re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()
    return normalized in {
        "yes",
        "yes please",
        "yes i confirm",
        "yes thats correct",
        "yes that is correct",
        "yes that number is correct",
        "yes thats right",
        "yes that is right",
        "yes thats my number",
        "yes that is my number",
        "thats correct",
        "that is correct",
        "correct",
        "confirm",
        "confirmed",
        "book it",
        "please book it",
        "go ahead",
        "please proceed",
        "proceed",
        "yes cancel it",
        "cancel it",
        "please cancel it",
    }


def _is_explicit_rejection(text: str) -> bool:
    normalized = re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()
    return normalized in {
        "no",
        "no thanks",
        "do not book",
        "dont book",
        "do not cancel",
        "dont cancel",
    }


def _confirmed_phone_from_history(messages: list, caller_text: str) -> str | None:
    if not _is_explicit_confirmation(caller_text):
        return None
    caller_index = next(
        (index for index in range(len(messages) - 1, -1, -1)
         if isinstance(messages[index], dict) and messages[index].get("role") == "user"),
        len(messages),
    )
    assistant_text = next(
        (
            message.get("content", "")
            for message in reversed(messages[:caller_index])
            if isinstance(message, dict) and message.get("role") == "assistant"
        ),
        "",
    )
    if not isinstance(assistant_text, str) or not re.search(r"\bphone(?: number)?\b", assistant_text, re.I):
        return None
    if not re.search(r"\b(correct|right|confirm)\b", assistant_text, re.I):
        return None
    match = re.search(
        r"\bphone(?: number)?\b[^0-9+]*([+]?\d[\d\s().\u00a0\u202f+-]{8,}\d)",
        assistant_text,
        re.I,
    )
    if not match:
        return None
    try:
        return normalize_phone(match.group(1))
    except ValueError:
        return None


def execute_session_tool(name: str, arguments: dict, session_id: str | None) -> dict:
    if name not in {"book_appointment", "cancel_appointment"}:
        return execute_tool(name, arguments)

    safe_arguments = dict(arguments)
    if not session_id:
        return {
            "success": False,
            "code": "session_required",
            "error": "A voice session is required to confirm appointment changes.",
        }
    try:
        safe_arguments["caller_phone"] = normalize_phone(safe_arguments["caller_phone"])
    except (KeyError, TypeError, ValueError):
        return {
            "success": False,
            "code": "invalid_arguments",
            "error": "A valid caller phone number is required.",
        }

    pending = voice_pending_actions.get(session_id)
    if pending:
        if pending["tool_name"] != name or pending["stage"] != "appointment_selection":
            return _pending_action_response(pending)
        if name != "cancel_appointment":
            return _pending_action_response(pending)
        if safe_arguments["caller_phone"] != pending["arguments"]["caller_phone"]:
            return {
                "success": False,
                "code": "caller_mismatch",
                "error": "The selected appointment must belong to the confirmed caller.",
            }
        try:
            selected_id = int(safe_arguments["appointment_id"])
        except (KeyError, TypeError, ValueError):
            return _pending_action_response(pending)
        if selected_id not in {item["appointment_id"] for item in pending.get("candidates", [])}:
            return _pending_action_response(pending)
        pending["arguments"]["appointment_id"] = selected_id
        safe_arguments = dict(pending["arguments"])

    safe_arguments["confirmed"] = False
    if pending:
        result = execute_tool(name, safe_arguments)
    elif voice_confirmed_phones.get(session_id) == safe_arguments["caller_phone"]:
        voice_confirmed_phones.pop(session_id, None)
        result = execute_tool(name, safe_arguments)
    else:
        voice_confirmed_phones.pop(session_id, None)
        result = {
            "success": False,
            "code": "phone_confirmation_required",
            "caller_phone": safe_arguments["caller_phone"],
        }
    if result.get("code") == "phone_confirmation_required":
        voice_pending_actions[session_id] = {
            "tool_name": name,
            "stage": "phone_confirmation",
            "arguments": safe_arguments,
        }
    elif result.get("code") == "appointment_selection_required":
        result["caller_phone"] = safe_arguments["caller_phone"]
        voice_pending_actions[session_id] = {
            "tool_name": name,
            "stage": "appointment_selection",
            "arguments": safe_arguments,
            "candidates": result["appointments"],
        }
    elif result.get("code") == "confirmation_required":
        voice_pending_actions[session_id] = {
            "tool_name": name,
            "stage": "appointment_confirmation",
            "arguments": safe_arguments,
            "summary": result,
        }
    elif result.get("code") in {"appointment_not_found", "slot_unavailable"}:
        voice_pending_actions.pop(session_id, None)
    return result


def _pending_action_response(pending: dict) -> dict:
    if pending["stage"] == "phone_confirmation":
        return {
            "success": False,
            "code": "phone_confirmation_required",
            "caller_phone": pending["arguments"]["caller_phone"],
        }
    if pending["stage"] == "appointment_selection":
        return {
            "success": False,
            "code": "appointment_selection_required",
            "caller_phone": pending["arguments"]["caller_phone"],
            "appointments": pending.get("candidates", []),
        }
    return pending["summary"]


def advance_pending_voice_action(session_id: str | None, caller_text: str) -> dict | None:
    if not session_id:
        return None

    pending = voice_pending_actions.get(session_id)
    if pending is None:
        return None

    if _is_explicit_rejection(caller_text):
        voice_pending_actions.pop(session_id, None)
        return {
            "success": False,
            "code": "user_rejected",
            "error": "The caller declined. No appointment was changed.",
        }
    if not _is_explicit_confirmation(caller_text):
        return None

    if pending["stage"] == "phone_confirmation":
        arguments = dict(pending["arguments"])
        arguments["confirmed"] = False
        result = execute_tool(pending["tool_name"], arguments)
        if result.get("code") == "confirmation_required":
            pending["stage"] = "appointment_confirmation"
            pending["summary"] = result
        elif result.get("code") == "appointment_selection_required":
            pending["stage"] = "appointment_selection"
            result["caller_phone"] = arguments["caller_phone"]
            pending["candidates"] = result["appointments"]
        else:
            voice_pending_actions.pop(session_id, None)
        return result

    if pending["stage"] == "appointment_confirmation":
        voice_pending_actions.pop(session_id, None)
        arguments = dict(pending["arguments"])
        arguments["confirmed"] = True
        return execute_tool(pending["tool_name"], arguments)

    return None


def confirm_pending_voice_action(session_id: str | None, caller_text: str) -> dict | None:
    return advance_pending_voice_action(session_id, caller_text)


def _confirmed_action_reply(result: dict) -> str:
    if result.get("code") == "user_rejected":
        return "Understood. I made no changes to the appointment."
    if not result.get("success"):
        reason = result.get("error", "The requested change could not be completed.")
        if result.get("code") in {"slot_unavailable", "double_booking", "booking_conflict"}:
            return f"I could not book that slot because {reason}. No appointment was created. I can check other available times."
        return f"I could not complete that request: {reason} No appointment was changed."

    if result.get("action") == "booked":
        return (
            f"Your appointment is confirmed. Confirmation number {result['appointment_id']}: "
            f"{result['patient_name']} with {result['doctor_name']} on "
            f"{result['appointment_date']} at {result['start_time']}. "
            f"Reason: {result['consultation_reason']}."
        )
    return (
        f"Appointment {result['appointment_id']} with {result['doctor_name']} on "
        f"{result['appointment_date']} at {result['start_time']} has been cancelled."
    )


def _tool_action_reply(name: str, result: dict) -> str:
    if result.get("code") == "phone_confirmation_required":
        phone_readback = " ".join(result["caller_phone"])
        return (
            f"I heard phone number {phone_readback}. Is that correct? "
            "I will continue only after you confirm."
        )
    if result.get("code") == "confirmation_required" and name == "book_appointment":
        appointment = result["appointment"]
        appointment_date = date.fromisoformat(appointment["appointment_date"])
        appointment_time = time.fromisoformat(appointment["start_time"])
        phone_readback = " ".join(appointment["caller_phone"])
        return (
            f"I have not booked this yet. Please confirm: {appointment['patient_name']}, phone number "
            f"{phone_readback}, consultation for {appointment['consultation_reason']}, with "
            f"{appointment['doctor_name']} ({appointment['specialty']}) on "
            f"{appointment_date.strftime('%A, %B %d')} at {appointment_time.strftime('%I:%M %p')}. "
            "Would you like me to book it?"
        )
    if result.get("code") == "confirmation_required" and name == "cancel_appointment":
        appointment = result["appointment"]
        appointment_date = date.fromisoformat(appointment["appointment_date"])
        appointment_time = time.fromisoformat(appointment["start_time"])
        phone_readback = " ".join(appointment["caller_phone"])
        return (
            f"I found the appointment for phone number {phone_readback}: "
            f"appointment {appointment['appointment_id']} with {appointment['doctor_name']} "
            f"({appointment['specialty']}) on {appointment_date.strftime('%A, %B %d')} at "
            f"{appointment_time.strftime('%I:%M %p')}. It has not been cancelled. "
            "Would you like me to cancel it?"
        )
    if result.get("code") == "appointment_selection_required":
        options = result.get("appointments", [])
        details = "; ".join(
            f"appointment {item['appointment_id']} with {item['doctor_name']} on "
            f"{item['appointment_date']} at {item['start_time']}"
            for item in options
        )
        phone_readback = " ".join(result.get("caller_phone", ""))
        return f"I found multiple appointments for phone number {phone_readback}: {details}. Which one would you like to cancel?"
    if result.get("code") == "user_rejected":
        return "Understood. I made no changes to the appointment."
    error = result.get("error", "The requested appointment change could not be completed.")
    if name == "book_appointment":
        return f"I could not book that appointment: {error}. No appointment was created."
    return f"I could not cancel that appointment: {error}. No appointment was changed."


async def process_text_with_groq(
    text: str,
    session_id: str | None = None,
    on_appointment_change: Callable[[str, int], Awaitable[None]] | None = None,
) -> str:
    if not settings.groq_api_key:
        raise RuntimeError("Groq credentials are not configured")
    client = AsyncGroq(api_key=settings.groq_api_key)

    async def run_completion() -> tuple[str, list[tuple[str, int]]]:
        messages = voice_conversations.setdefault(session_id, []) if session_id else []
        if not messages:
            messages.append({"role": "system", "content": SYSTEM_PROMPT})
        pending_before_confirmation = voice_pending_actions.get(session_id) if session_id else None
        messages.append({"role": "user", "content": text})
        if session_id and pending_before_confirmation is None:
            if _is_explicit_rejection(text):
                voice_confirmed_phones.pop(session_id, None)
            else:
                phone = _confirmed_phone_from_history(messages, text)
                if phone:
                    voice_confirmed_phones[session_id] = phone
        changes: list[tuple[str, int]] = []
        confirmed_action = advance_pending_voice_action(session_id, text)
        if confirmed_action is not None:
            if confirmed_action.get("success") and confirmed_action.get("action") in {"booked", "cancelled"}:
                changes.append((confirmed_action["action"], int(confirmed_action["appointment_id"])))
            tool_name = pending_before_confirmation["tool_name"] if pending_before_confirmation else ""
            if confirmed_action.get("code") in {
                "phone_confirmation_required",
                "confirmation_required",
                "appointment_selection_required",
                "user_rejected",
            }:
                reply = _tool_action_reply(tool_name, confirmed_action)
            else:
                reply = _confirmed_action_reply(confirmed_action)
            messages.append({"role": "assistant", "content": reply})
            return reply, changes

        if session_id and session_id in voice_pending_actions and _is_explicit_rejection(text):
            voice_pending_actions.pop(session_id, None)
            reply = "Understood. I made no changes to the appointment."
            messages.append({"role": "assistant", "content": reply})
            return reply, changes

        for _ in range(4):
            completion = await client.chat.completions.create(
                model=settings.groq_model,
                messages=messages,
                tools=TOOLS,
                tool_choice="auto",
            )
            response_message = completion.choices[0].message
            tool_calls = getattr(response_message, "tool_calls", None)
            if not tool_calls:
                reply = response_message.content or ""
                if session_id:
                    messages.append({"role": "assistant", "content": reply})
                return reply, changes

            tool_messages = []
            action_results = []
            for tool_call in tool_calls:
                arguments = json.loads(tool_call.function.arguments or "{}")
                tool_name = tool_call.function.name
                result = execute_session_tool(tool_name, arguments, session_id)
                if result.get("success") and result.get("action") in {"booked", "cancelled"}:
                    changes.append((result["action"], int(result["appointment_id"])))
                    action_results.append((tool_name, result))
                elif tool_name in {"book_appointment", "cancel_appointment"}:
                    action_results.append((tool_name, result))
                tool_messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": json.dumps(result),
                })
            messages.append({"role": "assistant", "content": response_message.content, "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.function.name, "arguments": call.function.arguments},
                }
                for call in tool_calls
            ]})
            messages.extend(tool_messages)
            for tool_name, result in action_results:
                if result.get("success"):
                    reply = _confirmed_action_reply(result)
                else:
                    reply = _tool_action_reply(tool_name, result)
                messages.append({"role": "assistant", "content": reply})
                return reply, changes

        reply = "I could not complete that request. No appointment was changed; please try again with the doctor and date."
        if session_id:
            messages.append({"role": "assistant", "content": reply})
        return reply, changes

    try:
        reply, changes = await run_completion()
        if on_appointment_change:
            for action, appointment_id in changes:
                await on_appointment_change(action, appointment_id)
        return reply
    finally:
        await client.close()
