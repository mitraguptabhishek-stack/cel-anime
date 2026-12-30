# Cel

Cel is an open-source anime animation program for AI agents. Any developer is welcome to help take Cel further. Cel will remain open source. No GUI. An agent writes a short text scene file and renders a deterministic anime-style MP4 using Python, `skia-python`, and FFmpeg.

**Status:** early development

## Planned Stack
- Python 3.12+ (PSF License)
- `skia-python` (BSD-3-Clause)
- FFmpeg (external subprocess, not bundled)

## Planned Commands
- `cel check` — validate a scene file
- `cel preview` — render a single frame
- `cel render` — render the final MP4

## Roadmap
1. Still face (scene format, layers, basic composition)
2. Blink and lips (keyframes, easing, drawings on twos, blink, lip flaps)
3. Hair, camera and effects (hair sway, cel shading, rim light, pan/zoom/shake, glow, blur, particles, impact lines, sweat drop, flash)

## Character Parts (Prototype)
Parts in `cel/parts/` are AI-generated prototype art aligned to a shared `600x800` anchor grid:
- `face`: `default`
- `hair`: `messy_short`
- `eyes`: `half_lidded`
- `mouth`: `smirk`
- `outfit`: `hoodie`

Known limitation: `messy_short` hair has a flat horizontal cut near the ears where `hair_back` and `hair_front` split.

## License
Copyright (C) 2026 Abhishek Vilas, founder of Cel. Licensed under GPL-3.0-or-later.
