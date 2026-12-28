from __future__ import annotations
import re
from typing import Any, Dict, List

# Common spam-trigger words/phrases. Kept deliberately short and deterministic
# so the linter behaves the same in tests, preview, and pre-flight checks.
TRIGGER_WORDS = [
    "free", "guaranteed", "act now", "100%", "winner", "cash bonus", "urgent",
    "limited time", "risk-free", "double your money", "earn money fast",
    "no cost", "buy now", "click here", "congratulations", "prize",
]

OPT_OUT_PHRASES = [
    "reply stop", "stop if you", "opt out", "opt-out", "unsubscribe",
    "no further follow-ups", "prefer no further",
]

LINK_RE = re.compile(r"https?://[^\s)\]]+|www\.[^\s)\]]+")
VAR_RE = re.compile(r"\[[A-Za-z][A-Za-z0-9_]*\]")
SPINTAX_RE = re.compile(r"\{[^{}]*\|[^{}]*\}")


def lint_template(subject: str = "", body: str = "", channels: List[str] | None = None,
                  opt_out_enabled: bool = True, opt_out_text: str | None = None,
                  html: str | None = None) -> Dict[str, Any]:
    """Lightweight deterministic spam-risk lint for a template subject/body.

    Returns warnings (never blocks by itself — callers decide confirm/block),
    an overall risk level, and the metrics the rules were computed from.
    """
    subj = subject or ""
    text = body or ""
    combined = f"{subj} {text}"
    lower = combined.lower()
    warnings: List[Dict[str, Any]] = []

    def warn(code: str, severity: str, message: str):
        warnings.append({"code": code, "severity": severity, "message": message})

    letters = [c for c in subj if c.isalpha()]
    subject_all_caps = bool(letters) and all(c.isupper() for c in letters)
    if subject_all_caps:
        warn("ALL_CAPS_SUBJECT", "medium",
             "Subject is ALL CAPS — filters flag shouty subjects. Use normal capitalization.")

    links = LINK_RE.findall(combined)
    if html:
        links = links + re.findall(r'<a\s[^>]*href="', html)
    if len(links) > 2:
        warn("TOO_MANY_LINKS", "high" if len(links) > 3 else "medium",
             f"{len(links)} links found — spam filters flag more than 2 links. Keep at most 2.")
    img_count = len(re.findall(r'<img\s[^>]*src="', html)) if html else 0
    if img_count > 3:
        warn("TOO_MANY_IMAGES", "medium",
             f"{img_count} images found — spam filters flag more than 3 images.")

    opt_out_present = any(p in lower for p in OPT_OUT_PHRASES) or (
        bool(opt_out_text) and str(opt_out_text).strip().lower() in lower)
    if not opt_out_present and not opt_out_enabled:
        warn("MISSING_OPT_OUT", "medium",
             "No opt-out line (e.g. 'Reply STOP if you prefer no further follow-ups.') — "
             "enable Auto-append opt-out line or add one manually.")

    has_variables = bool(VAR_RE.search(text))
    has_spintax = bool(SPINTAX_RE.search(text))
    if not has_variables and not has_spintax:
        warn("STATIC_COPY", "medium",
             "No [Name]/[AX] variables or {spintax} — identical copy to every lead looks like bulk spam. "
             "Personalize it.")

    found_triggers = []
    for word in TRIGGER_WORDS:
        if word == "100%":
            if "100%" in combined:
                found_triggers.append(word)
        elif re.search(r"\b" + re.escape(word) + r"\b", lower):
            found_triggers.append(word)
    if found_triggers:
        in_subject = any(w in subj.lower() for w in found_triggers)
        warn("TRIGGER_WORDS", "high" if in_subject else "medium",
             f"Spam trigger word(s): {', '.join(found_triggers)}. Remove or rephrase them.")

    metrics = {
        "link_count": len(links),
        "trigger_words": found_triggers,
        "has_variables": has_variables,
        "has_spintax": has_spintax,
        "opt_out_present": opt_out_present,
        "subject_all_caps": subject_all_caps,
    }
    if html is not None:
        metrics["html_present"] = True
        metrics["img_count"] = img_count
        text_len = max(1, len(text))
        html_len = max(1, len(html))
        ratio = round(text_len / html_len, 2)
        metrics["text_to_html_ratio"] = ratio
        if ratio < 0.25:
            warn("TEXT_HTML_RATIO", "medium",
                 f"Text is only {ratio} of the HTML — a text/html ratio below 0.25 looks like bulk spam. "
                 f"Keep the plain text meaningful and let the HTML decorate it.")

    if any(w["severity"] == "high" for w in warnings) or len(warnings) >= 3:
        risk = "high"
    elif warnings:
        risk = "medium"
    else:
        risk = "low"
    return {"risk": risk, "warnings": warnings, "metrics": metrics}
