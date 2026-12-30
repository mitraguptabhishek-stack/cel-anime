# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
"""Brush specifications, one-line parser, derivation, and 12 built-in presets."""
from dataclasses import dataclass, replace
import shlex

from .draw import CelError, resolve_hex

ENGINES = ("stamp", "smudge", "bristle", "spray")
TIPS = ("round", "flat", "chisel", "star", "grain", "speck")
TEXTURES = ("none", "paper", "grain", "canvas", "hatch")
SMUDGE_MODES = ("smear", "dull")
SAMPLE_MODES = ("all", "layer")
SPRAY_DISTS = ("uniform", "center", "ring")
NAMED_CURVES = ("linear", "soft", "hard", "flat", "s")


@dataclass(frozen=True)
class BrushSpec:
    name: str = "custom"
    engine: str = "stamp"
    tip: str = "round"
    size: float = 10.0
    spacing: float = 0.15
    opacity: float = 1.0
    flow: float = 1.0
    hardness: float = 0.9
    scatter: float = 0.0
    rotation: str = "0"        # float degrees, "follow", or "random"
    rot_jitter: float = 0.0
    texture: str = "none"
    tex_depth: float = 0.35
    jitter_h: float = 0.0
    jitter_s: float = 0.0
    jitter_v: float = 0.0
    p_size: str = "linear"
    p_opacity: str = "flat"
    p_flow: str = "flat"
    color: str = "#1a1420"
    taper_in: float = 0.0
    taper_out: float = 0.0
    stabilize: float = 0.0
    # Smudge engine options
    smudge_mode: str = "smear"
    smudge_rate: float = 0.75
    color_rate: float = 0.25
    smudge_radius: float = 0.6
    sample: str = "all"        # "all" (below + current) or "layer" (current only)
    # Bristle engine options
    bristles: int = 12
    spread: float = 1.0
    shear: float = 0.0
    depletion: float = 0.0
    soak: float = 0.0
    # Spray engine options
    count: int = 12
    density: float = 0.7
    dist: str = "uniform"


# Key mapping from concise DSL keys to BrushSpec fields.
_FLOAT_KEYS = {
    "size": "size", "spacing": "spacing", "opacity": "opacity", "alpha": "opacity",
    "flow": "flow", "hardness": "hardness", "scatter": "scatter",
    "rot_jitter": "rot_jitter", "tex_depth": "tex_depth", "stabilize": "stabilize",
    "jitter_h": "jitter_h", "jitter_s": "jitter_s", "jitter_v": "jitter_v",
    "smudge_rate": "smudge_rate", "color_rate": "color_rate",
    "smudge_radius": "smudge_radius", "spread": "spread", "shear": "shear",
    "depletion": "depletion", "soak": "soak", "density": "density",
}
_INT_KEYS = {"bristles": "bristles", "count": "count"}
_STR_KEYS = {
    "engine": "engine", "tip": "tip", "rot": "rotation", "rotation": "rotation",
    "texture": "texture", "tex": "texture", "color": "color",
    "p_size": "p_size", "p_opacity": "p_opacity", "p_flow": "p_flow",
    "smudge_mode": "smudge_mode", "sample": "sample", "dist": "dist",
}


def validate_curve(spec):
    if spec in NAMED_CURVES:
        return
    if spec.startswith("pow:"):
        k = float(spec[4:])
        if k <= 0:
            raise CelError(f"curve pow must be > 0, got '{spec}'")
        return
    pairs = spec.split(",")
    if len(pairs) < 2:
        raise CelError(f"bad curve '{spec}', use linear/soft/hard/flat/s/pow:K or x:y,...")
    pts = []
    for p in pairs:
        parts = p.split(":")
        if len(parts) != 2:
            raise CelError(f"bad curve point '{p}', use x:y")
        x, y = float(parts[0]), float(parts[1])
        pts.append((x, y))
    if any(b[0] <= a[0] for a, b in zip(pts, pts[1:])):
        raise CelError(f"curve x values must increase: '{spec}'")


def validate_hex(text):
    resolve_hex(text)


def _validate(spec):
    if spec.engine not in ENGINES:
        raise CelError(f"unknown engine '{spec.engine}', use {'/'.join(ENGINES)}")
    if spec.tip not in TIPS:
        raise CelError(f"unknown tip '{spec.tip}', use {'/'.join(TIPS)}")
    if spec.texture not in TEXTURES:
        raise CelError(f"unknown texture '{spec.texture}', use {'/'.join(TEXTURES)}")
    if spec.smudge_mode not in SMUDGE_MODES:
        raise CelError(f"unknown smudge_mode '{spec.smudge_mode}', use smear/dull")
    if spec.sample not in SAMPLE_MODES:
        raise CelError(f"unknown sample '{spec.sample}', use all/layer")
    if spec.dist not in SPRAY_DISTS:
        raise CelError(f"unknown dist '{spec.dist}', use {'/'.join(SPRAY_DISTS)}")
    if spec.size <= 0:
        raise CelError("size must be > 0")
    if spec.spacing <= 0:
        raise CelError("spacing must be > 0")
    if not (0.0 <= spec.opacity <= 1.0):
        raise CelError("opacity must be 0..1")
    if not (0.0 <= spec.flow <= 1.0):
        raise CelError("flow must be 0..1")
    if not (0.0 <= spec.hardness <= 1.0):
        raise CelError("hardness must be 0..1")
    if spec.scatter < 0:
        raise CelError("scatter must be >= 0")
    if not (0.0 <= spec.stabilize <= 1.0):
        raise CelError("stabilize must be 0..1")
    if spec.bristles < 1:
        raise CelError("bristles must be >= 1")
    if spec.count < 1:
        raise CelError("count must be >= 1")
    if spec.rotation not in ("follow", "random"):
        float(spec.rotation)
    validate_hex(spec.color)
    for c in (spec.p_size, spec.p_opacity, spec.p_flow):
        validate_curve(c)


