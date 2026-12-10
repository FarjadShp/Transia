"""Speech studio behaviour with fake engines and a fake player (no audio device, no network)."""
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.test_app import MON, make_app, pump_until  # noqa: E402
from transia.core.config import Settings  # noqa: E402
from transia.tts.base import Audio, AuthError, NetworkError, Status, TtsEngine, Voice, VoiceList  # noqa: E402
from transia.tts.studio import SpeechStudio  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class FakeEngine(TtsEngine):
    id, label, online, needs_key, supports_style = "fake", "Fake", False, False, True

    def __init__(self):
        super().__init__(None)
        self.calls, self.ready, self.fail, self.delay = [], True, None, 0.0
        self.gate = None

    def status(self): return Status(self.ready, "" if self.ready else "نصب نیست")
    def voices(self, lang="fa"): return VoiceList([Voice("v1", "V1", "fa-IR", "male")])

    def synth(self, req):
        self.calls.append(req)
        if self.gate:
            self.gate.wait(3)
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise self.fail
        return Audio(b"RIFF" + req.text.encode("utf-8").ljust(200, b"."), ".wav")


class FakePlayer(QObject):
    finished = Signal()
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.played, self.stops = [], 0
    def play(self, path, volume): self.played.append((path, volume))
    def stop(self): self.stops += 1


@pytest.fixture()
def rig(tmp_path, qapp):
    app, *_ = make_app(tmp_path, qapp)
    eng, pl = FakeEngine(), FakePlayer()
    st = SpeechStudio(tmp_path, app.settings, app.secrets, app.profiles, player=pl, engines={"fake": eng})
    errors = []
    st.error.connect(errors.append)
    yield SimpleNamespace(app=app, st=st, eng=eng, pl=pl, errors=errors, dir=tmp_path)
    st.shutdown()
    app.shutdown()


def result(text="سلام دنیا", speaker=None):
    return SimpleNamespace(translation=text, speaker=speaker, sentences=[])


def turn_on(r, auto=True, **extra):
    r.st.set_option("enabled", True)
    r.st.set_option("engine", "fake")
    r.st.set_option("auto_read", auto)
    for k, v in extra.items():
        r.st.set_option(k, v)


def finish_current(r):
    r.pl.finished.emit()
    r.st._on_finished()


def test_off_by_default_does_nothing_at_all(rig):
    rig.st.on_translation(result())
    assert not rig.eng.calls and rig.pl.played == [] and rig.st._worker is None and rig.st.last_text == ""
    assert not (rig.dir / "tts").exists()                      # no folder, no thread, no cache until it is really used


def test_enabled_without_auto_read_stays_silent_but_remembers_the_last_line(rig):
    turn_on(rig, auto=False)
    rig.st.on_translation(result("متن آخر"))
    time.sleep(0.05)
    assert not rig.eng.calls and rig.st.last_text == "متن آخر"
    assert rig.st.replay_last() and pump_until(lambda: rig.pl.played)            # manual read works with auto-read off
    assert rig.eng.calls[0].text == "متن آخر"


def test_auto_read_plays_without_blocking_and_cleans_temp_files(rig):
    turn_on(rig)
    rig.app.settings.set("tts.cache_enabled", False, save=False)
    rig.st.on_translation(result())
    assert pump_until(lambda: rig.pl.played)
    path = rig.pl.played[0][0]
    assert path.exists() and path.parent == rig.st.cache.tmp_dir
    finish_current(rig)
    assert not path.exists() and rig.st.state == "idle"


def test_cache_avoids_a_second_synthesis(rig):
    turn_on(rig, skip_duplicates=False)
    rig.st.on_translation(result("تکرار"))
    assert pump_until(lambda: len(rig.pl.played) == 1)
    finish_current(rig)
    rig.st.on_translation(result("تکرار"))
    assert pump_until(lambda: len(rig.pl.played) == 2)
    assert len(rig.eng.calls) == 1 and rig.pl.played[0][0] == rig.pl.played[1][0]
    assert rig.pl.played[0][0].exists()                                      # cache files are never deleted after playing


def test_duplicate_translation_is_not_read_twice(rig):
    turn_on(rig)
    rig.st.on_translation(result("همان جمله"))
    rig.st.on_translation(result("همان   جمله "))
    assert pump_until(lambda: rig.eng.calls)
    time.sleep(0.1)
    assert len(rig.eng.calls) == 1


def test_replace_mode_cancels_the_previous_line(rig):
    turn_on(rig)
    rig.st.on_translation(result("اول"))
    assert pump_until(lambda: rig.pl.played)
    rig.st.on_translation(result("دوم"))
    assert pump_until(lambda: len(rig.pl.played) == 2) and rig.pl.stops >= 1
    assert [c.text for c in rig.eng.calls] == ["اول", "دوم"]


