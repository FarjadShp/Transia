"""Offline model manager against a LOCAL fake of the Piper repository (manifest, Range requests, corrupt files)."""
import hashlib
import http.server
import json
import threading
import time

import pytest
import requests

from transia.tts.models import ModelError, PiperModelManager

ONNX = bytes(range(256)) * 4000            # ~1 MB
CFG = json.dumps({"audio": {"sample_rate": 22050}}).encode()


def md5(b): return hashlib.md5(b).hexdigest()


def manifest():
    def entry(name, family, locale, onnx=ONNX, cfg=CFG, extra=None):
        base = f"{family}/{locale}/{name}/medium/{locale}-{name}-medium"
        files = {base + ".onnx": {"size_bytes": len(onnx), "md5_digest": md5(onnx)},
                 base + ".onnx.json": {"size_bytes": len(cfg), "md5_digest": md5(cfg)}}
        files.update(extra or {})
        return {"key": f"{locale}-{name}-medium", "name": name, "quality": "medium", "num_speakers": 1,
                "language": {"code": locale, "family": family}, "files": files}
    m = {}
    for e in (entry("amir", "fa", "fa_IR", extra={"fa/fa_IR/amir/medium/MODEL_CARD": {"size_bytes": 5, "md5_digest": "x"}}),
              entry("gyro", "fa", "fa_IR"), entry("lessac", "en", "en_US")):
        m[e["key"]] = e
    broken = entry("broken", "fa", "fa_IR")
    broken["files"] = {k: v for k, v in broken["files"].items() if k.endswith(".onnx")}        # no config: unusable -> must be hidden
    m[broken["key"]] = broken
    return m


class Handler(http.server.BaseHTTPRequestHandler):
    corrupt = False
    hits = []

    def log_message(self, *a): pass

    def do_GET(self):
        Handler.hits.append((self.path, self.headers.get("Range")))
        if self.path.endswith("voices.json"):
            return self._send(200, json.dumps(manifest()).encode())
        if self.path.endswith("MODEL_CARD"):
            return self._send(200, b"License: MIT\n")
        body = ONNX if self.path.endswith(".onnx") else CFG if self.path.endswith(".onnx.json") else None
        if body is None:
            return self._send(404, b"")
        if Handler.corrupt and self.path.endswith(".onnx"):
            body = b"\x00" * len(body)
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            if start >= len(body):
                return self._send(416, b"")
            return self._send(206, body[start:])
        self._send(200, body)

    def _send(self, code, body):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


@pytest.fixture()
def server():
    Handler.corrupt, Handler.hits = False, []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()


def mgr(tmp_path, base):
    return PiperModelManager(tmp_path / "models", manifest_url=base + "voices.json", files_base=base + "files/", card_base=base + "blob/")


def wait_state(m, key, states, t=10):
    end = time.time() + t
    while time.time() < end:
        p = m.progress(key)
        if p and p.state in states:
            return p
        time.sleep(0.02)
    raise AssertionError(f"state not reached: {m.progress(key)}")


def test_catalog_lists_only_complete_persian_models(tmp_path, server):
    entries, note = mgr(tmp_path, server).fetch_catalog("fa")
    assert [e.name for e in entries] == ["amir", "gyro"] and note == ""        # english + config-less entry are not offered
    assert entries[0].size == len(ONNX) + len(CFG)


def test_catalog_falls_back_to_the_last_downloaded_manifest_when_offline(tmp_path, server):
    m = mgr(tmp_path, server)
    m.fetch_catalog("fa")
    off = PiperModelManager(tmp_path / "models", manifest_url="http://127.0.0.1:9/voices.json")
    entries, note = off.fetch_catalog("fa")
    assert len(entries) == 2 and "دریافت نشد" in note
    empty = PiperModelManager(tmp_path / "other", manifest_url="http://127.0.0.1:9/voices.json").fetch_catalog("fa")
    assert empty[0] == [] and empty[1]