def apply_options(base, opt):
    """Return a new BrushSpec derived from base with key=value overrides."""
    updates = {}
    for key, val in opt.items():
        if key in ("from", "mirror"):
            continue
        if key == "taper":
            parts = val.split(",")
            if len(parts) != 2:
                raise CelError("taper must be in,out")
            updates["taper_in"], updates["taper_out"] = float(parts[0]), float(parts[1])
        elif key in _FLOAT_KEYS:
            updates[_FLOAT_KEYS[key]] = float(val)
        elif key in _INT_KEYS:
            updates[_INT_KEYS[key]] = int(val)
        elif key in _STR_KEYS:
            updates[_STR_KEYS[key]] = val
        else:
            raise CelError(f"unknown brush option '{key}'")
    spec = replace(base, **updates)
    _validate(spec)
    return spec


def parse_brush_line(text, registry=None, line_no=None):
    """Parse one line: '[brush] NAME [from=BASE] key=val ...' into BrushSpec."""
    try:
        words = shlex.split(text)
        if words and words[0] == "brush":
            words = words[1:]
        if not words:
            raise CelError("missing brush name")
        name = words[0]
        if "=" in name:
            raise CelError("brush name must come first")
        opt = {}
        for w in words[1:]:
            if "=" not in w:
                raise CelError(f"expected key=value, got '{w}'")
            k, v = w.split("=", 1)
            opt[k] = v
        source = registry if registry is not None else PRESETS
        if "from" in opt:
            base_name = opt["from"]
            if base_name not in source:
                raise CelError(f"unknown base brush '{base_name}'")
            base = source[base_name]
        else:
            base = BrushSpec()
        spec = replace(apply_options(base, opt), name=name)
        if registry is not None:
            registry[name] = spec
        return spec
    except CelError as err:
        prefix = f"line {line_no}: " if line_no is not None else ""
        raise CelError(f"{prefix}{err}") from None
    except ValueError as err:
        prefix = f"line {line_no}: " if line_no is not None else ""
        raise CelError(f"{prefix}bad value ({err})") from None


# 12 original built-in presets (no Krita presets or images copied).
_PRESET_LINES = (
    "gpen engine=stamp tip=round size=10 spacing=0.05 opacity=1 flow=1 hardness=0.98 taper=0.28,0.38 p_size=linear color=#1a1420",
    "maru engine=stamp tip=round size=5 spacing=0.05 opacity=1 flow=1 hardness=0.98 taper=0.38,0.48 p_size=hard color=#1a1420",
    "pencil engine=stamp tip=grain size=9 spacing=0.07 opacity=0.9 flow=0.32 hardness=0.65 scatter=0.14 texture=paper tex_depth=0.55 p_opacity=soft p_size=soft color=#322b38",
    "charcoal engine=stamp tip=grain size=24 spacing=0.08 opacity=0.92 flow=0.28 hardness=0.45 scatter=0.28 rot=random texture=grain tex_depth=0.68 p_size=linear color=#221d26",
    "marker engine=stamp tip=chisel size=26 spacing=0.05 opacity=0.6 flow=0.85 hardness=0.92 rot=35 p_size=flat color=#e8735a",
    "airbrush engine=stamp tip=round size=56 spacing=0.06 opacity=0.92 flow=0.34 hardness=0.05 p_flow=soft p_size=linear color=#4d7cff",
    "smear engine=smudge tip=round size=34 spacing=0.06 opacity=0.96 flow=0.52 hardness=0.05 smudge_mode=smear smudge_rate=0.965 color_rate=0.03 smudge_radius=0.55 color=#f4a261",
    "blender engine=smudge tip=round size=42 spacing=0.06 opacity=0.92 flow=0.42 hardness=0.05 smudge_mode=dull smudge_rate=0.96 color_rate=0.0 smudge_radius=0.65 color=#888888",
    "oil engine=bristle tip=flat size=28 spacing=0.06 opacity=0.96 flow=0.92 hardness=0.88 bristles=20 spread=0.88 shear=0.32 depletion=0.18 soak=0.2 color=#3b5998",
    "drybrush engine=bristle tip=round size=22 spacing=0.06 opacity=0.92 flow=0.85 hardness=0.9 bristles=16 spread=1.05 shear=0.18 depletion=0.58 soak=0.05 texture=canvas tex_depth=0.3 color=#2a1a22",
    "splatter engine=spray tip=speck size=48 spacing=0.22 opacity=0.9 flow=0.85 hardness=0.85 count=18 density=0.65 dist=uniform rot=random jitter_h=12 jitter_s=0.1 jitter_v=0.15 color=#d94e6f",
    "stars engine=spray tip=star size=54 spacing=0.38 opacity=1 flow=0.95 hardness=0.95 count=6 density=0.5 dist=ring rot=random jitter_h=25 jitter_v=0.2 color=#ffd166",
)

PRESETS = {}
for _line in _PRESET_LINES:
    parse_brush_line(_line, registry=PRESETS)


def list_brushes():
    """Return one short line per built-in brush preset and legacy brush."""
    lines = []
    for name, spec in PRESETS.items():
        lines.append(f"{name}: {spec.engine} tip={spec.tip} size={spec.size:g} color={spec.color}")
    for name in ("ink", "pencil", "marker", "air"):
        lines.append(f"{name}: legacy stroke brush")
    return lines
