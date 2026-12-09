"""Talks to the language model through an OpenAI-compatible API.

Settings come from backend/.env:
    LLM_API_KEY   the secret key (never sent to the browser, never committed)
    LLM_BASE_URL  the API address, e.g. https://api.openai.com/v1
    LLM_MODEL     the model name
"""

import os
from pathlib import Path

import openai
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

TIMEOUT_SECONDS = 45


class LLMNotConfigured(Exception):
    """The key or model is missing from backend/.env."""


class LLMBusy(Exception):
    """The model service is busy, slow or unreachable. Worth trying again."""


class LLMFailed(Exception):
    """The model service refused the request for a reason a retry won't fix."""


def is_configured() -> bool:
    return bool(os.getenv("LLM_API_KEY", "").strip() and os.getenv("LLM_MODEL", "").strip())


_client = None


def _get_client() -> openai.OpenAI:
    global _client
    if _client is None:
        if not is_configured():
            raise LLMNotConfigured("Set LLM_API_KEY and LLM_MODEL in backend/.env")
        _client = openai.OpenAI(
            api_key=os.getenv("LLM_API_KEY").strip(),
            base_url=os.getenv("LLM_BASE_URL", "").strip() or None,
            timeout=TIMEOUT_SECONDS,
            max_retries=1,
        )
    return _client


def complete(messages: list[dict]) -> str:
    """Send chat messages to the model and return its reply text."""
    client = _get_client()
    try:
        response = client.chat.completions.create(
            model=os.getenv("LLM_MODEL").strip(),
            messages=messages,
            temperature=0.4,
        )
    except (
        openai.RateLimitError,
        openai.APITimeoutError,
        openai.APIConnectionError,
        openai.InternalServerError,
    ) as error:
        raise LLMBusy(str(error)) from error
    except openai.AuthenticationError as error:
        raise LLMNotConfigured("The API key in backend/.env was rejected") from error
    except openai.APIError as error:
        raise LLMFailed(str(error)) from error

    if not response.choices:
        raise LLMBusy("The model returned no reply")
    return response.choices[0].message.content or ""
