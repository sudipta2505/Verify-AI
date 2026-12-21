import base64
from pathlib import Path

import pytest

import ocr
from models import CheckInput
from sqlalchemy import select
from test_feedback_share import client, sign_up  # noqa: F401  (shared fixture)

FIXTURE = Path(__file__).parent / "fixtures" / "post_screenshot.png"


def _data_url(data, mime="image/png"):
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def test_decode_checks_the_real_file_type():
    data, mime = ocr.decode(_data_url(FIXTURE.read_bytes()))
    assert mime == "image/png" and data.startswith(b"\x89PNG")
    with pytest.raises(ocr.ImageError):
        ocr.decode(_data_url(b"%PDF-1.4 not an image"))
    with pytest.raises(ocr.ImageError):
        ocr.decode("data:image/png;base64,@@not-base64@@")
    with pytest.raises(ocr.ImageError):
        ocr.decode(_data_url(b"\x89PNG\r\n\x1a\n" + b"0" * (ocr.MAX_IMAGE_BYTES + 1)))


def test_clean_drops_app_buttons_and_joins_lines():
    raw = "BREAKING: The Eiffel Tower is located in\nBerlin, Germany, scientists confirm.\n\n1.2K likes\n\nShare\n12:45 PM\n"
    assert ocr.clean(raw) == "BREAKING: The Eiffel Tower is located in Berlin, Germany, scientists confirm."
    assert ocr.clean("A long word split across lines: misin-\nformation spreads.") == \
        "A long word split across lines: misinformation spreads."


def test_too_little_text_is_a_user_error(monkeypatch):
    monkeypatch.setattr(ocr, "read_text", lambda data: "Share\n1.2K likes\n")
    with pytest.raises(ocr.ImageError, match="enough readable text"):
        ocr.image_text(_data_url(FIXTURE.read_bytes()))


@pytest.mark.skipif(not ocr.available(), reason="Tesseract is not installed")
def test_reads_a_real_screenshot():
    text, mime = ocr.image_text(_data_url(FIXTURE.read_bytes()))
    assert mime == "image/png"
    assert "Eiffel Tower" in text and "Berlin" in text and "likes" not in text


def test_verify_accepts_an_image_and_stores_only_its_text(client, monkeypatch):
    import main
    monkeypatch.setattr(ocr, "read_text", lambda data: "The Eiffel Tower is located in Berlin, Germany.\n\nShare")
    seen = []

    def fake_analyze_text(text):
        seen.append(text)
        return {"verdict": "FAKE", "probability": 0.9, "overall_verdict": "Likely FAKE", "claims": []}

    monkeypatch.setattr(main, "analyze_text", fake_analyze_text)
    image = {"image": _data_url(FIXTURE.read_bytes())}
    guest = client.post("/api/verify", json=image)
    assert guest.status_code == 200, guest.text
    assert guest.json()["input_type"] == "image" and guest.json()["text"] == seen[-1]

    sign_up(client)
    r = client.post("/api/verify", json=image)
    assert r.status_code == 200, r.text
    body = r.json()
    assert seen[-1] == "The Eiffel Tower is located in Berlin, Germany."
    assert body["input_type"] == "image" and body["text"] == seen[-1]
    assert body["source"]["type"] == "image" and "can't yet tell" in body["source"]["note"]
    with client.session() as db:
        stored = db.scalars(select(CheckInput)).one()
    assert (stored.kind, stored.content, stored.mime, stored.file_path) == ("image", seen[-1], "image/png", None)

    not_image = client.post("/api/verify", json={"image": _data_url(b"%PDF-1.4")})
    assert not_image.status_code == 422 and "PNG" in not_image.json()["detail"]


def test_oversized_uploads_are_refused_before_reading(client):
    r = client.post("/api/verify", content=b"x", headers={"content-length": str(9 * 1024 * 1024),
                                                         "content-type": "application/json"})
    assert r.status_code == 413


def test_clean_drops_post_headers_and_button_rows():
    raw = ("Science Daily Facts @sciencefacts - 2h\n\nDid you know? Mars has two moons, named\n"
           "Phobos and Deimos.\n\nReply Repost 2.4K likes Share\nAsha Roy · 5 Jan\n")
    assert ocr.clean(raw) == "Did you know? Mars has two moons, named Phobos and Deimos."
    # Ordinary sentences with numbers or a dash stay.
    kept = "The bridge is 1,200 m long - the longest in the region.\nShare prices rose 5% today."
    assert ocr.clean(kept) == kept.replace("\n", " ")
