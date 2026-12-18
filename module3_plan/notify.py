"""Phone notifications through ntfy.sh.

Control -> phones (one per job):
    {"id", "dispatch_id", "department", "unit", "option_id", "kind", "title", "text"}
    kind: GO_AND_WAIT | GO | WAIT | UPDATE | STAND_DOWN | REMINDER
    The colour on the phone comes from the ntfy tag for the kind (TAGS); titles and texts carry no emoji.
Phones -> control (sent by the notification's buttons):
    {"id", "dispatch_id", "department", "unit", "option_id", "state", "minutes"}
    state: reached | done | late | failed; minutes is 10 or 20 for late, otherwise 0.

Channel names come only from .env (NTFY_POLICE, NTFY_EB, NTFY_FIRE_RESCUE,
NTFY_FLOOD, NTFY_REPLY). They are never written in code and never printed.

CLI:  python -m module3_plan.notify test police
"""
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

NTFY = "https://ntfy.sh"
TIMEOUT_SECONDS = 5
PREFIX = "SIMULATED EXERCISE"
FAILED_NOTE = "Not sent, call them"

CHANNEL_NAMES = {
    "police": "NTFY_POLICE",
    "eb": "NTFY_EB",
    "fire_rescue": "NTFY_FIRE_RESCUE",
    "flood": "NTFY_FLOOD",
}
REPLY_NAME = "NTFY_REPLY"

KINDS = ("GO_AND_WAIT", "GO", "WAIT", "UPDATE", "STAND_DOWN", "REMINDER")
STATES = ("reached", "done", "late", "failed")
BUTTONS = {
    "GO": ("reached", "done", "problem"),
    "UPDATE": ("reached", "done", "problem"),
    "REMINDER": ("reached", "done", "problem"),
    "GO_AND_WAIT": ("reached", "problem"),
    "WAIT": ("problem",),
    "STAND_DOWN": (),
}
LABELS = {"reached": "Reached", "done": "Done", "problem": "Problem"}
TAGS = {                                # ntfy shows these as a coloured dot before the title
    "GO": ["green_circle"],
    "WAIT": ["yellow_circle"],
    "GO_AND_WAIT": ["yellow_circle"],
    "UPDATE": ["orange_circle"],
    "STAND_DOWN": ["white_circle"],
    "REMINDER": ["large_blue_circle"],
}
PROBLEM_CHOICES = (("10 min late", "late", 10), ("20 min late", "late", 20), ("Can't do it", "failed", 0))
MESSAGE_KEYS = ("id", "dispatch_id", "department", "unit", "option_id", "kind", "title", "text")
REPLY_KEYS = ("id", "dispatch_id", "department", "unit", "option_id", "state", "minutes")

_ENV = Path(__file__).resolve().parent.parent / ".env"
_DATA = Path(__file__).resolve().parent.parent / "data"
_TEAMS = None                          # unit id -> team name, read once

# Module state survives Streamlit reruns: the module is imported once per server process.
_lock = threading.Lock()
_sent: dict[str, dict] = {}            # message id -> status returned the first time
_seen_replies: set[str] = set()        # reply ids already handed to control
_ntfy_seen: set[str] = set()           # ntfy event ids already read
_started = int(time.time())            # replies published before this are old
_since: str = str(_started)            # where the next poll starts


def _env(name):
    if os.environ.get(name):
        return os.environ[name].strip()
    try:
        if _ENV.exists():
            for line in _ENV.read_text(encoding="utf-8").splitlines():
                k, _, v = line.partition("=")
                if k.strip() == name and v.strip():
                    return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return None


# ---------- HTTP (replaced by fakes in tests) ----------

def _post(url, payload):
    """POST JSON. Returns True on a 2xx answer, raises otherwise."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as r:
        return 200 <= r.status < 300


def _get(url):
    """GET. Returns the body as text."""
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as r:
        return r.read().decode("utf-8", errors="replace")


# ---------- building notifications ----------

def _title(text):
    text = str(text or "").strip()
    if text.upper().startswith(PREFIX):
        return text
    return f"{PREFIX}: {text}" if text else PREFIX


def _reply(msg, state, minutes, suffix):
    return {
        "id": f"{msg['id']}:{suffix}",
        "dispatch_id": msg["dispatch_id"],
        "department": msg["department"],
        "unit": msg["unit"],
        "option_id": msg["option_id"],
        "state": state,
        "minutes": minutes,
    }


def _reply_action(label, reply, reply_topic):
    return {
        "action": "http",
        "label": label,
        "url": f"{NTFY}/{reply_topic}",
        "method": "POST",
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(reply),
        "clear": True,
    }


def _team(unit):
    """The team's name from data/units.json ("Fire engine 1"), or the unit id if it is not there."""
    global _TEAMS
    if _TEAMS is None:
        try:
            _TEAMS = {u["id"]: u["name"] for u in json.loads((_DATA / "units.json").read_text(encoding="utf-8"))}
        except (OSError, ValueError, KeyError, TypeError):
            _TEAMS = {}
    return _TEAMS.get(unit, unit)


def _problem_notification(msg, topic, reply_topic):
    """The second notification Problem publishes: how late, or can't do it."""
    actions = [
        _reply_action(label, _reply(msg, state, minutes, f"{state}{minutes or ''}"), reply_topic)
        for label, state, minutes in PROBLEM_CHOICES
    ]
    return {
        "topic": topic,
        "title": _title(f"Problem: {msg['title']}"),
        "message": f"{_team(msg['unit'])}: what is the problem?",
        "priority": 4,
        "actions": actions,
    }


