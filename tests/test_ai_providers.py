"""AI providers: OpenAI (and compatible servers), Gemini and Anthropic beside Ollama, against simulated APIs."""
import asyncio
import json
import sys
import types

import httpx
import pytest

from qc6 import ai

REPLY = {"title": "Cast iron pans: sizes, care and prices", "description": "x", "steps": [], "reason": "y"}
SEEN = []


def api(req: httpx.Request) -> httpx.Response:
    SEEN.append(req)
    body = json.loads(req.content or b"{}")
    if req.url.host == "api.openai.com" or req.url.host == "llm.local":
        if req.headers.get("authorization") != "Bearer sk-test":
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        assert body["response_format"] == {"type": "json_object"} and body["messages"][0]["role"] == "system"
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(REPLY)}}]})
    if req.url.host == "generativelanguage.googleapis.com":
        if req.headers.get("x-goog-api-key") != "g-test":
            return httpx.Response(403, json={})
        if "missing-model" in req.url.path:
            return httpx.Response(404, json={})
        assert body["generationConfig"]["responseMimeType"] == "application/json" and body["systemInstruction"]["parts"][0]["text"]
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "```json\n" + json.dumps(REPLY) + "\n```"}]}}]})
    return httpx.Response(500)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k in ("QC6_AI_PROVIDER", "QC6_AI_MODEL", "QC6_OPENAI_API_KEY", "OPENAI_API_KEY", "QC6_GEMINI_API_KEY", "GEMINI_API_KEY",
              "QC6_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY", "QC6_OPENAI_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    ai.set_transport(httpx.MockTransport(api))
    SEEN.clear()
    yield monkeypatch
    ai.set_transport(None)
    ai._anthropic_client = None


def run(c):
    return asyncio.run(c)


def test_default_is_ollama_and_unknown_provider_falls_back(env):
    assert ai.config()["provider"] == "ollama" and ai.config()["model"] == ai.DEFAULT_MODEL
    env.setenv("QC6_AI_PROVIDER", "something-else")
    assert ai.config()["provider"] == "ollama"


def test_openai_and_compatible_servers(env):
    env.setenv("QC6_AI_PROVIDER", "openai")
    st = run(ai.status())
    assert not st["ready"] and "QC6_OPENAI_API_KEY" in st["help"] and st["local"] is False
    env.setenv("QC6_OPENAI_API_KEY", "sk-test")
    assert "QC6_AI_MODEL" in run(ai.status())["help"]
    env.setenv("QC6_AI_MODEL", "my-model")
    assert run(ai.status())["ready"] and SEEN == []                  # checking status costs no call
    assert run(ai.chat_json("sys", "user"))["title"] == REPLY["title"]
    assert str(SEEN[-1].url) == "https://api.openai.com/v1/chat/completions"
    env.setenv("QC6_OPENAI_BASE_URL", "http://llm.local:1234/v1/")
    run(ai.chat_json("sys", "user"))
    assert str(SEEN[-1].url) == "http://llm.local:1234/v1/chat/completions"
    env.setenv("QC6_OPENAI_API_KEY", "wrong")
    with pytest.raises(ai.AIUnavailable, match="refused the API key"):
        run(ai.chat_json("sys", "user"))


def test_gemini(env):
    env.setenv("QC6_AI_PROVIDER", "gemini")
    env.setenv("QC6_AI_MODEL", "some-gemini")
    with pytest.raises(ai.AIUnavailable, match="QC6_GEMINI_API_KEY"):
        run(ai.chat_json("sys", "user"))
    env.setenv("QC6_GEMINI_API_KEY", "g-test")
    assert run(ai.chat_json("sys", "user")) == REPLY                 # JSON inside a code fence is still read
    assert SEEN[-1].url.path == "/v1beta/models/some-gemini:generateContent" and "key=" not in str(SEEN[-1].url)
    env.setenv("QC6_AI_MODEL", "missing-model")
    with pytest.raises(ai.AIUnavailable, match="doesn't know the model"):
        run(ai.chat_json("sys", "user"))


def fake_anthropic(stop="end_turn", text=json.dumps(REPLY)):
    """A stand-in for the anthropic package: the same names QC uses (AsyncAnthropic, messages.create, error classes)."""
    mod = types.ModuleType("anthropic")
    calls = []

    class APIStatusError(Exception):
        status_code = 500

    class AuthenticationError(APIStatusError):
        pass

    class NotFoundError(APIStatusError):
        pass

    class RateLimitError(APIStatusError):
        pass

    class APIConnectionError(Exception):
        pass

    class Messages:
        async def create(self, **kw):
            calls.append(kw)
            if kw["model"] == "nope":
                raise NotFoundError()
            return types.SimpleNamespace(stop_reason=stop, content=[types.SimpleNamespace(type="text", text=text)])

    class AsyncAnthropic:
        def __init__(self, api_key=None):
            self.api_key, self.messages = api_key, Messages()
    for c in (APIStatusError, AuthenticationError, NotFoundError, RateLimitError, APIConnectionError, AsyncAnthropic):
        setattr(mod, c.__name__, c)
    return mod, calls


def test_anthropic_through_the_sdk(env):
    env.setenv("QC6_AI_PROVIDER", "anthropic")
    env.setenv("QC6_AI_MODEL", "a-claude-model")
    env.setenv("QC6_ANTHROPIC_API_KEY", "ak-test")
    env.setitem(sys.modules, "anthropic", None)                      # not installed: a plain instruction
    assert "pip install anthropic" in run(ai.status())["help"]
    with pytest.raises(ai.AIUnavailable, match="pip install anthropic"):
        run(ai.chat_json("sys", "user"))
    mod, calls = fake_anthropic()
    env.setitem(sys.modules, "anthropic", mod)
    assert run(ai.status())["ready"]
    assert run(ai.chat_json("sys", "user"))["title"] == REPLY["title"]
    assert calls[-1]["model"] == "a-claude-model" and "JSON object" in calls[-1]["system"] and "temperature" not in calls[-1]
    assert ai._anthropic_client.api_key == "ak-test"
    env.setenv("QC6_AI_MODEL", "nope")
    with pytest.raises(ai.AIUnavailable, match="doesn't know the model"):
        run(ai.chat_json("sys", "user"))
    ai._anthropic_client = None
    mod, _ = fake_anthropic(stop="refusal", text="")
    env.setitem(sys.modules, "anthropic", mod)
    env.setenv("QC6_AI_MODEL", "a-claude-model")
    with pytest.raises(ai.AIUnavailable, match="declined"):
        run(ai.chat_json("sys", "user"))
