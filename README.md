# VoxCare – AI-Powered Doctor Appointment Assistant

VoxCare is an AI-powered doctor appointment assistant that enables patients to interact with an AI receptionist through text and voice to explore doctors, check appointment availability, and manage appointments.

Built with **React, FastAPI, Groq, ElevenLabs, and SQLite**, VoxCare combines conversational AI, speech processing, and appointment-management workflows into a unified application.

The platform provides a dashboard for managing doctors and appointments, a text-based AI receptionist, and a voice assistant that supports natural spoken conversations.

## Features

### AI-Powered Conversational Assistant
- Text-based conversations with an AI receptionist.
- Voice-based interaction through the browser microphone.
- Groq-powered conversational reasoning and function calling.
- Context-aware appointment assistance.
- Shared backend tools for text and voice interactions.

### Doctor Discovery and Availability
- Browse available doctors.
- View doctor-specific information.
- Check date-specific appointment availability.
- Generate appointment slots based on clinic schedules and consultation durations.

### Appointment Management
- Book appointments through the dashboard or conversational assistant.
- Review appointment details before confirmation.
- Cancel existing appointments with confirmation.
- View appointment history.
- Display masked patient phone numbers.
- Prevent duplicate confirmed bookings through database constraints.

### Voice Assistant
- Browser-based microphone recording.
- Speech-to-text using ElevenLabs.
- AI-powered conversational processing using Groq.
- Text-to-speech responses using ElevenLabs.
- Automatic assistant greeting when a voice session starts.
- Real-time conversation updates through WebSockets.
- Audio playback and recording-state management.
- Text fallback when speech synthesis is unavailable.

### Backend and Data Management
- FastAPI REST API and WebSocket communication.
- SQLite persistence using SQLAlchemy.
- Session-scoped conversation state.
- Appointment validation and confirmation workflows.
- Database migration support.
- Sanitized voice diagnostics and provider error logging.

---

## Technology Stack

| Component | Technologies |
|---|---|
| Frontend | React, TypeScript, Vite |
| Backend | Python, FastAPI |
| Database | SQLite |
| ORM | SQLAlchemy |
| AI / LLM | Groq API |
| LLM Model | `openai/gpt-oss-120b` |
| Speech-to-Text | ElevenLabs Scribe v2 |
| Text-to-Speech | ElevenLabs Flash v2.5 |
| Communication | REST API, WebSockets |
| Testing | Pytest, Vitest |
| Voice Framework Configuration | Pipecat 1.17 |

## System Architecture

The application uses a React frontend connected to a FastAPI backend through REST APIs and WebSockets.

The backend coordinates conversational processing, speech services, appointment validation, and database operations.

```mermaid
flowchart TD
    A[React + TypeScript Dashboard] --> B[FastAPI Backend]

    A -->|REST API| B
    A <-->|WebSocket| B

    B --> C[Conversation Management]
    C --> D[Groq LLM]
    D --> E[Function Calling]

    E --> F[Doctor Availability]
    E --> G[Appointment Booking]
    E --> H[Appointment Cancellation]

    B <--> I[ElevenLabs STT / TTS]
    F --> J[(SQLite Database)]
    G --> J
    H --> J
```

### Voice Conversation Workflow

1. The user starts a voice session from the dashboard.
2. The backend establishes a session-specific WebSocket connection.
3. The assistant sends an initial greeting.
4. The user clicks **Speak** and grants microphone access.
5. The browser records the user's speech.
6. The completed audio recording is transmitted to the backend.
7. ElevenLabs converts the audio into text.
8. Groq processes the recognized message and determines whether a registered function needs to be called.
9. The backend executes the relevant appointment-management operation when appropriate.
10. ElevenLabs generates the assistant's spoken response.
11. The frontend displays the conversation and plays the generated audio.

The same WebSocket conversation infrastructure also supports text-based interactions.

---

## Requirements

- Windows 10/11
- Node.js 20 or later
- Python 3.12
- npm
- Groq API key
- ElevenLabs API key

## Getting Started

### 1. Clone the Repository

```powershell
git clone https://github.com/sumapriya2420030337/Voxcare.git
cd Voxcare
```

### 2. Set Up the Backend

Navigate to the backend directory:

```powershell
cd backend
```

Create a Python virtual environment:

```powershell
py -3.12 -m venv .venv
```

Activate the environment:

```powershell
.\.venv\Scripts\Activate.ps1
```

Install the dependencies:

```powershell
pip install -r requirements.txt
```