def test_queue_mode_reads_in_order_with_a_pause(rig):
    turn_on(rig, queue_mode="queue", pause_ms=80)
    for t in ("یک", "دو", "سه"):
        rig.st.on_translation(result(t))
    assert pump_until(lambda: len(rig.pl.played) == 1)
    assert pump_until(lambda: len(rig.st._ready) == 2)
    finish_current(rig)
    assert len(rig.pl.played) == 1                                            # the pause: next line has not started yet
    assert pump_until(lambda: len(rig.pl.played) == 2, 2)
    finish_current(rig)
    assert pump_until(lambda: len(rig.pl.played) == 3, 2)
    assert [c.text for c in rig.eng.calls] == ["یک", "دو", "سه"]


def test_skip_busy_ignores_new_lines_while_speaking(rig):
    turn_on(rig, queue_mode="skip_busy")
    rig.st.on_translation(result("اول"))
    assert pump_until(lambda: rig.pl.played)
    rig.st.on_translation(result("دوم"))
    time.sleep(0.1)
    assert [c.text for c in rig.eng.calls] == ["اول"]


def test_stop_cancels_in_flight_synthesis_and_late_result_is_dropped(rig):
    turn_on(rig)
    rig.eng.gate = threading.Event()
    rig.st.on_translation(result("کند"))
    assert pump_until(lambda: rig.eng.calls)
    rig.st.stop()
    rig.eng.gate.set()
    time.sleep(0.2)
    from PySide6.QtTest import QTest
    QTest.qWait(50)
    assert rig.pl.played == [] and rig.st.state == "idle"
    tmp = rig.dir / "tts" / "tmp"
    assert not tmp.exists() or not list(tmp.glob("*"))


def test_engine_error_is_reported_and_never_switches_engine(rig):
    turn_on(rig)
    rig.eng.fail = NetworkError("قطع شد")
    rig.st.on_translation(result("خطا"))
    assert pump_until(lambda: rig.errors) and "قطع شد" in rig.errors[0]
    assert rig.st.cfg()["engine"] == "fake" and rig.pl.played == [] and rig.st.state == "idle"
    rig.eng.fail = AuthError("کلید نامعتبر")
    rig.st.speak_manual("باز هم")
    assert pump_until(lambda: len(rig.errors) == 2) and "کلید" in rig.errors[1]


def test_engine_not_ready_reports_and_does_not_start_a_worker(rig):
    turn_on(rig)
    rig.eng.ready = False
    rig.st.on_translation(result())
    assert rig.errors and "Fake" in rig.errors[0] and rig.st._worker is None


def test_no_engine_chosen_gives_a_clear_message(rig):
    rig.st.set_option("enabled", True)
    rig.st.set_option("auto_read", True)
    rig.st.on_translation(result())
    assert rig.errors and "موتور" in rig.errors[0]


def test_speaker_name_and_volume_and_style_reach_the_engine(rig):
    turn_on(rig, include_speaker=True, volume=40)
    rig.st.config.set_engine("fake", "style", "آرام")
    rig.st.config.set_engine("fake", "rate", 30)
    rig.st.on_translation(result("برو", speaker="JASON"))
    assert pump_until(lambda: rig.pl.played)
    c = rig.eng.calls[0]
    assert c.text == "JASON: برو" and c.style == "آرام" and c.rate == 30 and rig.pl.played[0][1] == pytest.approx(0.4)


def test_switching_profile_stops_audio_and_uses_that_profiles_settings(rig):
    turn_on(rig)
    rig.st.on_translation(result("بازی یک"))
    assert pump_until(lambda: rig.pl.played)
    rig.app.create_profile("Other")                       # profile switch (TransiaApp wires on_profile_changed itself)
    rig.st.on_profile_changed()
    assert rig.st.cfg()["enabled"] is False
    n = len(rig.eng.calls)
    rig.st.on_translation(result("بازی دو"))
    time.sleep(0.1)
    assert len(rig.eng.calls) == n


def test_all_four_subtitle_and_voice_combinations(rig):
    """subtitle on/off x voice on/off: the translation pipeline is never affected."""
    shown = []
    rig.app.overlay.show = lambda *a, **k: shown.append(a[1].translation)
    rig.st.engines["fake"] = rig.eng
    rig.app.speech = rig.st
    res = result("ترجمه")
    # studio OFF (default): subtitles exactly as before, no voice
    rig.app._on_translation("r", res, (0, 0, 10, 10), "src")
    assert shown == ["ترجمه"] and not rig.eng.calls
    for ro, auto, want_sub, want_voice in ((False, False, True, False), (False, True, True, True), (True, True, False, True), (True, False, False, False)):
        shown.clear()
        rig.pl.played.clear()
        rig.st.set_option("enabled", True)
        rig.st.set_option("engine", "fake")
        rig.st.set_option("auto_read", auto)
        rig.st.set_option("read_only", ro)
        rig.st.set_option("skip_duplicates", False)
        rig.app._on_translation("r", res, (0, 0, 10, 10), "src")
        if want_voice:
            assert pump_until(lambda: rig.pl.played), (ro, auto)
        else:
            time.sleep(0.05)
            assert not rig.pl.played and rig.st._worker is not None or not rig.pl.played
        assert bool(shown) is want_sub, (ro, auto)
        rig.st.stop()
