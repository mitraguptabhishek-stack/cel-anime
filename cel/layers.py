# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
"""Stage 2 layer compositor: named layers, groups, masks, clipping, FX, caching."""
from dataclasses import dataclass, field
import hashlib
import os
import re
import shlex

import skia

from .draw import BLENDS, BRUSHES, RENDER_SCALE, CelError, color, parse_points, shape_path, stroke

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _parse_bool(val, key):
    low = val.lower()
    if low in _TRUE:
        return True
    if low in _FALSE:
        return False
    raise CelError(f"{key} must be true or false, got '{val}'")


def _parse_glow(opt):
    """Parse glow=SIGMA[,#color[,alpha]] plus optional glow_color= / glow_alpha=."""
    if "glow" not in opt:
        return 0.0, None, 0.8
    parts = opt["glow"].split(",")
    sigma = float(parts[0])
    if sigma < 0:
        raise CelError("glow sigma must be >= 0")
    gcol = parts[1] if len(parts) >= 2 else opt.get("glow_color")
    galpha = float(parts[2]) if len(parts) >= 3 else float(opt.get("glow_alpha", 0.85))
    if gcol is not None:
        color(gcol)
    return sigma, gcol, max(0.0, min(1.0, galpha))


def _parse_tint(opt):
    """Parse tint=#color[,alpha] plus optional tint_alpha=."""
    if "tint" not in opt:
        return None, 0.0
    parts = opt["tint"].split(",")
    tcol = parts[0]
    color(tcol)
    talpha = float(parts[1]) if len(parts) >= 2 else float(opt.get("tint_alpha", 0.5))
    return tcol, max(0.0, min(1.0, talpha))


@dataclass
class LayerNode:
    name: str
    kind: str = "layer"            # "layer" | "group" | "mask"
    order: int = 0
    seq: int = 0
    hidden: bool = False
    opacity: float = 1.0
    blend: str = "normal"
    clip: bool = False
    blur: float = 0.0
    glow: float = 0.0
    glow_color: str | None = None
    glow_alpha: float = 0.85
    tint: str | None = None
    tint_alpha: float = 0.0
    commands: list = field(default_factory=list)   # (line_no, cmd, args, opt, raw_line)
    children: list = field(default_factory=list)   # nested LayerNode (for groups)
    mask: "LayerNode | None" = None
    implicit: bool = False


class LayerCache:
    """In-memory cache of rendered layer images keyed by content hash."""

    def __init__(self):
        self._store = {}
        self.hits = 0
        self.misses = 0

    def get(self, key):
        img = self._store.get(key)
        if img is not None:
            self.hits += 1
        return img

    def put(self, key, image):
        self.misses += 1
        self._store[key] = image


def _build_node(kind, name, opt, seq, line_no, implicit=False):
    blend = opt.get("blend", "normal")
    if blend not in BLENDS:
        raise CelError(f"blend must be one of {' '.join(BLENDS)}")
    opacity = float(opt.get("opacity", opt.get("alpha", 1.0)))
    if not (0.0 <= opacity <= 1.0):
        raise CelError("opacity must be 0..1")
    hidden = _parse_bool(opt.get("hide", "false"), "hide")
    if "visible" in opt:
        hidden = not _parse_bool(opt["visible"], "visible")
    clip = _parse_bool(opt.get("clip", "false"), "clip")
    blur = float(opt.get("blur", 0.0))
    if blur < 0:
        raise CelError("blur must be >= 0")
    glow, glow_color, glow_alpha = _parse_glow(opt)
    tint, tint_alpha = _parse_tint(opt)
    order = int(opt.get("order", seq))
    return LayerNode(
        name=name, kind=kind, order=order, seq=seq, hidden=hidden,
        opacity=opacity, blend=blend, clip=clip, blur=blur,
        glow=glow, glow_color=glow_color, glow_alpha=glow_alpha,
        tint=tint, tint_alpha=tint_alpha, implicit=implicit,
    )


