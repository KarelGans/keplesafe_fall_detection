"""The server's voice (Kokoro): GET /api/v1/phone/speech."""
import pytest
from fastapi.testclient import TestClient

from keplesafe.voice import Voice

from .conftest import PHONE_TOKEN


def test_without_a_voice_model_the_phone_is_told_to_use_its_own(app):
    api = TestClient(app.public)
    r = api.get("/api/v1/phone/speech", params={"text": "Hello", "token": PHONE_TOKEN})
    assert r.status_code == 503 and r.json()["error"]["code"] == "no_voice"
    assert api.get("/api/v1/phone/speech", params={"text": "Hello"}).status_code == 401


@pytest.mark.skipif(not Voice().files_present, reason="the voice model files are not downloaded")
def test_the_voice_speaks_a_sentence(app):
    app.hub.voice = Voice()
    assert app.hub.voice.load()
    api = TestClient(app.public)
    r = api.get("/api/v1/phone/speech", params={"text": "Are you hurt anywhere?", "token": PHONE_TOKEN})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content[:4] == b"RIFF" and len(r.content) > 24000 * 2  # more than a second of speech
    again = api.get("/api/v1/phone/speech", params={"text": "Are you hurt anywhere?", "token": PHONE_TOKEN})
    assert again.content == r.content  # made once, then cached
