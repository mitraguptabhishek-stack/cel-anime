# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
"""Zero-coordinate `character` macro expander backed by original cel/parts/*.cel templates."""
import os
import shlex

from .draw import CelError, resolve_hex

PARTS_DIR = os.path.join(os.path.dirname(__file__), "parts")
PART_SLOTS = ("face", "hair", "eyes", "mouth", "outfit")
COLOR_DEFAULTS = {
    "hair_color": "black",
    "eye_color": "brown",
    "skin_color": "skin",
    "shadow_color": "skin_shadow",
    "outfit_color": "#252c3f",
    "rim_color": "#ffe6c2",
    "line_color": "#141018",
}
VALID_KEYS = set(PART_SLOTS) | set(COLOR_DEFAULTS)


def list_parts():
    """Return {slot: sorted list of part names} discovered from cel/parts/."""
    found = {}
    for slot in PART_SLOTS:
        d = os.path.join(PARTS_DIR, slot)
        if os.path.isdir(d):
            found[slot] = sorted(
                os.path.splitext(fn)[0] for fn in os.listdir(d) if fn.endswith(".cel")
            )
        else:
            found[slot] = []
    return found


def _load_part(slot, name, palette):
    path = os.path.join(PARTS_DIR, slot, f"{name}.cel")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    parts_posix = PARTS_DIR.replace("\\", "/")
    text = text.replace("$parts_dir", parts_posix)
    for key, val in palette.items():
        text = text.replace(f"${key}", val)
    return text


def _split_hair(text):
    """Split a hair part file into (back_lines, front_lines) on `// --- FRONT ---`."""
    back, front = [], []
    target = back
    for line in text.splitlines():
        if "// --- FRONT ---" in line:
            target = front
            continue
        if "// --- BACK ---" in line:
            target = back
            continue
        target.append(line)
    return "\n".join(back), "\n".join(front)


def _expand_one(name, opt, line_no):
    parts = list_parts()
    for key in opt:
        if key not in VALID_KEYS:
            valid = ", ".join(sorted(VALID_KEYS))
            raise CelError(f"line {line_no}: unknown character option '{key}', use: {valid}")

    chosen = {
        "face": opt.get("face", "default"),
        "hair": opt.get("hair", "messy_short"),
        "eyes": opt.get("eyes", "half_lidded"),
        "mouth": opt.get("mouth", "smirk"),
        "outfit": opt.get("outfit", "hoodie"),
    }
    for slot, val in chosen.items():
        if val not in parts[slot]:
            valid = ", ".join(parts[slot])
            raise CelError(f"line {line_no}: bad {slot} '{val}', use: {valid}")

    palette = {}
    for ckey, default in COLOR_DEFAULTS.items():
        raw = opt.get(ckey, default)
        try:
            palette[ckey] = resolve_hex(raw)
        except CelError as err:
            raise CelError(f"line {line_no}: {ckey} {err}") from None

    hair_back, hair_front = _split_hair(_load_part("hair", chosen["hair"], palette))
    outfit_src = _load_part("outfit", chosen["outfit"], palette)
    face_src = _load_part("face", chosen["face"], palette)
    eyes_src = _load_part("eyes", chosen["eyes"], palette)
    mouth_src = _load_part("mouth", chosen["mouth"], palette)

    # Auto layering: hair_back -> face -> eyes -> mouth -> hair_front -> outfit.
    is_png = ("$parts_dir" in open(os.path.join(PARTS_DIR, "face", f"{chosen['face']}.cel"), encoding="utf-8").read()
              or "image " in face_src)
    parts_out = [
        f"layer {name}_hair_back",
        hair_back,
        f"layer {name}_face",
        face_src,
    ]
    if not is_png:
        parts_out += [
            f"layer {name}_shadow clip=true blend=multiply opacity=0.45",
            f"bezier M 352,210 L 420,220 L 420,480 L 304,480 Q 348,430 358,360 Q 360,290 352,210 Z color={palette['shadow_color']}",
            f"bezier M 200,200 L 405,200 L 405,310 L 368,288 L 340,318 L 300,286 L 260,316 L 228,286 L 200,310 Z color={palette['shadow_color']} soft=2",
        ]
    parts_out += [
        f"layer {name}_eyes",
        eyes_src,
        f"layer {name}_mouth",
        mouth_src,
        f"layer {name}_hair_front",
        hair_front,
        f"layer {name}_outfit",
        outfit_src,
    ]
    if not is_png:
        parts_out += [
            f"layer {name}_rim blend=screen opacity=0.85 glow=6,{palette['rim_color']},0.5",
            f"bezier M 186,268 Q 194,186 286,158 size=6 color={palette['rim_color']} taper=0.35,0.4",
            f"bezier M 102,624 Q 134,580 218,560 size=5.5 color={palette['rim_color']} taper=0.35,0.4",
        ]
    return "\n".join(parts_out)


def expand_characters(source):
    """Expand any `character NAME key=val ...` blocks (including indented continuations)."""
    if "character " not in source and not source.lstrip().startswith("character"):
        return source
    lines = source.splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip()
        if not stripped or stripped.startswith("//"):
            out.append(line)
            i += 1
            continue
        if stripped.startswith("character") and (len(stripped) == 9 or stripped[9].isspace()):
            start_no = i + 1
            chunk = stripped
            i += 1
            # Fold indented continuation lines containing key=value pairs.
            while i < len(lines):
                nxt = lines[i]
                if nxt.startswith((" ", "\t")) and "=" in nxt and not nxt.lstrip().startswith("//"):
                    chunk += " " + nxt.strip()
                    i += 1
                else:
                    break
            try:
                words = shlex.split(chunk)
            except ValueError as err:
                raise CelError(f"line {start_no}: {err}") from None
            if len(words) < 2 or "=" in words[1]:
                raise CelError(f"line {start_no}: use character NAME [key=value ...]")
            name = words[1]
            opt = {}
            for w in words[2:]:
                if "=" not in w:
                    raise CelError(f"line {start_no}: expected key=value, got '{w}'")
                k, v = w.split("=", 1)
                opt[k] = v
            out.append(_expand_one(name, opt, start_no))
            continue
        out.append(line)
        i += 1
    return "\n".join(out)
