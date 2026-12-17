"""One small door to the AI service. Every Module 1 AI call goes through ask_json().

- Provider and model are one setting each, below.
- The key is read from .env (GEMINI_API_KEY) and is never printed or logged.
- 6-second timeout, two tries: the main model, then the backup model.
- "Limit reached" (HTTP 429) means: give up at once, no retry, caller uses its fallback.
- An answer is reused only when the inputs are exactly the same.
- ask_json() never raises. It returns (answer or None, note). The note says why the fallback is needed.
"""
import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Slow
from pathlib import Path

PROVIDER = "gemini"
MODEL = "gemini-3.5-flash-lite"
BACKUP_MODEL = "gemini-3.1-flash-lite"
KEY_NAME = "GEMINI_API_KEY"
TIMEOUT_SECONDS = 6               # our limit, enforced here with a timer
SERVER_DEADLINE_SECONDS = 10      # Google refuses deadlines under 10 s, so the HTTP layer gets 10
TRIES = 2
LIMIT_PAUSE_SECONDS = 60          # after a 429, skip the AI for this long so parallel agents don't hammer it

_ENV = Path(__file__).resolve().parent.parent / ".env"
_cache: dict[str, dict] = {}
_lock = threading.Lock()
_limit_until = 0.0
_client = None
_pool = ThreadPoolExecutor(max_workers=8)


def _key():
    if os.environ.get(KEY_NAME):
        return os.environ[KEY_NAME]
    if _ENV.exists():
        for line in _ENV.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == KEY_NAME and v.strip():
                return v.strip().strip('"').strip("'")
    return None


def has_key() -> bool:
    return bool(_key())


def _get_client():
    global _client
    if _client is None:
        from google import genai
        from google.genai import types
        _client = genai.Client(api_key=_key(),
                               http_options=types.HttpOptions(timeout=SERVER_DEADLINE_SECONDS * 1000,
                                                              # no hidden SDK retries: our two tries are the only ones
                                                              retry_options=types.HttpRetryOptions(attempts=1)))
    return _client


def _is_limit(err) -> bool:
    return getattr(err, "code", None) == 429 or "RESOURCE_EXHAUSTED" in str(err)


def _call(model, system, user, schema):
    from google.genai import types
    r = _get_client().models.generate_content(
        model=model, contents=user,
        config=types.GenerateContentConfig(system_instruction=system, temperature=0,
                                           response_mime_type="application/json",
                                           response_json_schema=schema))
    return json.loads(r.text)


def ask_json(system: str, user: str, schema: dict, check=None):
    """Ask for JSON matching schema. check(answer) may raise ValueError to count the answer as broken.
    Returns (answer, note). answer is None when the caller must use its fallback."""
    global _limit_until
    if not has_key():
        return None, f"no {KEY_NAME} in .env"
    if time.time() < _limit_until:
        return None, "AI limit reached earlier; not asking again yet"
    key = hashlib.sha256(json.dumps([PROVIDER, MODEL, BACKUP_MODEL, system, user, schema],
                                    sort_keys=True).encode()).hexdigest()
    with _lock:
        if key in _cache:
            return _cache[key], f"{MODEL} (same inputs, earlier answer reused)"
    problems = []
    try:
        _get_client()                                   # set up outside the 6 s timer: start-up is not slowness
    except Exception as e:
        return None, f"AI client could not start ({type(e).__name__})"
    for model in [MODEL, BACKUP_MODEL][:TRIES]:
        try:
            answer = _pool.submit(_call, model, system, user, schema).result(timeout=TIMEOUT_SECONDS)
            if check:
                check(answer)
            with _lock:
                _cache[key] = answer
            return answer, model
        except Exception as e:                          # never let the AI break the control room
            if _is_limit(e):
                _limit_until = time.time() + LIMIT_PAUSE_SECONDS
                return None, f"AI limit reached ({model}); fallback used at once"
            text = type(e).__name__ + (f" {e.code}" if hasattr(e, "code") else "")
            msg = str(getattr(e, "message", "") or (e if isinstance(e, ValueError) else ""))
            if msg and _key() not in msg:                # never let the key into a note
                text += f": {msg[:120]}"
            if isinstance(e, Slow) or "timeout" in str(e).lower() or "Timeout" in type(e).__name__:
                text = "too slow (over 6 s)"
            problems.append(f"{model}: {text}")
    return None, "AI failed twice (" + "; ".join(problems) + ")"