def test_download_verifies_and_installs_outside_the_app_folder(tmp_path, server):
    m = mgr(tmp_path, server)
    e = m.fetch_catalog("fa")[0][0]
    assert m.installed() == [] and m.disk_usage() == 0
    m.start(e)
    p = wait_state(m, e.key, ("done", "error"))
    assert p.state == "done" and p.done == p.total
    inst = m.installed()
    assert [i.key for i in inst] == [e.key] and inst[0].onnx.read_bytes() == ONNX and inst[0].family == "fa"
    assert str(inst[0].onnx).startswith(str(tmp_path / "models" / "piper")) and m.disk_usage() > len(ONNX)
    assert not list((tmp_path / "models").rglob("*.part"))


def test_pause_then_resume_uses_range_and_ends_identical(tmp_path, server):
    m = mgr(tmp_path, server)
    e = m.fetch_catalog("fa")[0][0]
    d = tmp_path / "models" / "piper" / e.key
    d.mkdir(parents=True)
    name = e.file_for(".onnx").split("/")[-1]
    (d / (name + ".part")).write_bytes(ONNX[:300000])                 # simulate an interrupted download
    m.start(e)
    assert wait_state(m, e.key, ("done", "error")).state == "done"
    assert any(r == "bytes=300000-" for _, r in Handler.hits)
    assert m.get_installed(e.key).onnx.read_bytes() == ONNX


def test_corrupt_download_is_rejected_and_nothing_is_installed(tmp_path, server):
    Handler.corrupt = True
    m = mgr(tmp_path, server)
    e = m.fetch_catalog("fa")[0][0]
    m.start(e)
    p = wait_state(m, e.key, ("done", "error"))
    assert p.state == "error" and "MD5" in p.error and m.installed() == []
    assert not list((tmp_path / "models" / "piper" / e.key).glob("*.onnx"))


def test_pause_stops_midway_and_cancel_cleans_up(tmp_path, server, monkeypatch):
    m = mgr(tmp_path, server)
    e = m.fetch_catalog("fa")[0][0]
    import transia.tts.models as mod
    monkeypatch.setattr(mod, "_CHUNK", 4096)
    orig = m._session.get

    def slow_get(*a, **k):
        r = orig(*a, **k)
        it = r.iter_content
        r.iter_content = lambda n: (time.sleep(0.003) or c for c in it(n))
        return r
    m._session.get = slow_get
    m.start(e)
    time.sleep(0.15)
    m.pause(e.key)
    assert wait_state(m, e.key, ("paused", "done")).state == "paused" and m.installed() == []
    m.cancel(e.key)
    m.start(e)                                                    # a cancelled/paused job can be started again
    m.cancel(e.key)
    wait_state(m, e.key, ("cancelled", "done"))
    assert m.progress(e.key).state in ("cancelled", "done")


def test_delete_removes_files_and_frees_space(tmp_path, server):
    m = mgr(tmp_path, server)
    e = m.fetch_catalog("fa")[0][0]
    m.start(e)
    wait_state(m, e.key, ("done",))
    m.delete(e.key)
    assert m.installed() == [] and m.disk_usage() == 0
    with pytest.raises(ModelError):
        m.delete("../evil")


def test_model_card_text_comes_from_the_repository(tmp_path, server):
    m = mgr(tmp_path, server)
    e = m.fetch_catalog("fa")[0][0]
    assert "License" in m.model_card(e)
    gyro = m.fetch_catalog("fa")[0][1]
    with pytest.raises(ModelError):                               # this entry has no card: say so instead of inventing a licence
        m.model_card(gyro)


def test_nothing_is_downloaded_unless_started(tmp_path, server):
    m = mgr(tmp_path, server)
    m.fetch_catalog("fa")
    assert not [h for h in Handler.hits if "/files/" in h[0]]
    assert m.installed() == []


def test_compat_check_flags_missing_package_but_still_allows_download(tmp_path, server, monkeypatch):
    m = mgr(tmp_path, server)
    e = m.fetch_catalog("fa")[0][0]
    monkeypatch.setattr(PiperModelManager, "piper_available", staticmethod(lambda: False))
    ok, msg = m.check_compat(e)
    assert ok and "piper-tts" in msg
