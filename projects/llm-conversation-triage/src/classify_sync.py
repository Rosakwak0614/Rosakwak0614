#!/usr/bin/env python3
"""Synchronous Tier 1 classifier for Uplisting conversations. One script.

    export OPENAI_API_KEY=sk-...

    python3 classify_sync.py run --dry-run                    # preview, no API calls
    python3 classify_sync.py run --limit 1 --acknowledge-pii  # smoke test, 1 file
    python3 classify_sync.py run --acknowledge-pii            # everything

Each JSON file becomes its own conversation
  Uplisting copies a guest's whole message history into every booking,
  booking-request and enquiry file for that guest. Before classifying, the script
  scans all files, finds files that share message IDs, and gives each message to
  one file by date. A message sent during a stay belongs to that stay. A message
  between stays is a follow-up to the previous stay if it is within --grace-days
  of that check-out and closer to it than to the next check-in; otherwise it
  belongs to the next stay. Messages after the last stay go to the last stay.

  A file left with no messages of its own whose stay matches, overlaps, or is within
  2 days of another stay in its thread (for example, repeated requests for similar
  dates) is marked duplicate_of that file. It gets the same labels, with no API
  call. Any other file left with no messages is flagged no_own_messages and skipped.

  Conversations longer than --max-conversation-chars keep their start and end and
  are marked truncated = Yes, so Tier 2 knows to read them in full.

Automated messages
  Messages that match an Uplisting automated-message rule, or the lock system's
  access-code messages, are replaced with a one-line marker. The model sees the
  remaining conversation. Pattern matching does not guarantee all access codes or
  personal information are removed; this is not a general anonymisation layer.

Safe to interrupt. Ctrl-C saves what is done so far, and re-running skips any file
that already has a priority_level (use --reclassify to force, --failed-only to retry
just the rows that errored).

Also available:
    python3 classify_sync.py audit        # regex recall check; never sets labels

OPENAI_API_KEY is read from the environment and is never written to disk.
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import re
import signal
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

# --------------------------------------------------------------------------- config

DEFAULT_SOURCE = Path("examples/synthetic")
DEFAULT_TRACKER = Path("local_output/processed_conversations_tracker.csv")
DEFAULT_AUDIT_OUTPUT = Path("local_output/recall_audit.csv")
DEFAULT_MODEL = "gpt-5-mini"
DEFAULT_TIMEZONE = "America/Los_Angeles"
DEFAULT_MAX_CONVERSATION_CHARS = 20_000
DEFAULT_MAX_COMPLETION_TOKENS = 2_000
DEFAULT_REASONING_EFFORT = "low"
DEFAULT_GRACE_DAYS = 14
DEFAULT_RETRIES = 5
DEFAULT_SAVE_EVERY = 10
MAX_TOPICS = 4
EST_OUTPUT_TOKENS = 300  # dry-run cost estimate only
ADJACENT = timedelta(days=2)  # stays this close are treated as the same booking attempt
API_BASE = "https://api.openai.com/v1"

# Historical USD estimates per 1M tokens, retained from the original script.
# These are not current pricing guarantees; dry-run costs are illustrative only.
PRICES = {
    "gpt-5-nano": (0.05, 0.40),
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5": (1.25, 10.00),
}

HEADERS = [
    "JSON filename", "date_processed", "conversation_start_date", "conversation_end_date",
    "guest_name", "host_names", "priority_level", "topics_tagged", "exception_flagged",
    "tier_processed", "insights_extracted", "anomaly_flag", "anomaly_reasons", "confidence",
    "classification_error", "thread_key", "duplicate_of", "messages_used", "truncated",
]
LABEL_FIELDS = ("date_processed", "priority_level", "topics_tagged", "exception_flagged",
                "tier_processed", "insights_extracted", "confidence", "truncated")

# Original staff/profile mappings removed for public distribution.
# Configure only with authorised local values; an empty map flags missing host names.
HOST_BY_PROFILE: dict[str, str] = {}

ALLOWED_TOPICS = [
    "safety_security", "pest_issue", "cleanliness", "maintenance", "heating_cooling",
    "wifi", "lockout_or_access_problem", "early_check_in", "late_check_in", "late_check_out",
    "parking", "noise", "shared_space", "amenities", "house_rules", "booking_change",
    "cancellation_refund", "payment_fee", "complaint_dispute", "location_transport",
    "booking_inquiry", "positive_feedback", "routine", "other",
]

# Host messages that are boilerplate even though no automated-message rule produced them.
AUTOMATED_PATTERNS = [
    ("access-code message", re.compile(r"here is your access code", re.I)),
    ("welcome with access codes", re.compile(r"here are the \w+ (?:personal )?access codes", re.I)),
]
PLACEHOLDER = re.compile(r"\{+\s*[A-Za-z_]+\s*\}+")

# Audit-only patterns. They report potential model misses and never set tracker labels.
AUDIT_PATTERNS = {
    "safety_security": re.compile(r"\b(?:unsafe|safety|danger|police|911|fire|break.?in|stolen|theft|weapon|threat|assault)\b", re.I),
    "pest_issue": re.compile(r"\b(?:bed ?bugs?|cockroaches?|roaches?|mice|mouse|rats?|ants?|pests?)\b", re.I),
    "lockout_or_access_problem": re.compile(r"\b(?:lock(?:ed)?[ -]?out|can.?t get in|cannot get in|code (?:doesn.?t|does not|isn.?t|is not) work|door won.?t open)\b", re.I),
}

CLASSIFICATION_SCHEMA = {
    "name": "tier1_classification",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "priority_level": {"type": "string", "enum": ["High", "Medium", "Low"]},
            "topics_tagged": {"type": "array", "items": {"type": "string", "enum": ALLOWED_TOPICS}},
            "exception_flagged": {"type": "boolean"},
            "confidence": {"type": "number"},
        },
        "required": ["priority_level", "topics_tagged", "exception_flagged", "confidence"],
        "additionalProperties": False,
    },
}

SYSTEM_PROMPT = """You classify short-term-rental guest/host conversations for Tier 1 triage.
Return only the requested JSON schema.

