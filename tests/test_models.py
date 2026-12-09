"""Downloading the current model list from the service (Gemini / OpenAI / local servers) and the picker UI."""
import pytest

from transia.engines.errors import AuthError, BadResponseError, EngineError, NetworkError
from transia.engines.llm import GeminiEngine, LocalAIEngine, OpenAIEngine, sort_models


class Net:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get_json(self, url, headers=None, timeout=None):
        self.calls.append((url, headers or {}))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def post_json(self, *a, **k):
        raise AssertionError("listing models must not POST")

    def warm(self, *a, **k):
        return True


def test_sort_puts_latest_aliases_first_then_highest_versions():
    assert sort_models(["gemini-2.5-pro", "gemini-flash-latest", "gemini-3.6-flash", "gemini-2.5-flash", "gemini-3.6-flash"]) == \
        ["gemini-flash-latest", "gemini-3.6-flash", "gemini-2.5-flash", "gemini-2.5-pro"]


def test_gemini_lists_text_models_across_pages_with_the_key_in_a_header():
    page1 = {"models": [
        {"name": "models/gemini-3.6-flash", "supportedGenerationMethods": ["generateContent", "countTokens"]},
        {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
        {"name": "models/gemini-3.6-flash-image", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-live-x", "supportedGenerationMethods": ["generateContent"]}], "nextPageToken": "T2"}
    page2 = {"models": [{"name": "models/gemini-flash-latest", "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/gemini-2.5-flash-preview-tts", "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/gemini-3.6-flash", "supportedGenerationMethods": ["generateContent"]}]}
    net = Net(page1, page2)
    assert GeminiEngine("KEY", http=net).list_models() == ["gemini-flash-latest", "gemini-3.6-flash"]
    assert len(net.calls) == 2 and "pageToken=T2" in net.calls[1][0]
    assert all("KEY" not in url and h["x-goog-api-key"] == "KEY" for url, h in net.calls)


def test_gemini_list_errors():
    with pytest.raises(AuthError):
        GeminiEngine("", http=Net()).list_models()
    with pytest.raises(NetworkError):
        GeminiEngine("K", http=Net(NetworkError("down"))).list_models()
    with pytest.raises(BadResponseError):
        GeminiEngine("K", http=Net({"models": "oops"})).list_models()
    with pytest.raises(EngineError):
        GeminiEngine("K", http=Net({"models": []})).list_models()


def test_openai_lists_chat_models_only():
    net = Net({"data": [{"id": "gpt-5.1"}, {"id": "text-embedding-3-small"}, {"id": "whisper-1"}, {"id": "dall-e-3"},
                        {"id": "gpt-4.1-mini"}, {"id": "gpt-4o-mini-tts"}, {"id": "omni-moderation-latest"}, {"id": "o4-mini"}]})
    assert set(OpenAIEngine("sk-1", http=net).list_models()) == {"gpt-5.1", "gpt-4.1-mini", "o4-mini"}
    assert net.calls[0][0] == "https://api.openai.com/v1/models" and net.calls[0][1]["Authorization"] == "Bearer sk-1"
    with pytest.raises(AuthError):
        OpenAIEngine("", http=Net()).list_models()
    with pytest.raises(BadResponseError):
        OpenAIEngine("k", http=Net({"nope": 1})).list_models()


def test_local_server_lists_models_without_a_key_and_skips_embedding_models():
    net = Net({"data": [{"id": "qwen3:8b"}, {"id": "nomic-embed-text"}, {"id": "llama3.2:3b"}]})
    out = LocalAIEngine("http://localhost:1234/v1", http=net).list_models()
    assert set(out) == {"qwen3:8b", "llama3.2:3b"} and net.calls[0][0] == "http://localhost:1234/v1/models" and net.calls[0][1] == {}


def test_local_falls_back_to_ollamas_native_listing():
    net = Net(EngineError("خطای درخواست (404): not found"), {"models": [{"name": "qwen3:8b"}, {"name": "all-minilm:embed"}]})
    assert LocalAIEngine("http://localhost:11434/v1", http=net).list_models() == ["qwen3:8b"]
    assert net.calls[1][0] == "http://localhost:11434/api/tags"
    with pytest.raises(NetworkError):                                                     # server not running: no pointless fallback
        LocalAIEngine(http=Net(NetworkError("refused"))).list_models()
    first = EngineError("خطای درخواست (404): x")
    with pytest.raises(EngineError):
        LocalAIEngine(http=Net(first, EngineError("also 404"))).list_models()


def test_engines_without_models_say_so():
    from transia.engines.google import GoogleCloudEngine
    with pytest.raises(EngineError):
        GoogleCloudEngine("k", http=Net()).list_models()
