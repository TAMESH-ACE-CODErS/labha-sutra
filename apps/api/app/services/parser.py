from __future__ import annotations
import re
import random
from typing import Any, Dict, List, Tuple

PLACEHOLDER_RE = re.compile(r"\[([A-Za-z]+)(\d+)\]")  # [AX] like [A1]? No - spec says [AX] where A is column, X number. We'll support [A], [A1], [ColumnName]
SIMPLE_RE = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*)\]")
SPINTAX_RE = re.compile(r"\{([^{}]+)\}")


def normalize_phone(raw: str | None) -> str | None:
    if not raw:
        return None
    digits = re.sub(r"\D", "", str(raw))
    if not digits:
        return None
    # handle Indian numbers: 91XXXXXXXXXX, 0XXXXXXXXXX, XXXXXXXXXX
    if len(digits) == 12 and digits.startswith("91"):
        return "+" + digits
    if len(digits) == 11 and digits.startswith("0"):
        return "+91" + digits[1:]
    if len(digits) == 10:
        return "+91" + digits
    if len(digits) > 10:
        return "+" + digits
    return "+" + digits


def normalize_email(raw: str | None) -> str | None:
    if not raw:
        return None
    e = str(raw).strip().lower()
    return e or None


def apply_spintax(text: str) -> str:
    def _pick(m: re.Match) -> str:
        options = [o.strip() for o in m.group(1).split("|")]
        options = [o for o in options if o]
        return random.choice(options) if options else m.group(0)
    # only apply when it looks like spintax (has pipe)
    def _maybe(m: re.Match) -> str:
        if "|" in m.group(1):
            return _pick(m)
        return m.group(0)
    return SPINTAX_RE.sub(_maybe, text)


def get_column_value(row: Dict[str, Any], key: str) -> Any:
    # case-insensitive, ignore spaces/underscores
    if key in row and row[key] not in (None, ""):
        return row[key]
    norm_key = re.sub(r"[^a-z0-9]", "", key.lower())
    for k, v in row.items():
        if re.sub(r"[^a-z0-9]", "", str(k).lower()) == norm_key:
            if v not in (None, ""):
                return v
    # support Excel-style column letter A,B,C... mapped by position
    if len(key) == 1 and key.upper().isalpha():
        idx = ord(key.upper()) - ord('A')
        keys = list(row.keys())
        if 0 <= idx < len(keys):
            v = row[keys[idx]]
            if v not in (None, ""):
                return v
    return None


def render_template(body: str, row: Dict[str, Any], fallbacks: Dict[str, str] | None = None) -> str:
    fallbacks = fallbacks or {}

    def repl(m: re.Match) -> str:
        key = m.group(1)
        val = get_column_value(row, key)
        if val is None or str(val).strip() == "":
            fb = fallbacks.get(key) or fallbacks.get(key.upper()) or fallbacks.get(key.lower())
            return str(fb) if fb else ""
        return str(val)

    rendered = SIMPLE_RE.sub(repl, body)
    rendered = apply_spintax(rendered)
    # clean double spaces from empty placeholders
    rendered = re.sub(r"[ \t]{2,}", " ", rendered)
    rendered = re.sub(r" *\n *", "\n", rendered)
    return rendered.strip()


def detect_intent(text: str | None) -> str | None:
    if not text:
        return None
    t = text.lower()
    rules = [
        ("opt_out", [r"\bstop\b", r"unsubscribe", r"not interested", r"no thanks", r"band karo", r"mat bhejo", r"remove me"]),
        ("pricing_interest", [r"price", r"pricing", r"cost", r"rate", r"quotation", r"quote", r"kitna"]),
        ("demo_requested", [r"demo", r"schedule", r"meeting", r"call", r"book", r"appoint"]),
        ("future_followup", [r"next month", r"later", r"busy", r"next week", r"after"]),
        ("high_priority", [r"urgent", r"asap", r"immediately", r"today", r"jaldi"]),
        ("info_requested", [r"features", r"details", r"explain", r"how does", r"info", r"brochure"]),
        ("positive", [r"yes", r"interested", r"sure", r"ok", r"haan", r"theek"]),
    ]
    for label, patterns in rules:
        for p in patterns:
            if re.search(p, t):
                return label
    return "other"