Priority:
- High: urgent safety/security, severe habitability issue, material dispute/escalation, serious unresolved complaint, or a decision needing prompt human judgment.
- Medium: non-urgent operational issue (maintenance, access, amenity, cleanliness), early check-in or late check-out request, a request that needed negotiation, a policy decision, or follow-up, or a long conversation requiring follow-up.
- Low: routine inquiry, coordination, acknowledgement, or positive feedback with no material unresolved issue.

A booking change (dates, guest count) or a guest cancellation that was simply requested and handled is Low. It is Medium only if it needed negotiation, a policy decision, or follow-up, and High only under the High criteria above.

An exception is narrower than severity. Set exception_flagged true only when a human made or must make a discretionary policy override, escalation, compensation/refund exception, relocation, or other non-standard decision. A cancellation, negative sentiment, safety mention, or the word 'policy' alone is not an exception.

Use the entire chronology, including host responses and resolution. Long conversations that require follow-up are Medium. Negative outcomes such as a host cancellation or relocation are High.

Lines shown as [automated message: ...] were sent automatically from templates (check-in instructions, access codes, reminders). Never tag a topic because of them.

Topics:
- Tag a topic only when it was a subject of discussion or a problem in the conversation.
- lockout_or_access_problem: only when the guest could not get in, a code or key did not work, or the guest asked for help getting into the property.
- positive_feedback: only when the guest explicitly praises the stay or property. A polite "thanks" or sign-off is not positive feedback.
- booking_change: only when a change to dates, guest count, or the reservation was requested or made.
- Usually 1 to 3 topics, at most 4, listed most material first.
- routine is only for conversations with nothing more specific. Never combine routine with other topics.

