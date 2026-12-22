# WhatsApp channel draft helper (no direct posting; safe draft output)
from typing import Dict, Any

def draft_channel_post(body: str, link: str | None = None) -> Dict[str, Any]:
    text = (body or '').strip()
    if link:
        text = f"{text}\n\n{link}".strip()
    # keep it short and value-first
    return {
        "channel": "WHATSAPP_CHANNEL",
        "mode": "draft",
        "text": text,
        "length": len(text),
        "note": "Draft only. Publish manually or via a supported gateway. No auto-posting to channels."
    }
