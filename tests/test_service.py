import json

from transia.core.service import ORIGIN_ENGINE, ORIGIN_SKIPPED, ORIGIN_TM, TranslationService
from transia.core.tm import TranslationMemory
from transia.engines.base import TranslationEngine
from transia.engines.errors import AuthError, NetworkError, RateLimitError


class Stub(TranslationEngine):
    id, max_batch = "stub", 3

    def __init__(self, fn=None):
        super().__init__()
        self.calls, self.fn = [], fn

    @property
    def model_name(self):
        return "m1"

    def translate_batch(self, texts, ctx):
        self.calls.append(list(texts))
        if self.fn:
            return self.fn(texts)
        return [f"فا:{t}" for t in texts]


def svc(engine, **kw):
    tm = TranslationMemory()
    clock = kw.pop("clock", None)
    extra = {"clock": clock} if clock else {}
    return TranslationService(lambda: engine, tm, **kw, **extra), tm


def test_translates_stores_and_never_resends():
    e = Stub()
    s, tm = svc(e)
    r1 = s.translate_block("JASON: Where are you going? Stay here.")
    assert r1.speaker == "JASON" and r1.complete and [x.origin for x in r1.sentences] == [ORIGIN_ENGINE] * 2
    assert tm.count() == 2 and e.calls == [["Where are you going?", "Stay here."]]
    r2 = s.translate_block("jason:  where are YOU going?   stay here.")        # same text, noisy
    assert r2.complete and all(x.origin == ORIGIN_TM for x in r2.sentences) and len(e.calls) == 1


def test_only_new_sentences_are_sent_and_duplicates_collapsed():
    e = Stub()
    s, tm = svc(e)
    tm.put("Hello.", "سلام.", "en", "fa")
    r = s.translate_block("Hello. Go now. Go now.")
    assert e.calls == [["Go now."]] and r.translation == "سلام. فا:Go now. فا:Go now."


def test_symbols_only_are_skipped_without_engine_call():
    e = Stub()
    s, _ = svc(e)
    r = s.translate_block("... !!")
    assert e.calls == [] and r.sentences[0].origin == ORIGIN_SKIPPED and r.complete


def test_batches_split_by_engine_max_batch():
    e = Stub()
    s, _ = svc(e)
    s.translate_block("One a. Two b. Three c. Four d. Five e.")
    assert [len(c) for c in e.calls] == [3, 2]


def test_partial_result_retries_missing_one_by_one_and_never_stores_blank():
    seen = {"n": 0}

    def fn(texts):
        seen["n"] += 1
        if len(texts) > 1:
            return ["الف", None, "  "][: len(texts)]
        return ["ب" if texts[0] == "Two b." else None]

    e = Stub(fn)
    s, tm = svc(e)
    r = s.translate_block("One a. Two b. Three c.")
    assert [x.translation for x in r.sentences] == ["الف", "ب", None] and not r.complete
    assert tm.count() == 2 and tm.get("Three c.", "en", "fa") is None


def test_wrong_length_answer_is_rejected_as_a_whole():
    e = Stub(lambda t: ["x"])
    s, tm = svc(e)
    r = s.translate_block("One a. Two b.")
    assert tm.count() == 0 and r.error and not r.complete


def test_offline_uses_memory_and_never_calls_engine():
    e = Stub()
    s, tm = svc(e, offline_only=True)
    tm.put("Hi there.", "سلام.", "en", "fa")
    r = s.translate_block("Hi there. New line.")
    assert e.calls == [] and r.sentences[0].translation == "سلام." and r.sentences[1].translation is None


def test_network_failure_opens_breaker_then_recovers():
    t = {"now": 0.0}

    def boom(_):
        raise NetworkError("down")

    e = Stub(boom)
    s, tm = svc(e, clock=lambda: t["now"], breaker_threshold=2, breaker_cooldown=30)
    s.translate_block("Aaa bbb.")
    s.translate_block("Ccc ddd.")
    assert s.breaker_open() and len(e.calls) == 2
    r = s.translate_block("Eee fff.")
    assert len(e.calls) == 2 and r.error                      # no hammering during cooldown
    tm.put("Cached.", "کش.", "en", "fa")
    assert s.translate_block("Cached.").complete              # TM still works while offline
    t["now"] = 31
    e.fn = None
    assert not s.breaker_open() and s.translate_block("Eee fff.").complete and not s.breaker_open()


def test_rate_limit_respects_retry_after_and_auth_does_not_trip():
    t = {"now": 0.0}

    def limited(_):
        raise RateLimitError("slow down", retry_after=10)

    e = Stub(limited)
    s, _ = svc(e, clock=lambda: t["now"])
    s.translate_block("Aaa bbb.")
    assert s.breaker_open()
    t["now"] = 11
    assert not s.breaker_open()

    def bad(_):
        raise AuthError("bad key")

    s2, _ = svc(Stub(bad), breaker_threshold=1)
    r = s2.translate_block("Aaa bbb.")
    assert r.error and "bad key" in r.error and not s2.breaker_open()


def test_stale_revision_cancels_before_network():
    e = Stub()
    s, _ = svc(e)
    r = s.translate_block("Hello there.", is_current=lambda: False)
    assert e.calls == [] and r.error == "cancelled"


def test_no_engine_selected():
    s = TranslationService(lambda: None, TranslationMemory())
    assert "موتور" in s.translate_block("Hello there.").error


def test_global_bank_is_read_but_game_bank_is_written():
    e = Stub()
    game, glob = TranslationMemory(), TranslationMemory()
    glob.put("Shared line.", "خط مشترک.", "en", "fa")
    s = TranslationService(lambda: e, game, [glob])
    s.translate_block("Shared line. Own line.")
    assert e.calls == [["Own line."]] and game.count() == 1 and glob.count() == 1


def test_concurrent_identical_requests_cost_one_engine_call():
    import threading, time
    e = Stub(lambda t: (time.sleep(0.15), [f"فا:{x}" for x in t])[1])
    s, tm = svc(e)
    results = []
    ts = [threading.Thread(target=lambda: results.append(s.translate_block("Same line here."))) for _ in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(e.calls) == 1 and all(r.complete for r in results) and tm.count() == 1


def test_prompt_only_sent_to_prompt_engines():
    seen = {}

    class P(Stub):
        uses_prompt = True

    class NP(Stub):
        uses_prompt = False

    for cls in (P, NP):
        e = cls(lambda t: [f"x{i}" for i in range(len(t))])
        orig = e.translate_batch
        e.translate_batch = lambda texts, ctx, _o=orig, _c=cls.__name__: (seen.setdefault(_c, ctx.style_prompt), _o(texts, ctx))[1]
        s, _ = svc(e)
        s.translate_block("Hello there.", style_prompt="CUSTOM")
    assert seen == {"P": "CUSTOM", "NP": ""}


def test_persian_half_space_survives_end_to_end():
    e = Stub(lambda t: ["می‌روم"] * len(t))
    s, tm = svc(e)
    r = s.translate_block("I am going.")
    assert "\u200c" in r.translation and "\u200c" in tm.get("I am going.", "en", "fa").translation