Confidence is confidence in the complete classification from 0 to 1.
Return at least one topic and no duplicates. Confidence must be a number between 0 and 1."""

# --------------------------------------------------------------------------- parsing


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8-sig") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("top-level JSON value must be an object")
    return value


def to_day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def included_items(payload: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [i for i in payload.get("included", []) if isinstance(i, dict) and i.get("type") == kind]


def message_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for item in included_items(payload, "messages"):
        attrs = item.get("attributes") or {}
        inbound = attrs.get("inbound")
        if not isinstance(inbound, bool):
            inbound = str(inbound).strip().lower() in {"true", "1", "yes"}
        result.append({
            "id": str(item.get("id") or ""),
            "content": str(attrs.get("content") or "").strip(),
            "inbound": inbound,
            "timestamp": str(attrs.get("created_at") or ""),
            "profile": str(attrs.get("thumbnail_url") or "").split("?", 1)[0].rstrip("/"),
        })
    return sorted(result, key=lambda message: message["timestamp"])


def compile_template(text: str) -> tuple[re.Pattern, str] | None:
    """Turn an automated-message rule into a regex; placeholders match anything."""
    parts = PLACEHOLDER.split(norm_ws(text))
    anchor = max(parts, key=len)
    if len(anchor.strip()) < 20:
        return None
    return re.compile(".*?".join(re.escape(p) for p in parts), re.S), anchor


def automated_label(content: str, templates: list[tuple[str, re.Pattern, str]]) -> str | None:
    for label, pattern in AUTOMATED_PATTERNS:
        if pattern.search(content):
            return label
    for name, pattern, anchor in templates:
        if anchor in content and pattern.fullmatch(content):
            return name
    return None


def deterministic_row(payload: dict[str, Any], filename: str, messages: list[dict[str, Any]]) -> dict[str, str]:
    attrs = (payload.get("data") or {}).get("attributes") or {}
    timestamps = [message["timestamp"] for message in messages if message["timestamp"]]
    guest = str(attrs.get("guest_name") or attrs.get("preferred_guest_name") or "").strip()
    hosts = sorted({
        HOST_BY_PROFILE[message["profile"]]
        for message in messages
        if not message["inbound"] and message["profile"] in HOST_BY_PROFILE
    })
    start = min(timestamps)[:10] if timestamps else ""
    end = max(timestamps)[:10] if timestamps else ""
    anomalies = []
    if not guest:
        anomalies.append("missing_guest_name")
    if not timestamps:
        anomalies.append("missing_conversation_dates")
    if not messages:
        anomalies.append("missing_messages")
    if not hosts:
        anomalies.append("missing_host_names")
    if start and end and end < start:
        anomalies.append("date_order_inconsistent")
    rejection = str(attrs.get("rejection_reason") or "")
    status = str(attrs.get("status") or "")
    if rejection and status not in {"declined", "not_possible", "expired"}:
        anomalies.append("status_rejection_inconsistent")
    row = {header: "" for header in HEADERS}
    row.update({
        "JSON filename": filename,
        "conversation_start_date": start,
        "conversation_end_date": end,
        "guest_name": guest,
        "host_names": ", ".join(hosts),
        "anomaly_flag": "Yes" if anomalies else "No",
        "anomaly_reasons": ", ".join(anomalies),
        "messages_used": str(len(messages)),
    })
    return row


def conversation_text(payload: dict[str, Any], messages: list[dict[str, Any]], max_chars: int,
                      templates: list[tuple[str, re.Pattern, str]]) -> tuple[str, int, bool]:
    data = payload.get("data") or {}
    attrs = data.get("attributes") or {}
    problematic = attrs.get("problematic")
    lines = [
        f"Record: {data.get('type') or 'unknown'}, status {attrs.get('status') or 'unknown'}, "
        f"stay {attrs.get('check_in') or '?'} to {attrs.get('check_out') or '?'}",
        f"Problematic flag: {problematic if problematic is not None else 'unknown'}",
    ]
    for item in included_items(payload, "airbnb_official_alteration_requests"):
        a = item.get("attributes") or {}
        lines.append(f"Alteration request: initiated by {a.get('initiated_by') or '?'}, {a.get('status') or '?'}, "
                     f"new dates {a.get('start_date') or '?'} to {a.get('end_date') or '?'}")
    lines.append("Conversation:")
    collapsed = 0
    for message in messages:
        content = norm_ws(message["content"])
        if not content:
            continue
        if not message["inbound"]:
            label = automated_label(content, templates)
            if label:
                content = f"[automated message: {label}]"
                collapsed += 1
        role = "GUEST" if message["inbound"] else "HOST"
        lines.append(f"[{message['timestamp']}] {role}: {content}")
    text = "\n".join(lines)
    truncated = len(text) > max_chars
    if truncated:
        marker = "\n\n[... middle of conversation truncated ...]\n\n"
        remaining = max(max_chars - len(marker), 200)
        text = text[: remaining // 2] + marker + text[-(remaining - remaining // 2):]
    return text, collapsed, truncated


def discover_json_files(source: Path) -> list[Path]:
    def sort_key(path: Path) -> tuple[int, int, str]:
        stem = path.stem
        return (0, int(stem), "") if stem.isdigit() else (1, 0, path.as_posix().casefold())
    return sorted(source.rglob("*.json"), key=sort_key)


def source_key(source: Path, path: Path) -> str:
    return path.relative_to(source).as_posix()


# --------------------------------------------------------------------------- thread planning


def assign_owner(when: date | None, holders: list[str], info: dict, grace: timedelta) -> str:
    """Pick the stay a message belongs to. holders are sorted by check-in.

    1. A message sent during a stay belongs to that stay.
    2. Between stays: it is a follow-up to the previous stay if it is within the
       grace period and closer to that check-out than to the next check-in;
       otherwise it is about the next stay (pre-arrival, new inquiry).
    3. After the last stay, it goes to the last stay.
    """
    dated = [n for n in holders if info[n]["in"] and info[n]["out"]]
    if not when or not dated:
        return holders[-1]
    for n in dated:
        if info[n]["in"] <= when <= info[n]["out"]:
            return n
    previous = [n for n in dated if info[n]["out"] < when]
    upcoming = [n for n in dated if info[n]["in"] > when]
    prev = max(previous, key=lambda n: info[n]["out"]) if previous else None
    nxt = upcoming[0] if upcoming else None
    if prev and (nxt is None or (when - info[prev]["out"] <= grace
                                 and when - info[prev]["out"] <= info[nxt]["in"] - when)):
        return prev
    return nxt or prev or holders[-1]


def scan_corpus(source: Path, files: list[Path], grace_days: int):
    """Read every file once. Returns (plan, templates).

    plan[name] = {"allowed": set of message ids this file owns, or None for all,
                  "thread_key": first file of the thread, "duplicate_of": name or ""}
    """
    info: dict[str, dict] = {}
    parent: dict[str, str] = {}
    rules: dict[str, tuple[str, re.Pattern, str]] = {}

    def find(x: str) -> str:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for index, path in enumerate(files, 1):
        name = source_key(source, path)
        print(f"  scanning [{index}/{len(files)}] {name}", flush=True)
        try:
            payload = load_json(path)
        except Exception:
            continue
        attrs = (payload.get("data") or {}).get("attributes") or {}
        msgs = {}
        for item in included_items(payload, "messages"):
            if item.get("id"):
                msgs[str(item["id"])] = to_day((item.get("attributes") or {}).get("created_at"))
        for item in included_items(payload, "automated_message_rules"):
            rule_id = str(item.get("id") or "")
            if rule_id and rule_id not in rules:
                a = item.get("attributes") or {}
                compiled = compile_template(str(a.get("content") or ""))
                if compiled:
                    rules[rule_id] = (str(a.get("name") or "automated rule"), *compiled)
        info[name] = {"in": to_day(attrs.get("check_in")), "out": to_day(attrs.get("check_out")), "msgs": msgs}
        ids = list(msgs)
        for mid in ids[1:]:
            parent[find(mid)] = find(ids[0])

    groups = collections.defaultdict(list)
    for name, rec in info.items():
        if rec["msgs"]:
            groups[find(next(iter(rec["msgs"])))].append(name)

    grace = timedelta(days=grace_days)
    plan: dict[str, dict] = {}
    # Records with no messages of their own whose stay overlaps (or nearly touches) a stay
    # that has messages are the same conversation, e.g. repeated requests for similar dates.
    for members in groups.values():
        ordered = sorted(members, key=lambda n: (info[n]["in"] or date.max, n))
        key = ordered[0]
        if len(ordered) == 1:
            plan[key] = {"allowed": None, "thread_key": key, "duplicate_of": "", "reason": ""}
            continue
        assigned: dict[str, set] = collections.defaultdict(set)
        all_ids = set().union(*(info[n]["msgs"] for n in ordered))
        for mid in all_ids:
            holders = [n for n in ordered if mid in info[n]["msgs"]]
            assigned[assign_owner(info[holders[0]]["msgs"][mid], holders, info, grace)].add(mid)
        owners = [m for m in ordered if assigned[m]]
        for n in ordered:
            duplicate, reason = "", ""
            if not assigned[n]:
                stay = (info[n]["in"], info[n]["out"])
                same = [m for m in owners if (info[m]["in"], info[m]["out"]) == stay]
                near = sorted((g, m) for m in owners
                              if (g := stay_gap(info[n], info[m])) is not None and g <= ADJACENT)
                if same:
                    duplicate, reason = same[0], "same stay"
                elif near:
                    duplicate, reason = near[0][1], "overlapping or adjacent stay"
                else:
                    reason = "no_own_messages"
            plan[n] = {"allowed": assigned[n], "thread_key": key, "duplicate_of": duplicate, "reason": reason}
    return plan, list(rules.values())


def stay_gap(a: dict, b: dict) -> timedelta | None:
    """Days between two stays; zero if they overlap. None if either has no dates."""
    if not (a["in"] and a["out"] and b["in"] and b["out"]):
        return None
    return max(a["in"] - b["out"], b["in"] - a["out"], timedelta(0))


def own_messages(messages: list[dict[str, Any]], entry: dict | None) -> list[dict[str, Any]]:
    if not entry or entry["allowed"] is None:
        return messages
    return [m for m in messages if m["id"] in entry["allowed"]]


# --------------------------------------------------------------------------- tracker


def read_tracker(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or "JSON filename" not in reader.fieldnames:
            raise SystemExit(f"{path} is missing a 'JSON filename' column; move it aside and re-run")
        return {
            row["JSON filename"]: {header: (row.get(header) or "") for header in HEADERS}
            for row in reader if row.get("JSON filename")
        }


def write_tracker(path: Path, rows: Iterable[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def sorted_rows(rows: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    def key(name: str) -> tuple[int, int, str]:
        stem = Path(name).stem
        return (0, int(stem), "") if stem.isdigit() else (1, 0, name.casefold())
    return [rows[name] for name in sorted(rows, key=key)]


# --------------------------------------------------------------------------- API


def api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise SystemExit(
            "OPENAI_API_KEY is not set in this shell.\n"
            "  export OPENAI_API_KEY=sk-...\n"
            "then re-run. Check with: echo ${OPENAI_API_KEY:0:7}"
        )
    return key


class ApiError(RuntimeError):
    def __init__(self, status: int, message: str, retry_after: float | None = None):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.message = message
        self.retry_after = retry_after


def post_chat(body: dict[str, Any], timeout: int = 180) -> dict[str, Any]:
    request = urllib.request.Request(
        API_BASE + "/chat/completions",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        try:
            message = json.loads(detail).get("error", {}).get("message") or detail
        except Exception:
            message = detail
        retry_after = None
        try:
            header = exc.headers.get("retry-after")
            retry_after = float(header) if header else None
        except Exception:
            pass
        raise ApiError(exc.code, str(message)[:500], retry_after) from exc
    except urllib.error.URLError as exc:
        raise ApiError(0, f"network error: {exc.reason}") from exc


def parse_model_result(body: dict[str, Any]) -> dict[str, Any]:
    choices = body.get("choices") or []
    if not choices:
        raise ValueError("response contained no choices")
    choice = choices[0]
    message = choice.get("message") or {}
    if message.get("refusal"):
        raise ValueError(f"model refusal: {message['refusal']}")
    finish_reason = choice.get("finish_reason")
    if finish_reason == "length":
        raise ValueError("output token limit reached; raise --max-completion-tokens")
    if finish_reason not in {None, "stop"}:
        raise ValueError(f"unexpected finish_reason: {finish_reason}")
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("response contained no JSON content")
    result = json.loads(content)
    if result.get("priority_level") not in {"High", "Medium", "Low"}:
        raise ValueError(f"invalid priority_level: {result.get('priority_level')!r}")
    topics = result.get("topics_tagged")
    if not isinstance(topics, list) or not topics:
        raise ValueError("topics_tagged must be a non-empty list")
    unknown = [t for t in topics if t not in ALLOWED_TOPICS]
    if unknown:
        raise ValueError(f"unknown topics: {unknown}")
    if not isinstance(result.get("exception_flagged"), bool):
        raise ValueError("exception_flagged must be a boolean")
    confidence = result.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        raise ValueError(f"invalid confidence: {confidence!r}")
    topics = list(dict.fromkeys(topics))
    if len(topics) > 1:
        topics = [t for t in topics if t != "routine"]  # routine is exclusive
    result["topics_tagged"] = topics[:MAX_TOPICS]
    return result


# Parameters the API may not accept depending on model. Dropped automatically on a 400.
OPTIONAL_PARAMS = ("reasoning_effort", "max_completion_tokens")


def build_body(text: str, args: argparse.Namespace, dropped: set[str]) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": args.model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        "response_format": {"type": "json_schema", "json_schema": CLASSIFICATION_SCHEMA},
    }
    if "max_completion_tokens" not in dropped:
        body["max_completion_tokens"] = args.max_completion_tokens
    if args.reasoning_effort and "reasoning_effort" not in dropped:
        body["reasoning_effort"] = args.reasoning_effort
    return body


def classify_one(text: str, args: argparse.Namespace, dropped: set[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (result, usage). Retries transient failures; self-heals unsupported params."""
    attempt = 0
    while True:
        attempt += 1
        try:
            body = post_chat(build_body(text, args, dropped), timeout=args.timeout)
            return parse_model_result(body), (body.get("usage") or {})
        except ApiError as exc:
            # An unsupported parameter is permanent; drop it and retry once per parameter.
            if exc.status == 400:
                lowered = exc.message.lower()
                for name in OPTIONAL_PARAMS:
                    if name not in dropped and name in lowered and (
                        "unsupported" in lowered or "unrecognized" in lowered
                        or "not supported" in lowered or "unknown" in lowered
                    ):
                        dropped.add(name)
                        print(f"\n    note: API rejected '{name}', dropping it for this run."
                              + (" Pass --reasoning-effort '' to skip this next time."
                                 if name == "reasoning_effort" else ""), flush=True)
                        attempt -= 1
                        break
                else:
                    raise
                continue
            retryable = exc.status in {0, 408, 409, 429, 500, 502, 503, 504}
            if not retryable or attempt > args.retries:
                raise
            delay = exc.retry_after if exc.retry_after else min(2 ** attempt, 60)
            print(f"\n    {exc} -> retry {attempt}/{args.retries} in {delay:.0f}s", flush=True)
            time.sleep(delay)