def parse_document(source):
    """Parse a .cel source into (width, height, bg_color, brushes, root_layers)."""
    width = height = 0
    bg = "#ffffff"
    has_canvas = False
    brushes = []
    root = LayerNode(name="root", kind="group")
    stack = [root]          # active groups
    active_layer = None     # active leaf layer (or mask)
    active_mask = False
    seq = 0
    unnamed_idx = 0

    def close_implicit():
        nonlocal active_layer
        active_layer = None

    for line_no, line in enumerate(source.splitlines(), 1):
        try:
            words = shlex.split(line)
            if not words or words[0].startswith("//"):
                continue
            cmd, rest = words[0], words[1:]
            opt = dict(w.split("=", 1) for w in rest if "=" in w)
            args = [w for w in rest if "=" not in w]
            if cmd == "brush":
                brushes.append((line_no, line))
                continue
            if cmd == "canvas":
                width, height = int(args[0]), int(args[1])
                bg = args[2] if len(args) > 2 else "#ffffff"
                color(bg)
                has_canvas = True
                continue
            if not has_canvas:
                raise CelError("start with: canvas WIDTH HEIGHT #colour")
            if cmd == "group":
                close_implicit()
                seq += 1
                name = args[0] if args else f"group_{seq}"
                grp = _build_node("group", name, opt, seq, line_no)
                stack[-1].children.append(grp)
                stack.append(grp)
                continue
            if cmd == "layer":
                if active_mask:
                    raise CelError("close mask with 'end' before starting a layer")
                seq += 1
                if args:
                    name = args[0]
                else:
                    unnamed_idx += 1
                    name = f"layer_{unnamed_idx}"
                node = _build_node("layer", name, opt, seq, line_no)
                stack[-1].children.append(node)
                active_layer = node
                continue
            if cmd == "mask":
                if active_layer is None:
                    raise CelError("mask needs a layer before it")
                if active_mask:
                    raise CelError("nested mask is not allowed")
                seq += 1
                name = args[0] if args else f"{active_layer.name}_mask"
                mnode = _build_node("mask", name, opt, seq, line_no)
                active_layer.mask = mnode
                active_mask = True
                continue
            if cmd == "end":
                if active_mask:
                    active_mask = False
                elif len(stack) > 1:
                    close_implicit()
                    stack.pop()
                else:
                    raise CelError("unexpected 'end'")
                continue
            # Drawing command: attach to active mask, active layer, or implicit base layer.
            if active_mask:
                active_layer.mask.commands.append((line_no, cmd, args, opt, line))
            else:
                if active_layer is None:
                    seq += 1
                    unnamed_idx += 1
                    active_layer = _build_node("layer", "base", {}, seq, line_no, implicit=True)
                    stack[-1].children.append(active_layer)
                active_layer.commands.append((line_no, cmd, args, opt, line))
        except CelError as err:
            raise CelError(f"line {line_no}: {err}") from None
        except (ValueError, IndexError, KeyError) as err:
            raise CelError(f"line {line_no}: bad or missing value ({err})") from None

    if not has_canvas:
        raise CelError("empty drawing")
    if active_mask:
        raise CelError("unclosed mask (add 'end')")
    if len(stack) > 1:
        raise CelError(f"unclosed group '{stack[-1].name}' (add 'end')")
    return width, height, bg, brushes, root.children


def _node_hash(node, w, h, scale, registry_sig, under_sig=""):
    h_obj = hashlib.blake2b(digest_size=16)
    h_obj.update(f"{w}x{h}@{scale}|{node.name}|{node.kind}|{node.blend}|{node.opacity}|"
                 f"{node.blur}|{node.glow}|{node.glow_color}|{node.glow_alpha}|"
                 f"{node.tint}|{node.tint_alpha}|{registry_sig}|{under_sig}".encode("utf-8"))
    for line_no, _, _, _, raw in node.commands:
        h_obj.update(f"\n{line_no}:{raw}".encode("utf-8"))
    if node.mask is not None:
        h_obj.update(b"\nMASK:")
        h_obj.update(_node_hash(node.mask, w, h, scale, registry_sig).encode("ascii"))
    for ch in sorted(node.children, key=lambda n: (n.order, n.seq)):
        h_obj.update(b"\nCHILD:")
        h_obj.update(_node_hash(ch, w, h, scale, registry_sig).encode("ascii"))
    return h_obj.hexdigest()


def _registry_signature(registry):
    parts = [f"{k}={v}" for k, v in sorted(registry.items())]
    return hashlib.blake2b("|".join(parts).encode("utf-8"), digest_size=8).hexdigest()


