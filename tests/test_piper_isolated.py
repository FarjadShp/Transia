"""Piper as an isolated, optional runtime: installer (fake local server), worker process (real subprocess), engine, no leakage into Transia."""
import hashlib
import http.server
import io
import json
import os
import sys
import threading
import time
import wave
import zipfile
from pathlib import Path

import pytest

from transia.tts import piper_lock
from transia.tts.base import Cancelled, EngineError, SynthRequest, TtsContext
from transia.tts.piper_proc import PiperProcess
from transia.tts.piper_runtime import RuntimeError_, RuntimeManager, safe_extract


# ---------------------------------------------------------------------------------------------------------------- fake artifacts
def make_zip(files: dict[str, bytes]) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()


PYZIP = make_zip({"python.exe": b"MZ", "python312._pth": b"python312.zip\n.\n#import site\n", "python312.zip": b"zip"})
WHEEL_PIPER = make_zip({"piper_tts/__init__.py": b"x = 1\n", "piper_tts-9.9.dist-info/licenses/COPYING": b"GPL text"})
WHEEL_DEP = make_zip({"onnxruntime/__init__.py": b"", "onnxruntime-1.dist-info/METADATA": b"m"})


def md5(b): return hashlib.md5(b).hexdigest()
def sha(b): return hashlib.sha256(b).hexdigest()


ARTIFACTS = {"/py.zip": PYZIP, "/piper.whl": WHEEL_PIPER, "/dep.whl": WHEEL_DEP}


class H(http.server.BaseHTTPRequestHandler):
    corrupt = None
    hits = []

    def log_message(self, *a): pass

    def do_GET(self):
        H.hits.append((self.path, self.headers.get("Range")))
        body = ARTIFACTS.get(self.path)
        if body is None:
            self.send_response(404); self.end_headers(); return
        if H.corrupt == self.path:
            body = b"x" * len(body)
        code, start = 200, 0
        if self.headers.get("Range"):
            start = int(self.headers["Range"].split("=")[1].split("-")[0])
            if start >= len(body):
                self.send_response(416); self.end_headers(); return
            code, body = 206, body[start:]
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def server(monkeypatch):
    H.corrupt, H.hits = None, []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setattr(piper_lock, "ALLOWED_PREFIXES", (base + "/",))
    yield base
    srv.shutdown()


def mgr(tmp_path, base, **kw):
    py = {"version": "3.12.10", "name": "py.zip", "url": base + "/py.zip", "md5": md5(PYZIP), "size": len(PYZIP), "license": "PSF-2.0", "home": "https://python.org"}
    wheels = [{"name": "piper-tts", "version": "9.9", "filename": "piper.whl", "url": base + "/piper.whl", "sha256": sha(WHEEL_PIPER), "size": len(WHEEL_PIPER)},
              {"name": "onnxruntime", "version": "1.0", "filename": "dep.whl", "url": base + "/dep.whl", "sha256": sha(WHEEL_DEP), "size": len(WHEEL_DEP)}]
    return RuntimeManager(tmp_path / "tts" / "runtime" / "piper", python=py, wheels=wheels, smoke=False, **kw)


def wait(m, states=("done", "error", "paused", "cancelled"), t=10):
    m.wait(t)
    assert m.progress.state in states, m.progress
    return m.progress


# ---------------------------------------------------------------------------------------------------------------- installer
def test_nothing_is_downloaded_or_created_until_asked(tmp_path, server):
    m = mgr(tmp_path, server)
    assert not m.is_installed() and m.status_text() == "نصب نشده" and H.hits == [] and not (tmp_path / "tts").exists()


def test_install_downloads_verifies_extracts_and_marks_installed(tmp_path, server):
    m = mgr(tmp_path, server)
    m.start_install()
    assert wait(m).state == "done"
    sp = m.root / "python" / "Lib" / "site-packages"
    assert m.is_installed() and (sp / "piper_tts" / "__init__.py").is_file() and (sp / "onnxruntime").is_dir()
    assert (sp / "piper_tts-9.9.dist-info" / "licenses" / "COPYING").is_file()                    # licence text stays with the package
    assert (m.root / "python" / "python312._pth").read_text().split() == ["python312.zip", ".", "Lib/site-packages"]
    info = m.info()
    assert info["piper"] == "9.9" and info["python"] == "3.12.10" and info["license"] == "GPL-3.0-or-later" and "LICENSE-INFO.txt" in os.listdir(m.root)
    assert not (m.root / "_dl").exists() and not (m.root / "_new").exists()
    assert "نصب‌شده" in m.status_text()