# --------------------------------------------------------------------------- run


def money(amount: float) -> str:
    return f"${amount:,.4f}" if amount < 1 else f"${amount:,.2f}"


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    price_in, price_out = PRICES.get(model, (0.0, 0.0))
    return prompt_tokens / 1e6 * price_in + completion_tokens / 1e6 * price_out


def command_run(args: argparse.Namespace) -> None:
    source = Path(args.source).expanduser()
    tracker = Path(args.tracker).expanduser()
    if not source.is_dir():
        raise SystemExit(f"Source folder does not exist: {source}")
    if args.max_conversation_chars < 1_000:
        raise SystemExit("--max-conversation-chars must be at least 1000")
    if not args.dry_run and not args.acknowledge_pii:
        raise SystemExit(
            "\nThis sends guest names and message content to OpenAI.\n"
            "Get sign-off, then add --acknowledge-pii to the command:\n\n"
            f"  python3 {Path(sys.argv[0]).name} run --acknowledge-pii"
            + (f" --limit {args.limit}" if args.limit else "")
            + "\n\nOr preview with no API calls at all:\n\n"
            f"  python3 {Path(sys.argv[0]).name} run --dry-run\n"
        )
    if not args.dry_run:
        api_key()  # Fail before scanning files if the key is missing.

    files = discover_json_files(source)
    if not files:
        raise SystemExit(f"No .json files found under {source}")
    rows = read_tracker(tracker)
    now = lambda: datetime.now(ZoneInfo(args.timezone)).date().isoformat()

    print(f"source   {source}")
    print(f"tracker  {tracker}")
    print(f"model    {args.model}" + (f"  (reasoning_effort={args.reasoning_effort})" if args.reasoning_effort else ""))
    print(f"found    {len(files)} json file(s)" + (f", processing the first {args.limit}" if args.limit else ""))
    if args.dry_run:
        print("mode     DRY RUN, no API calls will be made")
    print(f"scanning all files for shared guest threads (grace {args.grace_days} days)...", flush=True)
    plan, templates = scan_corpus(source, files, args.grace_days)
    threads = Counter(e["thread_key"] for e in plan.values())
    shared = sum(c for c in threads.values() if c > 1)
    print(f"         {shared} file(s) share a thread across {sum(1 for c in threads.values() if c > 1)} guest thread(s); "
          f"{len(templates)} automated-message template(s) found")
    print("-" * 100, flush=True)

    if args.limit:
        files = files[: args.limit]

    width = min(max((len(source_key(source, p)) for p in files), default=20), 40)
    totals = Counter()
    prompt_tokens = completion_tokens = 0
    est_chars = 0
    dropped: set[str] = set()
    started = time.time()
    interrupted = False

    def save() -> None:
        write_tracker(tracker, sorted_rows(rows))

    for index, path in enumerate(files, 1):
        name = source_key(source, path)
        prefix = f"[{index:>{len(str(len(files)))}}/{len(files)}] {name:<{width}} "
        try:
            payload = load_json(path)
            all_messages = message_items(payload)
        except Exception as exc:
            row = rows.get(name) or {header: "" for header in HEADERS}
            row["JSON filename"] = name
            row["anomaly_flag"] = "Yes"
            row["anomaly_reasons"] = "parse_error"
            row["classification_error"] = f"{type(exc).__name__}: {exc}"
            rows[name] = row
            totals["parse_error"] += 1
            print(f"{prefix}PARSE ERROR  {type(exc).__name__}: {exc}", flush=True)
            continue

        entry = plan.get(name)
        duplicate_of = entry["duplicate_of"] if entry else ""
        # A duplicate's metadata comes from the conversation it duplicates.
        messages = own_messages(all_messages, plan.get(duplicate_of) if duplicate_of else entry)

        previous = rows.get(name, {})
        base = deterministic_row(payload, name, messages)
        for field in LABEL_FIELDS:
            if previous.get(field):
                base[field] = previous[field]
        base["classification_error"] = previous.get("classification_error", "")
        base["thread_key"] = entry["thread_key"] if entry else name
        base["duplicate_of"] = duplicate_of
        if duplicate_of:
            base["messages_used"] = "0"
        if entry and entry["reason"] == "no_own_messages":
            # A stay inside a shared guest thread with nothing said during it. Not missing data.
            base["anomaly_flag"] = "Yes"
            base["anomaly_reasons"] = "no_own_messages"
        rows[name] = base

        if duplicate_of:
            totals["duplicate"] += 1
            print(f"{prefix}duplicate of {duplicate_of} ({entry['reason']}; labels copied, no API call)", flush=True)
            continue
        if not messages:
            totals["no_messages"] += 1
            where = f"; guest thread {base['thread_key']}" if entry and entry["reason"] == "no_own_messages" else ""
            print(f"{prefix}skip  (no messages of its own{where})", flush=True)
            continue

        already = bool(base["priority_level"])
        wants_retry = args.failed_only and bool(base["classification_error"])
        if already and not args.reclassify and not wants_retry:
            totals["skipped"] += 1
            print(f"{prefix}skip  (already {base['priority_level']})", flush=True)
            continue
        if args.failed_only and not base["classification_error"] and not args.reclassify:
            totals["skipped"] += 1
            print(f"{prefix}skip  (--failed-only)", flush=True)
            continue

        text, collapsed, truncated = conversation_text(payload, messages, args.max_conversation_chars, templates)
        totals["collapsed"] += collapsed
        totals["truncated"] += truncated
        base["truncated"] = "Yes" if truncated else "No"
        trunc_note = "  TRUNCATED" if truncated else ""
        split_note = f" of {len(all_messages)}" if len(messages) != len(all_messages) else ""
        if args.dry_run:
            totals["dry_run"] += 1
            est_chars += len(text) + len(SYSTEM_PROMPT)
            print(f"{prefix}would send {len(messages):>3}{split_note} msg, {collapsed} automated collapsed, "
                  f"{len(text):>6,} chars{trunc_note}", flush=True)
            continue

        print(prefix, end="", flush=True)
        elapsed = time.time()
        try:
            result, usage = classify_one(text, args, dropped)
        except KeyboardInterrupt:
            interrupted = True
            print("interrupted", flush=True)
            break
        except Exception as exc:
            base["classification_error"] = f"{type(exc).__name__}: {exc}"[:300]
            totals["failed"] += 1
            print(f"ERROR  {type(exc).__name__}: {exc}", flush=True)
            if index % args.save_every == 0:
                save()
            continue

        base["priority_level"] = result["priority_level"]
        base["topics_tagged"] = ", ".join(result["topics_tagged"])
        base["exception_flagged"] = "Yes" if result["exception_flagged"] else "No"
        base["confidence"] = f"{result['confidence']:.3f}"
        base["tier_processed"] = "1"
        base["date_processed"] = now()
        base["classification_error"] = ""
        totals[result["priority_level"]] += 1
        if result["exception_flagged"]:
            totals["exceptions"] += 1
        used_in = int(usage.get("prompt_tokens") or 0)
        used_out = int(usage.get("completion_tokens") or 0)
        prompt_tokens += used_in
        completion_tokens += used_out

        topics = ", ".join(result["topics_tagged"])
        print(
            f"{result['priority_level']:<6} "
            f"{('EXC ' if result['exception_flagged'] else '    ')}"
            f"{topics[:44]:<44} "
            f"conf {result['confidence']:.2f}  "
            f"{len(messages):>3}{split_note} msg  "
            f"{used_in + used_out:>6,} tok  "
            f"{time.time() - elapsed:>4.1f}s{trunc_note}",
            flush=True,
        )

        if index % args.save_every == 0:
            save()
        if args.sleep:
            time.sleep(args.sleep)

    # Duplicates get the labels of the conversation they duplicate.
    for row in rows.values():
        source_row = rows.get(row.get("duplicate_of") or "")
        if source_row and source_row.get("priority_level"):
            for field in LABEL_FIELDS:
                row[field] = source_row[field]
            row["classification_error"] = ""
    save()

    classified = sum(totals[level] for level in ("High", "Medium", "Low"))
    print("-" * 100)
    print(f"{'INTERRUPTED' if interrupted else 'DONE'} in {time.time() - started:.0f}s")
    if classified:
        for level in ("High", "Medium", "Low"):
            share = totals[level] / classified * 100
            print(f"  {level:<11} {totals[level]:>6}  ({share:4.1f}%)")
        print(f"  {'exceptions':<11} {totals['exceptions']:>6}")
    labels = {"dry_run": "to classify", "duplicate": "duplicates", "no_messages": "no messages",
              "skipped": "skipped", "failed": "failed", "parse_error": "parse error",
              "collapsed": "automated msgs collapsed", "truncated": "truncated (read in full)"}
    for key, label in labels.items():
        if totals[key]:
            print(f"  {label:<24} {totals[key]:>6}")
    if prompt_tokens or completion_tokens:
        cost = estimate_cost(args.model, prompt_tokens, completion_tokens)
        print(f"  tokens      in {prompt_tokens:,}  out {completion_tokens:,}")
        print(f"  cost        ~{money(cost)} (synchronous; the batch API would be ~{money(cost / 2)})")
    if args.dry_run and totals["dry_run"]:
        cost = estimate_cost(args.model, est_chars // 4, totals["dry_run"] * EST_OUTPUT_TOKENS)
        print(f"  est. cost   ~{money(cost)} for these {totals['dry_run']} conversation(s) "
              f"(rough: ~4 chars/token, ~{EST_OUTPUT_TOKENS} output tokens each)")
    print(f"  tracker     {tracker}")
    if totals["failed"]:
        print(f"\nRetry just the failures:\n  python3 {Path(sys.argv[0]).name} run --failed-only --acknowledge-pii")
    if interrupted:
        sys.exit(130)


# --------------------------------------------------------------------------- audit


def command_audit(args: argparse.Namespace) -> None:
    source = Path(args.source).expanduser()
    tracker = Path(args.tracker).expanduser()
    output = Path(args.audit_output).expanduser()
    rows = read_tracker(tracker)
    files = discover_json_files(source)
    plan, _ = scan_corpus(source, files, args.grace_days)
    findings = []
    for path in files:
        name = source_key(source, path)
        row = rows.get(name)
        if not row or not row.get("priority_level") or row.get("duplicate_of"):
            continue
        try:
            messages = own_messages(message_items(load_json(path)), plan.get(name))
        except Exception as exc:
            findings.append({"JSON filename": name, "audit_topic": "parse_error",
                             "model_priority": row["priority_level"],
                             "model_topics": f"{type(exc).__name__}: {exc}"})
            continue
        text = "\n".join(m["content"] for m in messages if m["inbound"])
        model_topics = {part.strip() for part in row.get("topics_tagged", "").split(",") if part.strip()}
        for topic, pattern in AUDIT_PATTERNS.items():
            if pattern.search(text) and topic not in model_topics:
                findings.append({"JSON filename": name, "audit_topic": topic,
                                 "model_priority": row["priority_level"],
                                 "model_topics": row["topics_tagged"]})
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=["JSON filename", "audit_topic", "model_priority", "model_topics"])
        writer.writeheader()
        writer.writerows(findings)
    print(f"{len(findings)} finding(s) -> {output}")
    print("Audit patterns run on guest text only and never change tracker labels.")


