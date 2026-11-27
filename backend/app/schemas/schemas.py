from datetime import date, time
from pydantic import BaseModel, Field, field_validator


def normalize_phone(value: str) -> str:
    digits = "".join(char for char in value if char.isdigit())
    if len(digits) < 10 or len(digits) > 15:
        raise ValueError("Phone number must contain 10 to 15 digits")
    return digits


class DoctorOut(BaseModel):
    id: int
    name: str
    specialty: str
    qualification: str
    experience: str
    consultation_duration: int
    active: bool

    model_config = {"from_attributes": True}


class SlotOut(BaseModel):
    id: int
    doctor_id: int
    appointment_date: date
    start_time: time
    end_time: time
    status: str

    model_config = {"from_attributes": True}


class AppointmentCreate(BaseModel):
    doctor_id: int
    slot_id: int | None = None
    patient_name: str = Field(min_length=2, max_length=120)
    caller_phone: str
    consultation_reason: str = Field(min_length=1, max_length=500)
    appointment_date: date
    start_time: time
    confirmed: bool = False

    @field_validator("patient_name", "consultation_reason")
    @classmethod
    def nonempty_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("This field cannot be empty")
        return normalized

    @field_validator("caller_phone")
    @classmethod
    def valid_phone(cls, value: str) -> str:
        return normalize_phone(value)


class AppointmentOut(BaseModel):
    id: int
    doctor_id: int
    doctor_name: str
    specialty: str
    consultation_duration: int
    patient_name: str | None
    caller_phone: str
    consultation_reason: str | None
    appointment_date: date
    start_time: time
    end_time: time
    status: str
    can_cancel: bool
    created_at: str

    model_config = {"from_attributes": True}


class CancelRequest(BaseModel):
    confirmed: bool = False
    caller_phone: str

    @field_validator("caller_phone")
    @classmethod
    def valid_cancel_phone(cls, value: str) -> str:
        return normalize_phone(value)


class VoiceSessionCreate(BaseModel):
    caller_phone: str | None = None
