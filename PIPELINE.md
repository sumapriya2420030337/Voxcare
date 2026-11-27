# VoxCare Voice Pipeline

1. The React call modal opens the existing voice session and WebSocket without starting microphone capture.
2. On **Speak**, the browser requests microphone access if needed and starts `MediaRecorder`. On **Stop**, it waits for the recorder's final `dataavailable` event, combines all chunks into one complete MIME-typed recording, stops the microphone tracks, and sends exactly one `type: "audio"` message over `WS /ws/voice/{session_id}`.
3. The backend transcribes the complete recording with ElevenLabs STT and sends the recognized caller text back over the same WebSocket.
4. The caller transcript is sent to Groq with the VoxCare system prompt and exactly three tools:
   - `check_doctor_availability`
   - `book_appointment`
   - `cancel_appointment`
5. Before a booking or cancellation, the assistant reads the phone number back digit by digit and waits for a separate affirmative confirmation.
6. `check_doctor_availability` returns matching active doctors and actual database-backed slots for the requested date.
7. `book_appointment` first prepares and validates a booking summary; the backend waits for a separate confirmation of the appointment details before saving.
8. `cancel_appointment` looks up confirmed appointments only after phone confirmation, asks the caller to select one when multiple match, then waits for cancellation confirmation.
9. All tool arguments are executed through the shared SQLAlchemy appointment service. The backend verifies the database write before reporting success.
10. Groq receives tool results and creates a concise spoken response.
11. ElevenLabs TTS converts the response to MP3 audio.
12. Base64 audio is sent to the browser over the WebSocket and played.
13. Successful booking/cancellation operations update SQLite and broadcast dashboard synchronization events. Cancelled appointments remain in history and their slots become available again.

The **Speak** button is disabled while transcription, assistant processing, or audio playback is in progress. After the response completes, the caller can start another manual recording. Empty recordings are rejected by the frontend and never sent to the LLM. Timestamped diagnostics record capture and processing milestones without logging transcripts, phone numbers, credentials or raw audio.

The active `/ws/voice/{session_id}` route uses Groq's direct function-calling API; the application does not currently run a Pipecat pipeline. `register_pipecat_tools` registers the same three tools with session-scoped confirmation handling for Pipecat service consumers. Neither path accepts a booking or cancellation based only on an LLM-supplied `confirmed` argument, and cancellation is restricted to the confirmed caller's phone number.

The Overview page's text-chat modal sends caller messages through the same WebSocket route and receives the same availability, booking and cancellation responses as the voice conversation.