# --------------------------------------------------------------------------- cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="classify every conversation synchronously")
    run.add_argument("--source", default=str(DEFAULT_SOURCE))
    run.add_argument("--tracker", default=str(DEFAULT_TRACKER))
    run.add_argument("--model", default=DEFAULT_MODEL)
    run.add_argument("--timezone", default=DEFAULT_TIMEZONE)
    run.add_argument("--limit", type=int, help="process only the first N files (all files are still scanned)")
    run.add_argument("--reclassify", action="store_true", help="re-send files that already have a priority")
    run.add_argument("--failed-only", action="store_true", help="only retry rows with a classification_error")
    run.add_argument("--dry-run", action="store_true", help="no API calls; show what would be sent")
    run.add_argument("--acknowledge-pii", action="store_true",
                     help="confirm approval to send conversation content to OpenAI")
    run.add_argument("--grace-days", type=int, default=DEFAULT_GRACE_DAYS,
                     help="max days after check-out a message can count as a follow-up to that stay")
    run.add_argument("--max-conversation-chars", type=int, default=DEFAULT_MAX_CONVERSATION_CHARS)
    run.add_argument("--max-completion-tokens", type=int, default=DEFAULT_MAX_COMPLETION_TOKENS)
    run.add_argument("--reasoning-effort", default=DEFAULT_REASONING_EFFORT,
                     help="minimal/low/medium/high, or '' to omit (dropped automatically if rejected)")
    run.add_argument("--retries", type=int, default=DEFAULT_RETRIES)
    run.add_argument("--timeout", type=int, default=180)
    run.add_argument("--sleep", type=float, default=0.0, help="seconds to pause between files")
    run.add_argument("--save-every", type=int, default=DEFAULT_SAVE_EVERY)
    run.set_defaults(func=command_run)

    audit = subparsers.add_parser("audit", help="regex recall check; never sets labels")
    audit.add_argument("--source", default=str(DEFAULT_SOURCE))
    audit.add_argument("--tracker", default=str(DEFAULT_TRACKER))
    audit.add_argument("--audit-output", default=str(DEFAULT_AUDIT_OUTPUT))
    audit.add_argument("--grace-days", type=int, default=DEFAULT_GRACE_DAYS)
    audit.set_defaults(func=command_audit)
    return parser


def main() -> None:
    signal.signal(signal.SIGINT, signal.default_int_handler)
    args = build_parser().parse_args()
    if getattr(args, "save_every", 1) < 1:
        raise SystemExit("--save-every must be at least 1")
    try:
        args.func(args)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
