"""Detailed monochrome rotating moon artwork shared by favicon and UI."""

_MOON_BODY = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="{size}" height="{size}" class="moon-svg" role="img" aria-label="Erster Mond moon">
  <defs>
    <radialGradient id="emMoonBase{s}" cx="34%" cy="30%" r="70%">
      <stop offset="0%" stop-color="#FAFAFA"/>
      <stop offset="38%" stop-color="#E4E4E7"/>
      <stop offset="70%" stop-color="#A1A1AA"/>
      <stop offset="90%" stop-color="#71717A"/>
      <stop offset="100%" stop-color="#3F3F46"/>
    </radialGradient>
    <linearGradient id="emMoonTerm{s}" x1="6%" y1="8%" x2="96%" y2="92%">
      <stop offset="0%" stop-color="#09090B" stop-opacity="0"/>
      <stop offset="42%" stop-color="#09090B" stop-opacity="0.04"/>
      <stop offset="60%" stop-color="#09090B" stop-opacity="0.28"/>
      <stop offset="78%" stop-color="#09090B" stop-opacity="0.66"/>
      <stop offset="100%" stop-color="#09090B" stop-opacity="0.94"/>
    </linearGradient>
    <radialGradient id="emCrater{s}" cx="34%" cy="30%" r="72%">
      <stop offset="0%" stop-color="#52525B" stop-opacity="0.72"/>
      <stop offset="68%" stop-color="#71717A" stop-opacity="0.44"/>
      <stop offset="100%" stop-color="#FAFAFA" stop-opacity="0.55"/>
    </radialGradient>
    <clipPath id="emClip{s}"><circle cx="32" cy="32" r="29"/></clipPath>
  </defs>
  <g clip-path="url(#emClip{s})">
    <g class="moon-spin">
      <circle cx="32" cy="32" r="29" fill="url(#emMoonBase{s})"/>
      <!-- Lunar maria: subtle shaded plains -->
      <path d="M16 18c4-3 10-4 14-1 3 3 1 8-3 10-5 2-11 1-14-2-2-3-1-6 3-7z" fill="#52525B" opacity="0.32"/>
      <path d="M36 13c5-2 10 1 11 5 1 5-3 9-7 8-4-1-7-4-6-8 0-2 1-4 2-5z" fill="#71717A" opacity="0.34"/>
      <path d="M21 37c5-3 12-1 14 4 2 5-2 10-7 11-6 1-11-3-12-7-1-4 1-7 5-8z" fill="#52525B" opacity="0.26"/>
      <ellipse cx="47" cy="31" rx="6" ry="8" fill="#71717A" opacity="0.26"/>
      <path d="M10 41c3-2 7-2 9 1 2 3 0 7-4 8-4 1-8-1-8-4 0-2 1-4 3-5z" fill="#52525B" opacity="0.22"/>
      <!-- Craters with shaded rims -->
      <circle cx="22" cy="20" r="4.6" fill="url(#emCrater{s})" stroke="#FAFAFA" stroke-opacity="0.42" stroke-width="0.7"/>
      <circle cx="41" cy="18" r="3.3" fill="url(#emCrater{s})" stroke="#FAFAFA" stroke-opacity="0.36" stroke-width="0.6"/>
      <circle cx="31" cy="28" r="5.2" fill="url(#emCrater{s})" stroke="#FAFAFA" stroke-opacity="0.40" stroke-width="0.7"/>
      <circle cx="46" cy="28" r="2.5" fill="url(#emCrater{s})" stroke="#FAFAFA" stroke-opacity="0.32" stroke-width="0.5"/>
      <circle cx="18" cy="34" r="3.7" fill="url(#emCrater{s})" stroke="#FAFAFA" stroke-opacity="0.34" stroke-width="0.6"/>
      <circle cx="36" cy="43" r="4.1" fill="url(#emCrater{s})" stroke="#FAFAFA" stroke-opacity="0.34" stroke-width="0.6"/>
      <circle cx="25" cy="48" r="2.7" fill="url(#emCrater{s})" stroke="#FAFAFA" stroke-opacity="0.30" stroke-width="0.5"/>
      <circle cx="48" cy="43" r="3.0" fill="url(#emCrater{s})" stroke="#FAFAFA" stroke-opacity="0.28" stroke-width="0.5"/>
      <circle cx="13" cy="26" r="1.9" fill="#52525B" opacity="0.46"/>
      <circle cx="29" cy="14" r="1.5" fill="#52525B" opacity="0.42"/>
      <circle cx="41" cy="37" r="1.8" fill="#52525B" opacity="0.42"/>
      <circle cx="22" cy="29" r="1.2" fill="#52525B" opacity="0.44"/>
      <circle cx="34" cy="34" r="1.1" fill="#52525B" opacity="0.40"/>
      <circle cx="53" cy="35" r="1.3" fill="#52525B" opacity="0.38"/>
      <circle cx="15" cy="46" r="1.2" fill="#52525B" opacity="0.36"/>
      <circle cx="44" cy="51" r="1.5" fill="#52525B" opacity="0.34"/>
    </g>
    <circle cx="32" cy="32" r="29" fill="url(#emMoonTerm{s})"/>
  </g>
  <circle cx="32" cy="32" r="29" fill="none" stroke="#A1A1AA" stroke-opacity="0.42" stroke-width="0.8"/>
</svg>"""

MOON_SVG = _MOON_BODY.format(size=64, s="")


def html_moon(size: int = 24, suffix: str = "h") -> str:
    """Inline moon SVG for HTML with unique gradient IDs per instance."""
    return _MOON_BODY.format(size=size, s=suffix)
