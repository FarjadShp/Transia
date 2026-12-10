"""Source of the Piper worker. It is NOT imported by Transia: it is written to the runtime folder and executed by the
private Python there (a long-lived process: the voice stays loaded, one JSON line in -> one JSON line out)."""

WORKER_SOURCE = r'''
import json, sys, time, wave

def main():
    proto = sys.stdout
    sys.stdout = sys.stderr                      # anything a library prints must not corrupt the protocol channel
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        proto.reconfigure(encoding="utf-8")
    except Exception:
        pass

    def send(obj):
        proto.write(json.dumps(obj, ensure_ascii=False) + "\n")
        proto.flush()

    try:
        try:
            import piper_tts as pm
        except ImportError:
            import piper as pm
        PiperVoice, SynthesisConfig = pm.PiperVoice, pm.SynthesisConfig
        send({"event": "ready", "pid": __import__("os").getpid()})
    except Exception as exc:
        send({"event": "fatal", "error": "%s: %s" % (type(exc).__name__, exc)})
        return
    voice, loaded = None, None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        rid, cmd = req.get("id"), req.get("cmd")
        if cmd == "quit":
            break
        if cmd == "ping":
            send({"id": rid, "ok": True})
            continue
        if cmd != "synth":
            send({"id": rid, "ok": False, "error": "unknown command"})
            continue
        try:
            key = (req["model"], req["config"])
            if key != loaded:
                voice, loaded = None, None
                voice = PiperVoice.load(req["model"], config_path=req["config"], use_cuda=False)
                loaded = key
            t0 = time.perf_counter()
            w = wave.open(req["out"], "wb")
            try:
                voice.synthesize_wav(req["text"], w, syn_config=SynthesisConfig(length_scale=float(req.get("length_scale", 1.0))))
            finally:
                try:
                    w.close()                    # closing an empty WAV raises and would hide the real error
                except Exception:
                    pass
            send({"id": rid, "ok": True, "out": req["out"], "ms": int((time.perf_counter() - t0) * 1000)})
        except Exception as exc:
            send({"id": rid, "ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})

main()
'''