def _draw_commands(node, w, h, scale, registry, under_surface=None):
    from .brushes import apply_options
    from .engines import draw_stroke

    surface = skia.Surface(w * scale, h * scale)
    canvas = surface.getCanvas()
    canvas.scale(scale, scale)
    canvas.clear(skia.Color(0, 0, 0, 0))
    clip_path = None
    for line_no, cmd, args, opt, _ in node.commands:
        try:
            mirror = float(opt["mirror"]) if "mirror" in opt else None
            if cmd == "use":
                if not args:
                    raise CelError("use needs a brush name")
                bname, pt_args = args[0], args[1:]
                if bname not in registry:
                    raise CelError(f"unknown brush '{bname}'")
                spec = apply_options(registry[bname], opt)
                sets = [parse_points(pt_args, 2)]
                if mirror is not None:
                    sets.append([(2 * mirror - x, y, p) for x, y, p in sets[0]])
                for idx, pts in enumerate(sets):
                    draw_stroke(canvas, surface, spec, pts, seed=line_no * 31 + idx,
                                under_surface=under_surface, scale=scale)
                continue
            if cmd in BRUSHES:
                sets = [parse_points(args, 2)]
                if mirror is not None:
                    sets.append([(2 * mirror - x, y, p) for x, y, p in sets[0]])
                for pts in sets:
                    stroke(canvas, cmd, pts, opt, seed=line_no)
                continue
            if cmd in registry:
                spec = apply_options(registry[cmd], opt)
                sets = [parse_points(args, 2)]
                if mirror is not None:
                    sets.append([(2 * mirror - x, y, p) for x, y, p in sets[0]])
                for idx, pts in enumerate(sets):
                    draw_stroke(canvas, surface, spec, pts, seed=line_no * 31 + idx,
                                under_surface=under_surface, scale=scale)
                continue
            if cmd in ("circle", "ellipse"):
                if cmd == "circle":
                    cx, cy, rad = float(args[0]), float(args[1]), float(args[2])
                    if rad <= 0:
                        raise CelError("circle radius must be > 0")
                    rx, ry = rad, rad
                else:
                    cx, cy, rx, ry = float(args[0]), float(args[1]), float(args[2]), float(args[3])
                    if rx <= 0 or ry <= 0:
                        raise CelError("ellipse rx and ry must be > 0")
                centers = [(cx, cy)]
                if mirror is not None:
                    centers.append((2 * mirror - cx, cy))
                rot = float(opt.get("rot", 0.0))
                paths = []
                for mx, my in centers:
                    p = skia.Path()
                    p.addOval(skia.Rect.MakeLTRB(mx - rx, my - ry, mx + rx, my + ry))
                    if rot:
                        mat = skia.Matrix()
                        mat.setRotate(rot, mx, my)
                        p.transform(mat)
                    paths.append(p)
                paint = skia.Paint(AntiAlias=True, Color=color(opt.get("color", "#888888"),
                                                               float(opt.get("alpha", 1))))
                if "to" in opt:
                    paint.setShader(skia.GradientShader.MakeLinear(
                        [(0, cy - ry), (0, cy + ry)],
                        [color(opt.get("color", "#888888")), color(opt["to"])]))
                if "soft" in opt:
                    paint.setMaskFilter(skia.MaskFilter.MakeBlur(
                        skia.kNormal_BlurStyle, float(opt["soft"])))
                clip_path = skia.Path()
                for path in paths:
                    canvas.drawPath(path, paint)
                    clip_path.addPath(path)
                    if "line" in opt:
                        canvas.drawPath(path, skia.Paint(
                            AntiAlias=True, Color=color(opt["line"]),
                            Style=skia.Paint.kStroke_Style,
                            StrokeWidth=float(opt.get("width", 4)),
                            StrokeJoin=skia.Paint.kRound_Join))
                continue
            if cmd not in ("fill", "shade"):
                raise CelError(f"unknown command '{cmd}'")
            sets = [parse_points(args, 3)]
            if mirror is not None:
                sets.append([(2 * mirror - x, y, p) for x, y, p in sets[0]])
            paths = [shape_path(pts) for pts in sets]
            paint = skia.Paint(AntiAlias=True, Color=color(opt.get("color", "#888888"),
                                                           float(opt.get("alpha", 1))))
            if "to" in opt:
                ys = [p[1] for pts in sets for p in pts]
                paint.setShader(skia.GradientShader.MakeLinear(
                    [(0, min(ys)), (0, max(ys))],
                    [color(opt.get("color", "#888888")), color(opt["to"])]))
            if "soft" in opt:
                paint.setMaskFilter(skia.MaskFilter.MakeBlur(
                    skia.kNormal_BlurStyle, float(opt["soft"])))
            if cmd == "shade":
                if clip_path is None:
                    raise CelError("shade needs a fill before it")
                canvas.save()
                canvas.clipPath(clip_path, doAntiAlias=True)
                for path in paths:
                    canvas.drawPath(path, paint)
                canvas.restore()
                continue
            clip_path = skia.Path()
            for path in paths:
                canvas.drawPath(path, paint)
                clip_path.addPath(path)
                if "line" in opt:
                    canvas.drawPath(path, skia.Paint(
                        AntiAlias=True, Color=color(opt["line"]),
                        Style=skia.Paint.kStroke_Style,
                        StrokeWidth=float(opt.get("width", 4)),
                        StrokeJoin=skia.Paint.kRound_Join))
        except CelError as err:
            raise CelError(f"line {line_no}: {err}") from None
        except (ValueError, IndexError, KeyError) as err:
            raise CelError(f"line {line_no}: bad or missing value ({err})") from None
    return surface.makeImageSnapshot()


