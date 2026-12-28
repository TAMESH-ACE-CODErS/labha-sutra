from __future__ import annotations
import re
import random
from typing import Any, Dict, List, Tuple

PLACEHOLDER_RE = re.compile(r"\[([A-Za-z]+)(\d+)\]")  # [AX] like [A1]? No - spec says [AX] where A is column, X number. We'll support [A], [A1], [ColumnName]
SIMPLE_RE = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*)\]")
SPINTAX_RE = re.compile(r"\{([^{}]+)\}")


def normalize_phone(raw: str | None, default_country_code: str = "+91") -> str | None:
    """Normalize phone to E.164-ish string.

    - Accepts international numbers with '+' prefix (E.164: +<8-15 digits>).
    - Bare 10-digit Indian mobile (or with 0/91 prefix) defaults to +91.
    - For other default country codes, accepts local digits and prefixes the code.
    Returns normalized string or None when invalid.
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    cleaned = re.sub(r"[\s\-().]", "", text)
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    if cleaned.startswith("+"):
        m = re.fullmatch(r"\+(\d{7,15})", cleaned)
        if not m:
            return None
        e164 = "+" + m.group(1)
        # Preserve India strictness for +91 numbers.
        if e164.startswith("+91"):
            local = e164[3:]
            if re.fullmatch(r"[6-9]\d{9}", local):
                return e164
            return None
        return e164

    digits = re.sub(r"\D", "", cleaned)
    if not digits:
        return None

    cc = str(default_country_code or "+91").strip() or "+91"
    if not cc.startswith("+"):
        cc = "+" + cc
    cc_digits = re.sub(r"\D", "", cc)

    # India default: preserve existing strict behavior.
    if cc == "+91":
        if digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]
        if digits.startswith("0") and len(digits) == 11:
            digits = digits[1:]
        if not re.fullmatch(r"[6-9]\d{9}", digits):
            return None
        return "+91" + digits

    # Generic international local number: strip one leading trunk 0.
    if digits.startswith("0") and len(digits) > 6:
        digits = digits[1:]
    if digits.startswith(cc_digits):
        local = digits[len(cc_digits):]
    else:
        local = digits
    if not re.fullmatch(r"\d{6,14}", local):
        return None
    full = cc_digits + local
    if not (8 <= len(full) <= 15):
        return None
    return "+" + full


def phone_validation_reason(raw: str | None, default_country_code: str = "+91") -> str | None:
    if normalize_phone(raw, default_country_code=default_country_code):
        return None
    if raw is None or not str(raw).strip():
        return "INVALID_PHONE: missing mobile number"
    text = str(raw).strip()
    digits = re.sub(r"\D", "", text)
    if text.startswith("+"):
        return "INVALID_PHONE: expected E.164 international format like +14155551234 (8-15 digits total)"
    if (default_country_code or "+91") == "+91":
        d = digits
        if d.startswith("91") and len(d) == 12: d = d[2:]
        if d.startswith("0") and len(d) == 11: d = d[1:]
        if len(d) != 10:
            return f"INVALID_PHONE: expected 10-digit Indian mobile, got {len(d)} digits"
        return "INVALID_PHONE: Indian mobile must start with 6-9"
    return f"INVALID_PHONE: enter a valid phone number with country code {default_country_code} or E.164 format (+...)"


def cleaned_indian(digits: str) -> str:
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    if digits.startswith("0"):
        digits = digits[1:]
    return digits


# Country code -> {name, digits, first_digit_min, first_digit_max}
COUNTRY_INFO: dict[str, dict[str, object]] = {
    "+91": {"name": "India", "digits": 10, "first_digit_min": 6, "first_digit_max": 9},
    "+1": {"name": "United States", "digits": 10, "first_digit_min": None, "first_digit_max": None},
    "+44": {"name": "United Kingdom", "digits": 10, "first_digit_min": None, "first_digit_max": None},
    "+971": {"name": "UAE", "digits": 9, "first_digit_min": None, "first_digit_max": None},
}


def country_info(country_code: str | None) -> dict[str, object] | None:
    """Return country metadata for a country code like '+91' or '91'."""
    cc = (country_code or "").strip()
    if cc.startswith("+"):
        return COUNTRY_INFO.get(cc)
    if cc in ("91", "1", "44", "971"):
        return COUNTRY_INFO.get("+" + cc)
    return None


def validate_country_phone(country_code: str | None, phone_digits: str | None) -> Tuple[bool, str | None]:
    """Validate local phone digits for a selected country dial code.

    For +91: exactly 10 digits starting with 6-9 (default market).
    For other countries: accept 4-14 local digits (E.164 total length checked).
    Returns (valid, reason).
    """
    digits = re.sub(r"\D", "", (phone_digits or "").strip()) if phone_digits else ""
    cc = (country_code or "+91").strip() or "+91"
    if not cc.startswith("+"):
        cc = "+" + cc
    cc_digits = re.sub(r"\D", "", cc)
    if not cc_digits or not (1 <= len(cc_digits) <= 4):
        return False, f"INVALID_COUNTRY_CODE: unsupported country code {country_code!r}"
    if not digits:
        return False, "INVALID_PHONE: missing mobile number"
    info = country_info(cc)
    if info and info.get("digits"):
        expected = int(info["digits"])  # type: ignore[arg-type]
        if len(digits) != expected:
            return False, f"{info['name']} requires {expected} digits (got {len(digits)})"
        if info.get("first_digit_min") is not None and info.get("first_digit_max") is not None:
            first = int(digits[0]) if digits else 0
            if not (int(info["first_digit_min"]) <= first <= int(info["first_digit_max"])):  # type: ignore[arg-type]
                return False, f"{info['name']} requires a number starting {info['first_digit_min']}-{info['first_digit_max']}"
    else:
        # Generic E.164 local length check.
        if not re.fullmatch(r"\d{4,14}", digits):
            return False, f"INVALID_PHONE: expected 4-14 digits for country code {cc}"
    full_len = len(cc_digits) + len(digits)
    if not (8 <= full_len <= 15):
        return False, f"INVALID_PHONE: E.164 number must be 8-15 digits total (got {full_len})"
    return True, None


def normalize_email(raw: str | None) -> str | None:
    if not raw:
        return None
    e = str(raw).strip().lower()
    if not e or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e):
        return None
    return e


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
    # support [AX] Excel-style column placeholders: A, B, ..., A1, B2, ...
    m = re.fullmatch(r"([A-Za-z])(\d*)", key)
    if m:
        idx = ord(m.group(1).upper()) - ord('A')
    elif key.upper() == "AX":
        idx = 0
    else:
        return None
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


def render_template_html(body: str, row: Dict[str, Any], fallbacks: Dict[str, str] | None = None) -> str:
    """Render template variables with HTML escaping (safe for html_body)."""
    import html as _html
    fallbacks = fallbacks or {}

    def repl(m: re.Match) -> str:
        key = m.group(1)
        val = get_column_value(row, key)
        if val is None or str(val).strip() == "":
            fb = fallbacks.get(key) or fallbacks.get(key.upper()) or fallbacks.get(key.lower())
            return _html.escape(str(fb), quote=True) if fb else ""
        return _html.escape(str(val), quote=True)

    rendered = SIMPLE_RE.sub(repl, body or "")
    return apply_spintax(rendered).strip()


def _fallback_value(key: str, fallbacks: Dict[str, str]) -> Any:
    return fallbacks.get(key) or fallbacks.get(key.upper()) or fallbacks.get(key.lower())


def find_unresolved_template(body: str | None, row: Dict[str, Any], fallbacks: Dict[str, str] | None = None) -> List[str]:
    """Tokens that would render empty: no row value and no non-empty fallback."""
    fallbacks = fallbacks or {}
    missing: List[str] = []
    for key in SIMPLE_RE.findall(body or ""):
        if key in missing:
            continue
        val = get_column_value(row, key)
        fb = _fallback_value(key, fallbacks)
        if (val is None or str(val).strip() == "") and (not fb or str(fb).strip() == ""):
            missing.append(key)
    return sorted(missing)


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
