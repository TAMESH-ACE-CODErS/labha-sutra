from __future__ import annotations
from typing import List, Dict, Any, Tuple
from .parser import normalize_phone, normalize_email


def dedupe_rows(rows: List[Dict[str, Any]], phone_keys: List[str] = None, email_keys: List[str] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return (unique_rows, duplicate_rows). Marks duplicates by normalized phone/email.
    phone_keys/email_keys are hints; if absent we auto-detect common names."""
    phone_keys = phone_keys or ["phone", "mobile", "whatsapp", "number", "contact", "phone_number", "mobile_number"]
    email_keys = email_keys or ["email", "mail", "email_address"]

    seen_phones = set()
    seen_emails = set()
    unique = []
    duplicates = []

    def find_val(row, keys):
        lower = {str(k).strip().lower(): v for k, v in row.items()}
        for k in keys:
            if k in lower and str(lower[k]).strip():
                return str(lower[k]).strip()
        # heuristic: any key containing phone/email
        for k, v in lower.items():
            for needle in keys:
                if needle in k and str(v).strip():
                    return str(v).strip()
        return None

    for row in rows:
        raw_phone = find_val(row, phone_keys)
        raw_email = find_val(row, email_keys)
        np = normalize_phone(raw_phone)
        ne = normalize_email(raw_email)

        is_dup = False
        reason = None
        if np and np in seen_phones:
            is_dup = True
            reason = f"duplicate_phone:{np}"
        if ne and ne in seen_emails:
            is_dup = True
            reason = reason or f"duplicate_email:{ne}"

        enriched = dict(row)
        enriched["_normalized_phone"] = np
        enriched["_normalized_email"] = ne
        if is_dup:
            enriched["_dup_reason"] = reason
            duplicates.append(enriched)
        else:
            if np:
                seen_phones.add(np)
            if ne:
                seen_emails.add(ne)
            unique.append(enriched)

    return unique, duplicates