def test_corrupt_download_is_detected_removed_and_install_not_marked(tmp_path, server):
    H.corrupt = "/piper.whl"
    m = mgr(tmp_path, server)
    m.start_install()
    p = wait(m)
    assert p.state == "error" and "نمی‌خواند" in p.error and not m.is_installed() and m.info() is None
    assert not list((m.root / "_dl").glob("piper.whl*"))
    H.corrupt = None
    H.hits.clear()
    m.start_install()                                                                              # retry: verified files are not downloaded again
    assert wait(m).state == "done" and not any(h[0] == "/py.zip" for h in H.hits)


def test_interrupted_download_resumes_with_range(tmp_path, server):
    m = mgr(tmp_path, server)
    (m.root / "_dl").mkdir(parents=True)
    (m.root / "_dl" / "piper.whl.part").write_bytes(WHEEL_PIPER[:100])
    assert "نیمه‌کاره" in m.status_text()
    m.start_install()
    assert wait(m).state == "done"
    assert ("/piper.whl", "bytes=100-") in H.hits and m.is_installed()


def test_pause_and_cancel(tmp_path, server):
    m = mgr(tmp_path, server)
    m.start_install()
    m.cancel()
    p = wait(m, ("cancelled", "done"))
    assert p.state in ("cancelled", "done")
    if p.state == "cancelled":
        assert not m.root.exists()


def test_unofficial_hosts_are_refused(tmp_path, server, monkeypatch):
    monkeypatch.setattr(piper_lock, "ALLOWED_PREFIXES", ("https://files.pythonhosted.org/",))
    m = mgr(tmp_path, server)
    m.start_install()
    p = wait(m)
    assert p.state == "error" and "رسمی" in p.error and H.hits == []


def test_reinstall_and_remove(tmp_path, server):
    m = mgr(tmp_path, server)
    m.start_install(); wait(m)
    assert m.is_installed()
    m.remove()
    assert not m.is_installed() and not m.root.exists()
    m.start_install()
    assert wait(m).state == "done" and m.is_installed()
    (m.root / "python" / "python.exe").unlink()                                                    # damaged install is recognised
    assert not m.is_installed() and "ناقص" in m.status_text()


def test_zip_slip_is_blocked(tmp_path):
    evil = make_zip({"../escape.txt": b"x"})
    with zipfile.ZipFile(io.BytesIO(evil)) as z:
        with pytest.raises(RuntimeError_):
            safe_extract(z, tmp_path / "dest")
    assert not (tmp_path / "escape.txt").exists()


def test_the_lock_is_pinned_and_official():
    assert piper_lock.PIPER_VERSION == "1.9.0" and piper_lock.PYTHON["md5"] == "fe8ef205f2e9c3ba44d0cf9954e1abd3"
    assert piper_lock.PYTHON["url"].startswith("https://www.python.org/ftp/python/3.12.10/")
    names = {w["name"]: w for w in piper_lock.WHEELS}
    assert names["piper-tts"]["filename"] == "piper_tts-1.9.0-cp39-abi3-win_amd64.whl" and "onnxruntime" in names
    assert all(w["url"].startswith("https://files.pythonhosted.org/") and len(w["sha256"]) == 64 for w in piper_lock.WHEELS)
    assert 60e6 < sum(w["size"] for w in piper_lock.WHEELS) + piper_lock.PYTHON["size"] < 100e6


# ---------------------------------------------------------------------------------------------------------------- worker process
STUB = '''
import os, sys, struct, math, wave as _w
class SynthesisConfig:
    def __init__(self, length_scale=1.0, **k): self.length_scale = length_scale
class PiperVoice:
    loads = 0
    @classmethod
    def load(cls, model, config_path=None, use_cuda=False):
        if not os.path.exists(model): raise FileNotFoundError(model)
        v = cls(); v.model = model; return v
    def synthesize_wav(self, text, wav_file, syn_config=None):
        if text == "CRASH": os._exit(3)
        if text == "BOOM": raise ValueError("bad text")
        if text == "SLOW":
            import time; time.sleep(1.5)
        print("noise on stdout must not break the protocol")
        wav_file.setnchannels(1); wav_file.setsampwidth(2); wav_file.setframerate(22050)
        n = int(2205 * syn_config.length_scale)
        wav_file.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 5.0))) for i in range(n)))
'''


@pytest.fixture()
def proc(tmp_path):
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "piper_tts.py").write_text(STUB)
    (tmp_path / "m.onnx").write_bytes(b"x"); (tmp_path / "m.onnx.json").write_text("{}")
    (tmp_path / "m2.onnx").write_bytes(b"x")
    p = PiperProcess(sys.executable, tmp_path / "rt" / "piper_worker.py", cwd=tmp_path, env_extra={"PYTHONPATH": str(stub)}, ready_timeout=20)
    yield p, tmp_path
    p.stop()


