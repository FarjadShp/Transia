"""Real OCR through the real runner (capture + translation engine are fakes)."""
import glob

import numpy as np
import pytest

pytest.importorskip("rapidocr_onnxruntime")
PIL = pytest.importorskip("PIL")
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from tests.test_runner import MON, Rig  # noqa: E402
from transia.ocr.rapid import RapidOcrEngine  # noqa: E402

FONTS = glob.glob("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf") + glob.glob("C:/Windows/Fonts/arialbd.ttf")
pytestmark = pytest.mark.skipif(not FONTS, reason="no test font available")


def render(*rows):
    img = Image.new("RGB", (900, 60 + 60 * len(rows)), (35, 40, 55))
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONTS[0], 34)
    for i, row in enumerate(rows):
        d.text((20, 15 + 60 * i), row, font=font, fill=(255, 255, 255))
    return np.asarray(img)[:, :, ::-1].copy()


@pytest.fixture(scope="module")
def ocr():
    return RapidOcrEngine(provider="cpu")


def test_real_ocr_reads_dialogue(ocr):
    r = ocr.read(render("JASON: Where are you going?", "We're leaving right now."))
    low = r.text.lower()
    assert "where are you going" in low and "leaving right now" in low


def test_real_ocr_blank_gives_nothing(ocr):
    assert ocr.read(np.full((120, 400, 3), 30, np.uint8)).text == ""


def test_real_pipeline_end_to_end(ocr):
    g = Rig()
    g.runner.ocr = ocr
    g.cap.frame = render("JASON: Where are you going?")
    g.step(2)
    assert len(g.shown) == 1
    rid, tr, src = g.shown[0]
    assert tr.startswith("فا:") and "where are you going" in src.lower()
    assert g.runner.service.write_tm.count() == 1
    g.cap.frame = np.full_like(g.cap.frame, 30)                      # dialogue disappears
    g.step(6)
    assert g.cleared == [rid]