Create the environment configuration file:

```powershell
copy .env.example .env
```

### 3. Configure Environment Variables

Open `backend/.env` and add your API credentials:

```env
GROQ_API_KEY=your_groq_key
GROQ_MODEL=openai/gpt-oss-120b

ELEVENLABS_API_KEY=your_elevenlabs_key
ELEVENLABS_STT_MODEL=scribe_v2
ELEVENLABS_TTS_MODEL=eleven_flash_v2_5
ELEVENLABS_VOICE_ID=21m00Tcm4TlvDq8ikWAM

DATABASE_URL=sqlite:///./voxcare.db
CORS_ORIGINS=http://localhost:5173
```

Replace the placeholder API keys with your own credentials.

**Important:** Never commit `.env` files or expose API credentials in the repository.

### 4. Set Up the Frontend

Open a separate terminal from the project root:

```powershell
cd frontend
```

Install frontend dependencies:

```powershell
npm install
```

---

## Running the Application

Run the backend and frontend in separate terminals.

### Backend

From the project root:

```powershell
cd backend
```

Activate the virtual environment if necessary:

```powershell
.\.venv\Scripts\Activate.ps1
```

Start the FastAPI development server:

```powershell
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

The backend will be available at:

`http://localhost:8000`

### Frontend

In another terminal:

```powershell
cd frontend
npm run dev
```

Open the application in your browser:

**http://localhost:5173**

---

## API Endpoints

### Health

| Method | Endpoint | Description |
|---|---|---|
| GET | `/api/health` | Check backend health |

### Doctors

| Method | Endpoint | Description |
|---|---|---|
| GET | `/api/doctors` | Retrieve all doctors |
| GET | `/api/doctors/{id}` | Retrieve a specific doctor |
| GET | `/api/doctors/{id}/availability?appointment_date=YYYY-MM-DD` | Retrieve date-specific availability |

### Appointments

| Method | Endpoint | Description |
|---|---|---|
| GET | `/api/appointments` | Retrieve appointments |
| GET | `/api/appointments/{id}` | Retrieve an appointment |
| POST | `/api/appointments` | Create an appointment |
| POST | `/api/appointments/{id}/cancel` | Cancel an appointment |

### Dashboard and Settings

| Method | Endpoint | Description |
|---|---|---|
| GET | `/api/dashboard/stats` | Retrieve dashboard statistics |
| GET | `/api/activity` | Retrieve recent activity |
| GET | `/api/settings/status` | Retrieve configuration status |