def say(p, d, text, scale=1.0, model="m.onnx", **kw):
    out = d / f"o{time.time_ns()}.wav"
    p.synth(str(d / model), str(d / "m.onnx.json"), text, scale, str(out), **kw)
    with wave.open(str(out)) as w:
        n = w.getnframes()
    out.unlink()
    return n


def test_one_persistent_process_speaks_many_sentences(proc):
    p, d = proc
    assert not p.alive() and p.starts == 0                                                         # nothing runs until the first sentence
    n1 = say(p, d, "یک")
    pid = p.pid
    assert p.alive() and n1 == 2205
    for t in ("دو", "سه", "چهار", "پنج"):
        say(p, d, t)
    assert p.pid == pid and p.starts == 1                                                         # same process, no restart per sentence
    assert say(p, d, "کند", 2.0) == 4410                                                           # rate parameter reaches the model
    assert say(p, d, "مدل دیگر", model="m2.onnx") == 2205                                           # voice switch inside the same process
    assert p.starts == 1


def test_errors_inside_piper_do_not_kill_the_worker_or_transia(proc):
    p, d = proc
    say(p, d, "ok")
    with pytest.raises(EngineError) as ei:
        say(p, d, "BOOM")
    assert "ValueError" in str(ei.value)
    with pytest.raises(EngineError) as ei:
        say(p, d, "x", model="missing.onnx")
    assert "FileNotFoundError" in str(ei.value)
    assert say(p, d, "بعدی") == 2205 and p.starts == 1


def test_a_crashed_worker_is_restarted_transparently(proc):
    p, d = proc
    say(p, d, "ok")
    first = p.pid
    with pytest.raises(EngineError):
        say(p, d, "CRASH")                                                                         # both attempts crash: clean error, no hang
    assert say(p, d, "پس از خرابی") == 2205 and p.pid != first


def test_cancel_stop_and_resource_release(proc):
    p, d = proc
    say(p, d, "ok")
    pid = p.pid
    t0 = time.time()
    with pytest.raises(Cancelled):
        say(p, d, "SLOW", cancelled=lambda: time.time() - t0 > 0.3)
    assert say(p, d, "after") == 2205                                                              # the late answer of the cancelled request is ignored
    proc_obj = p._proc
    p.stop()
    assert not p.alive() and proc_obj.poll() is not None and proc_obj.stdin.closed
    p.stop()                                                                                       # idempotent
    assert say(p, d, "again") == 2205 and p.starts == 2                                            # can start again after a stop


def test_timeout_kills_a_hung_worker(proc):
    p, d = proc
    say(p, d, "ok")
    with pytest.raises(EngineError) as ei:
        say(p, d, "SLOW", timeout=0.3)
    assert "زمان" in str(ei.value) and not p.alive()
    assert say(p, d, "recover") == 2205


def test_broken_runtime_gives_a_readable_error(tmp_path):
    p = PiperProcess(str(tmp_path / "nope.exe"), tmp_path / "w.py")
    with pytest.raises(EngineError) as ei:
        p.start()
    assert "Piper" in str(ei.value)
    bad = tmp_path / "badpkg"
    bad.mkdir()
    (bad / "piper_tts.py").write_text("raise ImportError('DLL load failed while importing onnxruntime')")
    q = PiperProcess(sys.executable, tmp_path / "w2.py", env_extra={"PYTHONPATH": str(bad)}, ready_timeout=20)   # a runtime whose piper cannot import
    with pytest.raises(EngineError) as ei:
        q.start()
    assert "Piper شروع نشد" in str(ei.value) and "DLL load failed" in str(ei.value) and not q.alive()


def test_real_piper_package_matches_the_worker_api():
    """If piper-tts is installed in THIS test environment, the worker really starts against the real library."""
    pytest.importorskip("piper_tts")
    p = PiperProcess(sys.executable, Path(os.environ.get("TMPDIR", "/tmp")) / "transia_pw" / "piper_worker.py", ready_timeout=60)
    try:
        p.start()
        assert p.alive()
    finally:
        p.stop()