def _apply_effects(img, node, w, h, scale, mask_img=None):
    """Apply optional mask, tint, glow, and blur to a layer image."""
    if not (mask_img is not None or node.tint is not None or node.glow > 0 or node.blur > 0):
        return img
    surf = skia.Surface(w * scale, h * scale)
    c = surf.getCanvas()
    c.clear(skia.Color(0, 0, 0, 0))
    # Work on masked/tinted copy first.
    base_surf = skia.Surface(w * scale, h * scale)
    bc = base_surf.getCanvas()
    bc.clear(skia.Color(0, 0, 0, 0))
    bp = skia.Paint(AntiAlias=True)
    if node.tint is not None:
        bp.setColorFilter(skia.ColorFilters.Blend(
            color(node.tint, node.tint_alpha), skia.BlendMode.kSrcATop))
    bc.drawImage(img, 0, 0, skia.SamplingOptions(), bp)
    if mask_img is not None:
        bc.drawImage(mask_img, 0, 0, skia.SamplingOptions(),
                     skia.Paint(BlendMode=skia.BlendMode.kDstIn))
    prepared = base_surf.makeImageSnapshot()

    if node.glow > 0:
        gp = skia.Paint(AntiAlias=True)
        gs = node.glow * scale
        gp.setImageFilter(skia.ImageFilters.Blur(gs, gs))
        gp.setAlphaf(node.glow_alpha)
        if node.glow_color is not None:
            gp.setColorFilter(skia.ColorFilters.Blend(
                color(node.glow_color, 1.0), skia.BlendMode.kSrcIn))
        c.drawImage(prepared, 0, 0, skia.SamplingOptions(), gp)

    fp = skia.Paint(AntiAlias=True)
    if node.blur > 0:
        bs = node.blur * scale
        fp.setImageFilter(skia.ImageFilters.Blur(bs, bs))
    c.drawImage(prepared, 0, 0, skia.SamplingOptions(), fp)
    return surf.makeImageSnapshot()


def _uses_under_smudge(node, registry):
    for _, cmd, args, opt, _ in node.commands:
        if opt.get("sample", "all") == "layer":
            continue
        bname = args[0] if cmd == "use" and args else cmd
        spec = registry.get(bname)
        if spec is not None and spec.engine == "smudge":
            return True
    return False


def _save_downscaled(img, out_w, out_h, path):
    surf = skia.Surface(out_w, out_h)
    c = surf.getCanvas()
    c.drawImageRect(img, skia.Rect.MakeWH(img.width(), img.height()),
                    skia.Rect.MakeWH(out_w, out_h),
                    skia.SamplingOptions(skia.CubicResampler.Mitchell()),
                    skia.Paint(AntiAlias=True))
    data = surf.makeImageSnapshot().encodeToData(skia.EncodedImageFormat.kPNG, 100)
    if data is None:
        raise OSError(f"failed to encode PNG: {path}")
    with open(path, "wb") as f:
        f.write(bytes(data))


