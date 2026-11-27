import os
import pytest
from fastapi.testclient import TestClient

TEST_DB = os.path.join(os.path.dirname(__file__), "test_voxcare.db")
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"

from app.main import app
from app.database.database import init_db, engine, Base, SessionLocal


@pytest.fixture(autouse=True)
def clean_database():
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)
    Base.metadata.create_all(bind=engine)
    init_db()
    yield
    engine.dispose()
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def mock_voice_tts(monkeypatch):
    async def synthesize(_text):
        return b"mock-audio"

    monkeypatch.setattr("app.main.text_to_speech", synthesize)