def build(msg, topic, reply_topic):
    """The ntfy JSON publish body for one job."""
    actions = []
    for b in BUTTONS[msg["kind"]]:
        if b == "problem":
            actions.append({
                "action": "http",
                "label": LABELS[b],
                "url": NTFY,
                "method": "POST",
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps(_problem_notification(msg, topic, reply_topic)),
                "clear": True,
            })
        else:
            actions.append(_reply_action(LABELS[b], _reply(msg, b, 0, b), reply_topic))
    note = {
        "topic": topic,
        "title": _title(msg["title"]),
        "message": str(msg["text"]),
        "priority": 4 if msg["kind"] in ("GO", "GO_AND_WAIT", "REMINDER") else 3,
        "tags": list(TAGS[msg["kind"]]),
    }
    if actions:
        note["actions"] = actions
    return note


def _check(msg):
    """Returns an error string, or None if the message is usable."""
    if not isinstance(msg, dict):
        return "not a message"
    for k in MESSAGE_KEYS:
        if k not in msg:
            return f"missing {k}"
    if msg["kind"] not in KINDS:
        return f"unknown kind {msg['kind']!r}"
    if msg["department"] not in CHANNEL_NAMES:
        return f"unknown department {msg['department']!r}"
    return None


# ---------- public ----------

def send(messages, post=None):
    """Send one notification per job, each id once. Returns {id: {"status", "note"}}.

    Never raises. A message already sent (even on an earlier Streamlit rerun)
    is not sent again; its first status is returned.
    """
    post = post or _post
    out = {}
    try:
        messages = list(messages or [])
    except Exception:
        return out
    for msg in messages:
        mid = msg.get("id") if isinstance(msg, dict) else None
        if not isinstance(mid, str) or not mid:
            continue
        with _lock:
            if mid in _sent:
                out[mid] = _sent[mid]
                continue
            _sent[mid] = {"status": "Sending", "note": ""}   # claim it before posting
        status = _send_one(msg, post)
        with _lock:
            _sent[mid] = status
        out[mid] = status
    return out


def _failed(why=""):
    return {"status": "Failed", "note": FAILED_NOTE, "why": why}


def _send_one(msg, post):
    try:
        err = _check(msg)
        if err:
            return _failed(err)
        topic = _env(CHANNEL_NAMES[msg["department"]])
        reply_topic = _env(REPLY_NAME)
        if not topic:
            return _failed(f"no {CHANNEL_NAMES[msg['department']]} in .env")
        if not reply_topic and BUTTONS[msg["kind"]]:
            return _failed(f"no {REPLY_NAME} in .env")
        if post(NTFY, build(msg, topic, reply_topic)):
            return {"status": "Sent", "note": ""}
        return _failed("ntfy refused it")
    except Exception as e:  # network, timeout, bad data: never crash the app
        return _failed(type(e).__name__)


def _check_reply(r):
    if not isinstance(r, dict):
        return False
    if any(k not in r for k in REPLY_KEYS):
        return False
    if not all(isinstance(r[k], str) and r[k] for k in REPLY_KEYS if k not in ("minutes",)):
        return False
    if r["state"] not in STATES or r["department"] not in CHANNEL_NAMES:
        return False
    m = r["minutes"]
    if not isinstance(m, int) or isinstance(m, bool):
        return False
    if r["state"] == "late":
        return m in (10, 20)
    return m == 0


def read_replies(get=None):
    """New, well formed replies since the last call. Never raises."""
    global _since
    get = get or _get
    reply_topic = _env(REPLY_NAME)
    if not reply_topic:
        return []
    url = f"{NTFY}/{urllib.parse.quote(reply_topic)}/json?poll=1&since={urllib.parse.quote(_since)}"
    try:
        body = get(url)
    except Exception:
        return []
    out = []
    for line in str(body or "").splitlines():
        try:
            ev = json.loads(line)
            if not isinstance(ev, dict) or ev.get("event") != "message":
                continue
            eid = ev.get("id")
            if eid in _ntfy_seen:
                continue
            if isinstance(eid, str) and eid:
                _ntfy_seen.add(eid)
                _since = eid
            t = ev.get("time")
            if isinstance(t, (int, float)) and t < _started:
                continue                            # from before this run
            reply = json.loads(ev.get("message", ""))
        except Exception:
            continue
        if not _check_reply(reply):
            continue
        with _lock:
            if reply["id"] in _seen_replies:
                continue
            _seen_replies.add(reply["id"])
        out.append({k: reply[k] for k in REPLY_KEYS})
    return out


# ---------- CLI ----------

def _test(department):
    if department not in CHANNEL_NAMES:
        print(f"Unknown department {department!r}. Use one of: {', '.join(CHANNEL_NAMES)}")
        return 2
    run = uuid.uuid4().hex[:8]
    msg = {
        "id": f"test-{run}",
        "dispatch_id": f"test-dispatch-{run}",
        "department": department,
        "unit": "TEST-UNIT",
        "option_id": "test",
        "kind": "GO",
        "title": "Test message",
        "text": "This is a test. Press a button to check replies reach control.",
    }
    status = send([msg])[msg["id"]]
    print(f"{msg['id']}: {status['status']} {status['note']}".rstrip())
    if status["status"] != "Sent":
        print(f"  why: {status.get('why', '')}")
        return 1
    print("Waiting for replies (Ctrl+C to stop)...", flush=True)
    try:
        while True:
            for r in read_replies():
                print(json.dumps(r), flush=True)
            time.sleep(3)
    except KeyboardInterrupt:
        return 0


def main(argv):
    if len(argv) == 2 and argv[0] == "test":
        return _test(argv[1])
    print("Usage: python -m module3_plan.notify test <police|eb|fire_rescue|flood>")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
