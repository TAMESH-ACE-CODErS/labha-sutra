"""Erster Mond brand signature HTML for EMAIL templates.

Used by the dashboard "Insert Erster Mond Signature" button and appended to
rendered email HTML when a template's include_signature is true.
"""
from __future__ import annotations

SIGNATURE_HTML = """<table>
  <tr>
    <td style="border-left:4px solid #C9A227;padding:8px 12px;font-family:Helvetica,Arial,sans-serif;font-size:12px;color:#333333;">
      <div><strong>ERSTER MOND</strong></div>
      <div>Digital Solutions · Business Acceleration &amp; System Upgrades</div>
      <div>Tamesh Bhave · +91 70205 36632 | Pratham Telang · +91 93707 3452</div>
      <div>hello.erstermond@gmail.com</div>
      <div>View Our Portfolio &rarr; <a href="https://erster-mond.vercel.app/">https://erster-mond.vercel.app/</a></div>
      <div><a href="tel:+917020536632">Call</a> &nbsp;|&nbsp; <a href="mailto:hello.erstermond@gmail.com">Email</a> &nbsp;|&nbsp; <a href="https://erster-mond.vercel.app/">Portfolio &rarr;</a></div>
    </td>
  </tr>
</table>"""

# Compact "cold touch #1" safe version: keep link count <= 1 (portfolio link only)
COLD_TOUCH_HTML = """<div style="font-family:Helvetica,Arial,sans-serif;font-size:12px;color:#333333;">
<strong>Erster Mond</strong><br>
Digital Solutions · Business Acceleration &amp; System Upgrades<br>
View Our Portfolio &rarr; <a href="https://erster-mond.vercel.app/">https://erster-mond.vercel.app/</a>
</div>"""


def erster_mond_signature_html(include_signature: bool = True) -> str:
    """Return the full Erster Mond signature HTML, or '' when include_signature is False."""
    if not include_signature:
        return ""
    return SIGNATURE_HTML


def cold_touch_html() -> str:
    """Cold touch #1 safe variant (single link)."""
    return COLD_TOUCH_HTML
