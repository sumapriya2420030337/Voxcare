import asyncio
import logging

import httpx
import pytest

from app.voice import pipeline


VALID_WEBM = b"\x1a\x45\xdf\xa3" + b"x" * 508


class FakeAsyncClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    async def post(self, url, **kwargs):
        self.requests.append({"url": url, **kwargs})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def install_stt_client(monkeypatch, responses):
    client = FakeAsyncClient(responses)
    monkeypatch.setattr(pipeline.httpx, "AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(pipeline.settings, "elevenlabs_api_key", "test-key")
    monkeypatch.setattr(pipeline.settings, "elevenlabs_stt_model", "scribe_v2")
    return client


def test_speech_to_text_sends_complete_webm_as_elevenlabs_multipart(monkeypatch):
    response = httpx.Response(
        200,
        json={"text": "Check availability"},
        request=httpx.Request("POST", "https://api.elevenlabs.io/v1/speech-to-text"),
    )
    client = install_stt_client(monkeypatch, [response])

    transcript = asyncio.run(pipeline.speech_to_text(VALID_WEBM, "audio/webm;codecs=opus"))

    assert transcript == "Check availability"
    request = client.requests[0]
    assert request["url"] == "https://api.elevenlabs.io/v1/speech-to-text"
    assert request["data"] == {"model_id": "scribe_v2"}
    assert request["headers"]["xi-api-key"] == "test-key"
    assert request["files"]["file"] == ("caller.webm", VALID_WEBM, "audio/webm")


@pytest.mark.parametrize(
    ("audio", "mime_type"),
    [
        (b"", "audio/webm"),
        (b"x" * 100, "audio/webm"),
        (b"x" * 512, "audio/webm"),
        (VALID_WEBM, "application/octet-stream"),
    ],
)
def test_speech_to_text_rejects_empty_short_incomplete_or_unsupported_audio(audio, mime_type, monkeypatch):
    client = install_stt_client(monkeypatch, [])

    with pytest.raises(pipeline.SpeechToTextError):
        asyncio.run(pipeline.speech_to_text(audio, mime_type))

    assert client.requests == []


def test_elevenlabs_bad_request_is_logged_without_retry_or_key(monkeypatch, caplog):
    response = httpx.Response(
        400,
        json={
            "detail": {
                "type": "validation_error",
                "code": "invalid_audio",
                "message": "File is corrupted. Please ensure it is playable audio.",
                "request_id": "elevenlabs-test-request",
            },
        },
        request=httpx.Request("POST", "https://api.elevenlabs.io/v1/speech-to-text"),
    )
    client = install_stt_client(monkeypatch, [response])

    with caplog.at_level(logging.WARNING, logger="app.voice.pipeline"):
        with pytest.raises(pipeline.SpeechToTextError, match="couldn't understand"):
            asyncio.run(pipeline.speech_to_text(VALID_WEBM))

    assert len(client.requests) == 1
    assert "status=400" in caplog.text
    assert "invalid_audio" in caplog.text
    assert "elevenlabs-test-request" in caplog.text
    assert "test-key" not in caplog.text


def test_speech_to_text_retries_temporary_network_failure(monkeypatch):
    request = httpx.Request("POST", "https://api.elevenlabs.io/v1/speech-to-text")
    response = httpx.Response(200, json={"text": "Hello"}, request=request)
    client = install_stt_client(monkeypatch, [httpx.ConnectError("temporary", request=request), response])

    async def no_wait(_delay):
        return None

    monkeypatch.setattr(pipeline.asyncio, "sleep", no_wait)
    assert asyncio.run(pipeline.speech_to_text(VALID_WEBM)) == "Hello"
    assert len(client.requests) == 2


def test_speech_to_text_bounds_retries_after_repeated_network_failure(monkeypatch):
    request = httpx.Request("POST", "https://api.elevenlabs.io/v1/speech-to-text")
    client = install_stt_client(
        monkeypatch,
        [httpx.ConnectError("temporary", request=request) for _ in range(pipeline.STT_MAX_ATTEMPTS)],
    )

    async def no_wait(_delay):
        return None

    monkeypatch.setattr(pipeline.asyncio, "sleep", no_wait)
    with pytest.raises(pipeline.SpeechToTextError, match="temporarily unavailable"):
        asyncio.run(pipeline.speech_to_text(VALID_WEBM))

    assert len(client.requests) == pipeline.STT_MAX_ATTEMPTS


def test_elevenlabs_tts_error_is_logged_without_exposing_api_key(monkeypatch, caplog):
    response = httpx.Response(
        402,
        json={
            "detail": {
                "status": "payment_required",
                "code": "paid_plan_required",
                "message": "Free users cannot use this voice via the API.",
                "request_id": "elevenlabs-tts-test-request",
            },
        },
        request=httpx.Request("POST", "https://api.elevenlabs.io/v1/text-to-speech/test-voice"),
    )
    client = install_stt_client(monkeypatch, [response])
    monkeypatch.setattr(pipeline.settings, "elevenlabs_voice_id", "test-voice")
    monkeypatch.setattr(pipeline.settings, "elevenlabs_tts_model", "eleven_flash_v2_5")

    with caplog.at_level(logging.WARNING, logger="app.voice.pipeline"):
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(pipeline.text_to_speech("Hello"))

    assert len(client.requests) == 1
    assert "status=402" in caplog.text
    assert "paid_plan_required" in caplog.text
    assert "elevenlabs-tts-test-request" in caplog.text
    assert "test-key" not in caplog.text
