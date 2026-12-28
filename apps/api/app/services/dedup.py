from __future__ import annotations
from typing import List, Dict, Any, Tuple, Set
from .parser import normalize_phone, normalize_email


PHONE_KEYS = ["phone", "mobile", "whatsapp", "number", "contact", "phone_number", "mobile_number"]
EMAIL_KEYS = ["email", "mail", "email_address"]


def find_value(row: Dict[str, Any], keys: List[str]) -> Any:
    lower = {str(k).strip().lower(): v for k, v in row.items()}
    for k in keys:
        if k in lower and str(lower[k]).strip():
            return str(lower[k]).strip()
    for k, v in lower.items():
        for needle in keys:
            if needle in k and str(v).strip():
                return str(v).strip()
    return None


def dedupe_rows(rows: List[Dict[str, Any]], phone_keys: List[str] = None, email_keys: List[str] = None, default_country_code: str = "+91") -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return (unique_rows, duplicate_rows).

    Duplicates are keyed by strictly valid normalized Indian mobile or email.
    Invalid phone numbers are never merged as duplicates — they are preserved
    for INVALID_PHONE classification and logging.
    """
    phone_keys = phone_keys or PHONE_KEYS
    email_keys = email_keys or EMAIL_KEYS

    seen_phones: Set[str] = set()
    seen_emails: Set[str] = set()
    unique: List[Dict[str, Any]] = []
    duplicates: List[Dict[str, Any]] = []

    for row in rows:
        raw_phone = find_value(row, phone_keys)
        raw_email = find_value(row, email_keys)
        np = normalize_phone(raw_phone, default_country_code=default_country_code)
        ne = normalize_email(raw_email)

        reason = None
        if np and np in seen_phones:
            reason = f"duplicate_phone:{np}"
        if ne and ne in seen_emails:
            reason = reason or f"duplicate_email:{ne}"

        enriched = dict(row)
        enriched["_normalized_phone"] = np
        enriched["_normalized_email"] = ne
        if reason:
            enriched["_dup_reason"] = reason
            enriched["_validation_status"] = "DUPLICATE"
            duplicates.append(enriched)
        else:
            if np:
                seen_phones.add(np)
            if ne:
                seen_emails.add(ne)
            enriched["_validation_status"] = "VALID_MOBILE" if np else "INVALID_PHONE"
            unique.append(enriched)

    return unique, duplicates


def preflight_validate(
    rows: List[Dict[str, Any]],
    suppressed_phones: Set[str] | None = None,
    suppressed_emails: Set[str] | None = None,
    phone_keys: List[str] = None,
    email_keys: List[str] = None,
    default_country_code: str = "+91",
) -> Dict[str, Any]:
    """Classify every row for the Step 3 Pre-Flight Validation Summary.

    Counts are mutually exclusive and sum to len(rows):
      valid_mobile (+91 10-digit), invalid_format, duplicate, suppressed.
    """
    phone_keys = phone_keys or PHONE_KEYS
    email_keys = email_keys or EMAIL_KEYS
    suppressed_phones = suppressed_phones or set()
    suppressed_emails = suppressed_emails or set()

    seen_phones: Set[str] = set()
    seen_emails: Set[str] = set()
    counts = {"valid_mobile": 0, "invalid_format": 0, "duplicate": 0, "suppressed": 0}
    classified: List[Dict[str, Any]] = []

    for row in rows:
        raw_phone = find_value(row, phone_keys)
        raw_email = find_value(row, email_keys)
        np = normalize_phone(raw_phone, default_country_code=default_country_code)
        ne = normalize_email(raw_email)

        if (np and np in suppressed_phones) or (ne and ne in suppressed_emails):
            status = "SUPPRESSED"
            reason = "SUPPRESSED: contact is on opt-out / suppression list"
        elif (np and np in seen_phones) or (ne and ne in seen_emails):
            status = "DUPLICATE"
            reason = "DUPLICATE: phone or email already seen"
        elif raw_phone and not np:
            status = "INVALID_PHONE"
            reason = f"INVALID_PHONE: not a valid phone number (use E.164 like +14155551234 or local number with default {default_country_code})"
        elif not np and not ne:
            status = "INVALID_PHONE"
            reason = "MISSING_CONTACT: provide a valid phone number or email"
        else:
            status = "VALID_MOBILE"
            reason = None

        counts[status.lower() if status == "VALID_MOBILE" else
               {"INVALID_PHONE": "invalid_format", "DUPLICATE": "duplicate", "SUPPRESSED": "suppressed"}[status]] += 1
        classified.append({
            "row": row,
            "normalized_phone": np,
            "normalized_email": ne,
            "status": status,
            "reason": reason,
        })
        if np and status != "DUPLICATE":
            seen_phones.add(np)
        if ne and status != "DUPLICATE":
            seen_emails.add(ne)

    return {"total_rows": len(rows), "counts": counts, "classified": classified}