### Voice Sessions

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/voice/sessions` | Create a voice session |
| POST | `/api/voice/sessions/{session_id}/end` | End a voice session |
| WS | `/ws/voice/{session_id}` | Establish a voice conversation |

---

## Appointment and Database Management

VoxCare uses SQLite for persistent storage and SQLAlchemy for database operations.

### Availability Management

- Demo doctors are seeded only when the doctor table is empty.
- Availability slots are generated by the backend for requested future dates.
- Slot generation is refreshed idempotently at startup.
- Clinic hours are 09:00–12:00 and 14:00–17:00, Monday through Saturday.
- Each doctor's consultation duration determines the appointment slot interval.
- Confirmed appointments block overlapping slots.
- Cancelling an appointment makes the corresponding slot available again.

### Booking Validation

The booking workflow collects:

- Patient name
- Phone number
- Consultation reason
- Doctor selection
- Appointment date and time

The booking form requires the patient to review and explicitly confirm the appointment before saving.

Database constraints prevent duplicate confirmed bookings for the same doctor, date, and start time.

### Cancellation Validation

- Cancellation requires confirmation of the caller's phone number.
- If multiple confirmed appointments match a phone number, the patient must select the appointment.
- The backend verifies the pending action and appointment before performing the database write.
- Persistence is verified before the assistant announces success.
- Appointment history is retained after cancellation.

The dashboard and conversational assistant use the same validated SQLAlchemy services for booking and cancellation.

### Date and Time Handling

Appointment dates and times are stored and processed as clinic-local wall-clock values.

The API accepts and returns these values without browser-timezone conversion, ensuring that the dashboard consistently displays the clinic's scheduled time.

### Database Migration

The startup migration `0001_patient_appointment_details` adds the following nullable columns to existing SQLite databases:

- `patient_name`
- `consultation_reason`

Existing appointments remain valid and are displayed as legacy patient entries when these details are unavailable.

The migration is idempotent and SQLite-only.

Before the first startup after upgrading, back up:

`backend/voxcare.db`

The migration can also be executed manually from the backend directory:

```powershell
.\.venv\Scripts\python.exe -m app.database.migrations
```

---

## Live Voice Integration

VoxCare uses ElevenLabs for speech processing and Groq for conversational reasoning.

### Speech-to-Text

The browser captures audio only after the user clicks **Speak** and grants microphone permission.

- Audio is recorded using the browser's `MediaRecorder`.
- The final recording includes all MIME-typed chunks, including the final `dataavailable` event.
- The complete WebM recording is transmitted once over the existing FastAPI WebSocket.
- Microphone tracks are stopped after each recording.
- Recognized caller text is displayed in the conversation before LLM processing.

### Conversational AI

Groq processes recognized speech or text and supports function calling through the registered tools:

- `check_doctor_availability`
- `book_appointment`
- `cancel_appointment`

These tools interact with the database through shared SQLAlchemy services.

Booking and cancellation require the appropriate caller and appointment confirmations before database changes are made.

### Text-to-Speech

ElevenLabs generates spoken assistant responses.

- The frontend plays the generated audio.
- Speaking is unavailable while the request is processing or the assistant's audio is playing.
- The assistant greeting is generated when a new voice session connects.
- Text responses remain available if speech synthesis fails.

### Error Handling and Diagnostics

The backend:

- Validates audio size, type, and container signature.
- Retries only bounded transient provider failures.
- Logs sanitized provider error details.
- Tracks processing tasks by session.
- Cancels pending STT, LLM, and TTS work when a session ends or its WebSocket disconnects.

Frontend and backend voice diagnostics include timestamps and processing metadata while excluding transcripts, phone numbers, credentials, and raw audio.

### Session Cleanup

Ending a voice call:

- Stops the active recorder.
- Stops microphone tracks.
- Closes the session WebSocket.
- Marks the call session as ended.
- Cancels pending processing tasks.
- Clears only the corresponding session's conversation state.

### Pipecat Configuration

The project includes a Pipecat 1.17 service configuration with a Groq adapter that registers the same appointment-management tools and applies session-scoped confirmation checks.

**Implementation note:** The current `/ws/voice/{session_id}` endpoint uses Groq's direct function-calling API. It does not currently execute a Pipecat pipeline. The Pipecat configuration is separate from the active WebSocket conversation route.

---

## Testing

VoxCare includes backend and frontend tests.

### Backend Tests

From the project root:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
```

### Frontend Tests

From the project root:

```powershell
cd frontend
npm test
```

### Production Build

```powershell
npm run build
```

### Linting

```powershell
npm run lint
```

### Testing Notes

- Backend tests use a temporary SQLite database.
- Frontend tests validate frontend functionality.
- Automated tests do not claim successful live provider calls.
- Live STT, LLM, and TTS functionality requires valid credentials in `backend/.env`.

---

## Project Structure

```text
VoxCare/
│
├── backend/
│   ├── app/
│   │   ├── database/
│   │   ├── tests/
│   │   └── ...
│   ├── tests/
│   ├── requirements.txt
│   ├── .env.example
│   └── voxcare.db
│
├── frontend/
│   ├── src/
│   │   ├── assets/
│   │   ├── services/
│   │   ├── App.tsx
│   │   ├── App.css
│   │   └── ...
│   ├── package.json
│   └── vite.config.ts
│
├── .gitignore
├── PIPELINE.md
└── README.md
```

---

## Security and Reliability

VoxCare incorporates several safeguards:

- API credentials are managed through environment variables.
- Audio payloads are validated before processing.
- Provider error logs avoid exposing sensitive information.
- Phone numbers are masked in appointment displays.
- Booking and cancellation require explicit confirmation.
- Database constraints prevent duplicate confirmed appointments.
- Voice sessions maintain isolated conversation state.
- Pending session tasks are cancelled when calls end or disconnect.

---

## Future Improvements

Potential areas for further development include:

- Deploying the application for public access.
- Expanding automated end-to-end voice testing.
- Integrating the Pipecat pipeline into the active voice route.
- Improving multilingual conversational support.
- Adding appointment reminders and notifications.
- Enhancing analytics and appointment insights.

---

## Author

**Suma Priya Varma Chittari**

B.Tech – Computer Science and Engineering

GitHub: [sumapriya2420030337](https://github.com/sumapriya2420030337)

---

*VoxCare – Making doctor appointment booking more accessible through conversational AI and voice technology.*