def _render_node(node, w, h, scale, registry, cache, under_surface=None):
    reg_sig = _registry_signature(registry)
    under_sig = ""
    need_under = _uses_under_smudge(node, registry) and under_surface is not None
    if need_under:
        snap = under_surface.makeImageSnapshot()
        under_sig = hashlib.blake2b(snap.tobytes(), digest_size=8).hexdigest()
    key = _node_hash(node, w, h, scale, reg_sig, under_sig)
    if cache is not None:
        cached = cache.get(key)
        if cached is not None:
            return cached

    if node.kind == "group":
        raw = _composite_list(node.children, w, h, scale, registry, cache, bg=None)
    else:
        raw = _draw_commands(node, w, h, scale, registry,
                             under_surface=under_surface if need_under else None)
    mask_img = None
    if node.mask is not None:
        mask_img = _render_node(node.mask, w, h, scale, registry, cache)
    img = _apply_effects(raw, node, w, h, scale, mask_img=mask_img)
    if cache is not None:
        cache.put(key, img)
    return img


def _composite_list(nodes, w, h, scale, registry, cache, bg=None, exports=None):
    surf = skia.Surface(w * scale, h * scale)
    c = surf.getCanvas()
    c.clear(color(bg) if bg is not None else skia.Color(0, 0, 0, 0))
    ordered = sorted(nodes, key=lambda n: (n.order, n.seq))
    last_base_img = None
    for idx, node in enumerate(ordered):
        if node.hidden:
            continue
        img = _render_node(node, w, h, scale, registry, cache, under_surface=surf)
        if exports is not None:
            exports.append((idx + 1, node.name, img))
        if node.clip and last_base_img is not None:
            csurf = skia.Surface(w * scale, h * scale)
            cc = csurf.getCanvas()
            cc.clear(skia.Color(0, 0, 0, 0))
            cc.drawImage(img, 0, 0)
            cc.drawImage(last_base_img, 0, 0, skia.SamplingOptions(),
                         skia.Paint(BlendMode=skia.BlendMode.kDstIn))
            draw_img = csurf.makeImageSnapshot()
        else:
            draw_img = img
            last_base_img = img
        paint = skia.Paint(BlendMode=BLENDS[node.blend])
        paint.setAlphaf(node.opacity)
        c.drawImage(draw_img, 0, 0, skia.SamplingOptions(), paint)
    return surf.makeImageSnapshot()


def render_layers(source, cache=None, scale=RENDER_SCALE, export_dir=None):
    """Render a document via the layer compositor; optionally export each layer PNG."""
    from .brushes import PRESETS, parse_brush_line

    w, h, bg, brush_lines, nodes = parse_document(source)
    registry = dict(PRESETS)
    for line_no, line in brush_lines:
        parse_brush_line(line, registry=registry, line_no=line_no)
    exports = [] if export_dir else None
    big = _composite_list(nodes, w, h, scale, registry, cache, bg=bg, exports=exports)
    if export_dir:
        os.makedirs(export_dir, exist_ok=True)
        for idx, name, limg in exports:
            safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", name).strip("_") or f"layer_{idx}"
            _save_downscaled(limg, w, h, os.path.join(export_dir, f"{idx:02d}_{safe}.png"))
    if scale == 1:
        return big, nodes
    out_surf = skia.Surface(w, h)
    out_surf.getCanvas().drawImageRect(
        big, skia.Rect.MakeWH(big.width(), big.height()), skia.Rect.MakeWH(w, h),
        skia.SamplingOptions(skia.CubicResampler.Mitchell()),
        skia.Paint(AntiAlias=True))
    return out_surf.makeImageSnapshot(), nodes


def list_layers(source):
    """Return compact text lines listing layers and groups in draw order."""
    _, _, _, _, nodes = parse_document(source)
    lines = []

    def walk(items, depth=0):
        indent = "  " * depth
        for node in sorted(items, key=lambda n: (n.order, n.seq)):
            flags = []
            if node.hidden:
                flags.append("hide")
            if node.clip:
                flags.append("clip")
            if node.mask is not None:
                flags.append("mask")
            if node.blur > 0:
                flags.append(f"blur={node.blur:g}")
            if node.glow > 0:
                flags.append(f"glow={node.glow:g}")
            if node.tint is not None:
                flags.append(f"tint={node.tint}")
            extra = f" [{', '.join(flags)}]" if flags else ""
            lines.append(f"{indent}{node.order}: {node.name} ({node.kind}, {node.blend}, {node.opacity:g}){extra}")
            if node.children:
                walk(node.children, depth + 1)

    walk(nodes)
    return lines