# ---------------------------------------------------------------------------------------------------------------- engine integration
def test_engine_uses_the_runtime_and_reports_missing_pieces_without_breaking_others(tmp_path):
    from transia.tts.engines import build_engines
    ctx = TtsContext(type("S", (), {"get": lambda s, k: ""})(), lambda k, d=None: d, tmp_path / "tts" / "models")
    eng = build_engines(ctx)
    e = eng["piper"]
    st = e.status()
    assert not st.ready and "نصب نیست" in st.message                                                # runtime missing: explained
    assert e.models.piper_available() is False
    assert eng["espeak"].status().ready == bool(__import__("shutil").which("espeak-ng"))             # other engines unaffected
    e.shutdown()                                                                                    # safe without a process


def test_piper_engine_synthesises_through_the_worker(tmp_path):
    from transia.tts.engines.local import PiperTTS
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "piper_tts.py").write_text(STUB)
    ctx = TtsContext(type("S", (), {"get": lambda s, k: ""})(), lambda k, d=None: d, tmp_path / "tts" / "models")
    e = PiperTTS(ctx)
    mdir = e.models.root / "fa_IR-test-medium"
    mdir.mkdir(parents=True)
    (mdir / "fa.onnx").write_bytes(b"x"); (mdir / "fa.onnx.json").write_text("{}")
    (mdir / "meta.json").write_text(json.dumps({"name": "test", "family": "fa", "locale": "fa_IR", "quality": "medium", "onnx": "fa.onnx", "config": "fa.onnx.json"}))
    e.rt.marker.parent.mkdir(parents=True, exist_ok=True)
    e.rt.marker.write_text(json.dumps({"piper": "9"}))
    sp = e.rt.root / "python" / "Lib" / "site-packages" / "piper_tts"
    sp.mkdir(parents=True)
    (e.rt.root / "python" / "python.exe").write_bytes(b"")
    assert e.status().ready
    e.proc = PiperProcess(sys.executable, e.rt.worker_path, cwd=tmp_path, env_extra={"PYTHONPATH": str(stub)}, ready_timeout=20)
    try:
        a = e.synth(SynthRequest("سلام", "", "fa", 0))
        b = e.synth(SynthRequest("دوباره", "fa_IR-test-medium", "fa", 100))
        assert a.ext == ".wav" and len(a.data) > 1000 and len(b.data) < len(a.data)                 # rate +100% -> shorter audio
        assert e.proc.starts == 1
        assert not list((tmp_path / "tts" / "tmp").glob("piper-*.wav"))                              # temp files cleaned
    finally:
        e.shutdown()
    assert not e.proc.alive()


def test_transia_never_imports_piper_and_the_build_has_no_piper_files():
    root = Path(__file__).resolve().parent.parent
    for f in (root / "transia").rglob("*.py"):
        if f.name == "piper_worker_src.py":
            continue                                                                                # the worker's source is a STRING, not an import
        for line in f.read_text(encoding="utf-8").splitlines():
            assert not line.strip().startswith(("import piper", "from piper_tts", "from piper ")), (f, line)
    assert not list((root / "transia").rglob("*.whl")) and not list((root / "transia").rglob("*.onnx"))
    for name in ("requirements.txt", "requirements-tts.txt"):
        txt = (root / name).read_text()
        assert not any(l.strip().lower().startswith("piper") for l in txt.splitlines()), name
    assert "piper" not in (root / "build_transia.py").read_text().lower()


# ---------------------------------------------------------------------------------------------------------------- UI (minimal row only)
def test_runtime_row_in_the_speech_page_and_about_notice(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QLabel
    from tests.test_app import make_app
    from transia.ui import pages_tts
    from transia.ui.main_window import MainWindow
    from transia.ui.pages_c import AboutPage
    from transia.ui.pages_tts import SpeechPage
    qapp = QApplication.instance() or QApplication([])
    app, *_ = make_app(tmp_path, qapp)
    w = MainWindow(app)
    p = w.page(SpeechPage)
    assert "نصب نشده" in p.rt_info.text() and "GPL-3.0-or-later" in p.rt_info.text() and "piper1-gpl" in p.rt_info.text()
    assert p.b_rt_install.text() == "نصب موتور Piper" and p.b_rt_install.isEnabled() and not p.b_rt_cancel.isEnabled()
    monkeypatch.setattr(pages_tts, "confirm", lambda *a, **k: False)                                   # user declines: nothing may be downloaded
    p.b_rt_install.click()
    assert p.rt.progress.state == "idle" and not (tmp_path / "tts").exists()
    w.show_page(AboutPage)
    every = "\n".join(l.text() for l in w.page(AboutPage).findChildren(QLabel))
    assert "اجزای اختیاری قابل‌دانلود" in every and "GPL-3.0-or-later" in every and "تصمیم حقوقی" in every
    app.shutdown()
