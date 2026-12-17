"""One small door to the AI services. Every Module 1 AI call goes through ask_json().

- Providers and models are one setting each, below. Try 1: Gemini. Try 2: Groq if GROQ_API_KEY is set,
  otherwise the Gemini backup model. Never more than two tries.
- Keys are read from .env and are never printed or logged.
- 6-second timeout per try, enforced here (Google refuses server deadlines under 10 s).
- "Limit reached" (HTTP 429) means: give up at once, no retry, caller uses its fallback.
- An answer is reused only when the inputs are exactly the same: in memory, and from the saved-answers file
  (so a demo can replay). Pass --fresh to a script, or set FRESH = True, to ignore saved answers.
- ask_json() never raises. It returns (answer or None, note). When answer is None the note starts with the
  reason: "no key", "limit", "too slow", "broken answer" or "failed".
"""
import hashlib
import json
import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Slow
from pathlib import Path

MODEL = "gemini-3.5-flash-lite"
BACKUP_MODEL = "gemini-3.1-flash-lite"
GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
KEY_NAME, GROQ_KEY_NAME = "GEMINI_API_KEY", "GROQ_API_KEY"
TIMEOUT_SECONDS = 6               # our limit, enforced here with a timer
SERVER_DEADLINE_SECONDS = 10      # Google refuses deadlines under 10 s, so the HTTP layer gets 10
TRIES = 2
LIMIT_PAUSE_SECONDS = 60          # after a 429, skip the AI for this long so parallel agents don't hammer it

HERE = Path(__file__).resolve().parent
_ENV = HERE.parent / ".env"
SAVED_PATH = HERE / "saved_answers.json"
FRESH = "--fresh" in sys.argv

log = logging.getLogger("module1.ai")
_cache: dict[str, dict] = {}
_saved = None
_lock = threading.Lock()
_limit_until = 0.0                # every model is at its limit until then
_model_limited: dict = {}         # model -> time its own limit pause ends (each model has its own quota)
_client = None
_pool = ThreadPoolExecutor(max_workers=8)


def _env(name):
    if os.environ.get(name):
        return os.environ[name]
    if _ENV.exists():
        for line in _ENV.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == name and v.strip():
                return v.strip().strip('"').strip("'")
    return None


def _key():
    return _env(KEY_NAME)


def _groq_key():
    return _env(GROQ_KEY_NAME)


def has_key() -> bool:
    return bool(_key() or _groq_key())


def _models():
    tries = [MODEL] if _key() else []
    if _groq_key():
        tries.append(GROQ_MODEL)
    elif _key():
        tries.append(BACKUP_MODEL)
    return tries[:TRIES]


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


class LimitReached(Exception):
    code = 429


def _is_limit(err) -> bool:
    return getattr(err, "code", None) == 429 or "RESOURCE_EXHAUSTED" in str(err)


def _call_groq(system, user, schema):
    import httpx
    r = httpx.post(GROQ_URL, timeout=SERVER_DEADLINE_SECONDS,
                   headers={"Authorization": f"Bearer {_groq_key()}"},
                   json={"model": GROQ_MODEL, "temperature": 0,
                         "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                         "response_format": {"type": "json_schema", "json_schema": {
                             "name": "answer", "strict": True, "schema": schema}}})
    if r.status_code == 429:
        raise LimitReached("groq 429")
    if r.status_code >= 400:
        raise RuntimeError(f"groq HTTP {r.status_code}")
    return json.loads(r.json()["choices"][0]["message"]["content"])


def _call(model, system, user, schema):
    if model == GROQ_MODEL:
        return _call_groq(system, user, schema)
    from google.genai import types
    r = _get_client().models.generate_content(
        model=model, contents=user,
        config=types.GenerateContentConfig(system_instruction=system, temperature=0,
                                           response_mime_type="application/json",
                                           response_json_schema=schema))
    return json.loads(r.text)


# ---------- saved answers ----------
def _load_saved():
    global _saved
    if _saved is None:
        try:
            _saved = json.loads(SAVED_PATH.read_text(encoding="utf-8")) if SAVED_PATH and SAVED_PATH.exists() else {}
        except (OSError, ValueError):
            _saved = {}
    return _saved


def _save(key, answer, model):
    if not SAVED_PATH:
        return
    with _lock:
        _load_saved()[key] = {"model": model, "answer": answer}
        SAVED_PATH.write_text(json.dumps(_saved, indent=1, sort_keys=True), encoding="utf-8")


def _safe(text):
    for k in (_key(), _groq_key()):
        if k:
            text = text.replace(k, "***")
    return text


def ask_json(system: str, user: str, schema: dict, check=None):
    """Ask for JSON matching schema. check(answer) may raise ValueError to count the answer as broken.
    Returns (answer, note). answer is None when the caller must use its fallback."""
    global _limit_until
    key = hashlib.sha256(json.dumps([system, user, schema], sort_keys=True).encode()).hexdigest()
    with _lock:
        if key in _cache:
            return _cache[key], "same inputs, earlier answer reused"
    if not FRESH:
        hit = _load_saved().get(key)
        if hit is not None:
            try:
                if check:
                    check(hit["answer"])
                with _lock:
                    _cache[key] = hit["answer"]
                return hit["answer"], f"saved answer from {hit['model']} (run with --fresh to ask again)"
            except ValueError:
                pass                                     # a saved answer that no longer passes is not used
    if not has_key():
        return None, f"no key: no {KEY_NAME} or {GROQ_KEY_NAME} in .env"
    if time.time() < _limit_until:
        return None, "limit: AI limit reached earlier; not asking again yet"
    problems, kinds = [], []
    for model in _models():
        if time.time() < _model_limited.get(model, 0):
            continue                                     # this model is resting; its backup has its own quota
        try:
            if model != GROQ_MODEL:
                _get_client()                            # set up outside the 6 s timer: start-up is not slowness
            answer = _pool.submit(_call, model, system, user, schema).result(timeout=TIMEOUT_SECONDS)
            if check:
                check(answer)
            with _lock:
                _cache[key] = answer
            _save(key, answer, model)
            return answer, model
        except Exception as e:                           # never let the AI break the control room
            if _is_limit(e):
                _model_limited[model] = time.time() + LIMIT_PAUSE_SECONDS
                problems.append(f"{model}: at its limit")
                kinds.append("limit")
                continue
            if isinstance(e, Slow) or "timeout" in str(e).lower() or "Timeout" in type(e).__name__:
                kinds.append("too slow")
                problems.append(f"{model}: too slow (over {TIMEOUT_SECONDS} s)")
                continue
            kinds.append("broken answer" if isinstance(e, ValueError) else "failed")
            text = type(e).__name__ + (f" {e.code}" if hasattr(e, "code") else "")
            msg = str(getattr(e, "message", "") or (e if isinstance(e, ValueError) else ""))
            if msg:
                text += f": {msg[:120]}"
            problems.append(_safe(f"{model}: {text}"))
    if kinds and all(k == "limit" for k in kinds) or (not kinds and _models()):
        _limit_until = min(_model_limited.values(), default=time.time() + LIMIT_PAUSE_SECONDS)
        note = "limit: AI limit reached (" + ", ".join(_models()) + "); fallback used at once"
        log.warning(note)
        return None, note
    kind = kinds[-1] if kinds else "failed"
    note = f"{kind}: AI failed {len(problems)}x (" + "; ".join(problems) + ")"
    log.warning(note)
    return None, note
