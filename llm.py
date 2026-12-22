"""OpenRouter chat client, and a mock with scripted replies for tests."""
import os

from common import Result, fail, fetch_json

URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"


class OpenRouterLLM:
    def __init__(self):
        self.key = os.environ.get("OPENROUTER_API_KEY", "")
        self.model = os.environ.get("LLM_MODEL") or DEFAULT_MODEL

    def chat(self, system, user):
        result = fetch_json(
            URL,
            {
                "model": self.model,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}],
                "temperature": 0,
                "stop": ["Observation:"],  # the model must not invent tool results
            },
            {"Authorization": f"Bearer {self.key}"},
            timeout=120,
        )
        if not result.ok:
            if "per-day" in str(result.output):
                return fail("failed", "OpenRouter's daily free request limit is used up. "
                                      "Try again tomorrow, or change LLM_MODEL in .env.")
            return result
        try:
            return Result(True, result.output["choices"][0]["message"]["content"] or "")
        except (KeyError, IndexError, TypeError):
            # OpenRouter can report a provider error inside a 200 response.
            return fail("temporary", f"Unexpected LLM response: {str(result.output)[:500]}")


class MockLLM:
    """Replays replies in order and records the prompts it was given."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def chat(self, system, user):
        self.prompts.append(user)
        reply = self.replies.pop(0)
        return reply if isinstance(reply, Result) else Result(True, reply)
