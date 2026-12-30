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
    kind: str = "layer"            # "layer" | "group" | "union" | "mask" | "reference"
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
    children: list = field(default_factory=list)   # nested LayerNode (for groups/unions)
    mask: "LayerNode | None" = None
    implicit: bool = False
    # Union outer-silhouette options
    color: str | None = None
    to_color: str | None = None
    line_color: str | None = None
    line_width: float = 5.0
    # Reference layer options (never exported)
    ref_path: str | None = None
    ref_rect: tuple | None = None  # (x, y, w, h) optional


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
        color=opt.get("color"),
        to_color=opt.get("to"),
        line_color=opt.get("line"),
        line_width=float(opt.get("width", 5.0)),
    )


def parse_bezier_path(tokens):
    """Parse M/L/Q/C/Z tokens into (skia.Path, closed, approx_points)."""
    path = skia.Path()
    pts = []
    closed = False
    i = 0

    def xy(tok):
        vals = [float(v) for v in tok.split(",")]
        if len(vals) not in (2, 3):
            raise CelError(f"bezier point '{tok}' must be x,y or x,y,p")
        return vals[0], vals[1], (vals[2] if len(vals) == 3 else 1.0)

    if not tokens:
        raise CelError("bezier needs path commands (M/L/Q/C/Z)")
    cx = cy = 0.0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("M", "m"):
            x, y, p = xy(tokens[i + 1])
            path.moveTo(x, y)
            pts.append((x, y, p))
            cx, cy = x, y
            i += 2
        elif tok in ("L", "l"):
            x, y, p = xy(tokens[i + 1])
            path.lineTo(x, y)
            pts.append((x, y, p))
            cx, cy = x, y
            i += 2
        elif tok in ("Q", "q"):
            qx, qy, _ = xy(tokens[i + 1])
            x, y, p = xy(tokens[i + 2])
            path.quadTo(qx, qy, x, y)
            p0 = pts[-1] if pts else (cx, cy, 1.0)
            for k in range(1, 13):
                t = k / 12.0
                mt = 1.0 - t
                pts.append((mt * mt * p0[0] + 2 * mt * t * qx + t * t * x,
                            mt * mt * p0[1] + 2 * mt * t * qy + t * t * y,
                            p0[2] + (p - p0[2]) * t))
            cx, cy = x, y
            i += 3
        elif tok in ("C", "c"):
            x1, y1, _ = xy(tokens[i + 1])
            x2, y2, _ = xy(tokens[i + 2])
            x, y, p = xy(tokens[i + 3])
            path.cubicTo(x1, y1, x2, y2, x, y)
            p0 = pts[-1] if pts else (cx, cy, 1.0)
            for k in range(1, 17):
                t = k / 16.0
                mt = 1.0 - t
                pts.append((mt**3 * p0[0] + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x,
                            mt**3 * p0[1] + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y,
                            p0[2] + (p - p0[2]) * t))
            cx, cy = x, y
            i += 4
        elif tok in ("Z", "z"):
            path.close()
            closed = True
            i += 1
        else:
            raise CelError(f"unknown bezier token '{tok}', use M/L/Q/C/Z")
    return path, closed, pts


def _shape_path_from_cmd(cmd, args, opt):
    """Build a list of skia.Path objects for fill/circle/ellipse/bezier commands."""
    mirror = float(opt["mirror"]) if "mirror" in opt else None
    if cmd == "fill":
        sets = [parse_points(args, 3)]
        if mirror is not None:
            sets.append([(2 * mirror - x, y, p) for x, y, p in sets[0]])
        return [shape_path(pts) for pts in sets], sets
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
        return paths, None
    if cmd == "bezier":
        path, closed, pts = parse_bezier_path(args)
        paths = [path]
        if mirror is not None:
            mp = skia.Path(path)
            mat = skia.Matrix()
            mat.setScale(-1, 1)
            mat.postTranslate(2 * mirror, 0)
            mp.transform(mat)
            paths.append(mp)
        return paths, (closed, pts)
    return None, None


def parse_document(source):
    """Parse a .cel source into (width, height, bg_color, brushes, root_layers)."""
    from .character import expand_characters

    source = expand_characters(source)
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
            stripped = line.lstrip()
            if not stripped or stripped.startswith("//"):
                continue
            words = shlex.split(line)
            if not words:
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
            if cmd == "reference":
                if not args:
                    raise CelError("reference needs an image path")
                seq += 1
                ref = _build_node("reference", "reference", opt, seq, line_no)
                ref.ref_path = args[0]
                if "x" in opt or "y" in opt or "w" in opt or "h" in opt:
                    ref.ref_rect = (float(opt.get("x", 0)), float(opt.get("y", 0)),
                                    float(opt.get("w", width)), float(opt.get("h", height)))
                stack[-1].children.append(ref)
                continue
            if cmd == "group":
                close_implicit()
                seq += 1
                name = args[0] if args else f"group_{seq}"
                grp = _build_node("group", name, opt, seq, line_no)
                stack[-1].children.append(grp)
                stack.append(grp)
                continue
            if cmd == "union":
                close_implicit()
                seq += 1
                name = args[0] if args else f"union_{seq}"
                unode = _build_node("union", name, opt, seq, line_no)
                stack[-1].children.append(unode)
                stack.append(unode)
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
            # Inside a union block, attach shape commands directly to the union node.
            if stack[-1].kind == "union":
                stack[-1].commands.append((line_no, cmd, args, opt, line))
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
            if cmd == "image":
                if not args:
                    raise CelError("image needs a path")
                img_path = args[0]
                if not os.path.isabs(img_path) and not os.path.exists(img_path):
                    raise CelError(f"image not found '{img_path}'")
                im = skia.Image.open(img_path)
                if im is None:
                    raise CelError(f"cannot open image '{img_path}'")
                ix = float(opt.get("x", 0))
                iy = float(opt.get("y", 0))
                iw = float(opt.get("w", w))
                ih = float(opt.get("h", h))
                paint = skia.Paint(AntiAlias=True)
                paint.setAlphaf(max(0.0, min(1.0, float(opt.get("alpha", opt.get("opacity", 1.0))))))
                if "tint" in opt:
                    tparts = opt["tint"].split(",")
                    tcol = tparts[0]
                    tmode = tparts[1].lower() if len(tparts) >= 2 else "grad"
                    if tmode == "multiply":
                        paint.setColorFilter(skia.ColorFilters.Blend(color(tcol, 1.0), skia.BlendMode.kModulate))
                    else:
                        # Dark-to-light gradient map: keeps dark ink, rich cel shadow, true midtone, bright shine!
                        tc = color(tcol, 1.0)
                        tr, tg, tb = skia.ColorGetR(tc), skia.ColorGetG(tc), skia.ColorGetB(tc)
                        # Lift pure black slightly so dark anime hair still shows shading & sheen.
                        lum_t = 0.299 * tr + 0.587 * tg + 0.114 * tb
                        if lum_t < 36:
                            mid = (max(tr, 26), max(tg, 28), max(tb, 36))
                            hi = (150, 156, 174)
                            shd = (12, 13, 18)
                        else:
                            shd = (int(tr * 0.42), int(tg * 0.40), int(tb * 0.46))
                            mid = (tr, tg, tb)
                            hi = (int(tr * 0.42 + 255 * 0.58),
                                  int(tg * 0.42 + 255 * 0.58),
                                  int(tb * 0.42 + 255 * 0.58))
                        ink = (14, 13, 18)
                        knots = [(0.0, ink), (0.16, ink), (0.36, shd), (0.62, mid), (0.84, hi), (1.0, (245, 246, 250))]

                        def _lut(ch):
                            out_t = []
                            for v in range(256):
                                x = v / 255.0
                                val = knots[-1][1][ch]
                                for (x0, c0), (x1, c1) in zip(knots, knots[1:]):
                                    if x <= x1:
                                        u = (x - x0) / (x1 - x0) if x1 > x0 else 0.0
                                        val = c0[ch] + (c1[ch] - c0[ch]) * u
                                        break
                                out_t.append(max(0, min(255, int(round(val)))))
                            return out_t

                        paint.setColorFilter(skia.TableColorFilter.MakeARGB(
                            list(range(256)), _lut(0), _lut(1), _lut(2)
                        ))
                canvas.drawImageRect(
                    im,
                    skia.Rect.MakeWH(im.width(), im.height()),
                    skia.Rect.MakeXYWH(ix, iy, iw, ih),
                    skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kNone),
                    paint,
                )
                continue
            if cmd == "bezier":
                paths, meta = _shape_path_from_cmd(cmd, args, opt)
                closed, pts = meta
                is_filled = opt.get("fill", "true" if closed else "false").lower() in _TRUE
                if is_filled:
                    paint = skia.Paint(AntiAlias=True, Color=color(opt.get("color", "#888888"),
                                                                   float(opt.get("alpha", 1))))
                    if "to" in opt:
                        ys = [p[1] for p in pts]
                        paint.setShader(skia.GradientShader.MakeLinear(
                            [(0, min(ys)), (0, max(ys))],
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
                                StrokeJoin=skia.Paint.kRound_Join,
                                StrokeCap=skia.Paint.kRound_Cap))
                else:
                    # Open/tapered Bezier stroke using continuous smooth outline.
                    from .draw import outline
                    size = float(opt.get("size", opt.get("width", 6)))
                    t_in, t_out = (float(v) for v in opt.get("taper", "0.25,0.35").split(","))
                    col = color(opt.get("color", opt.get("line", "#1a1420")),
                                float(opt.get("alpha", 1)))
                    paint = skia.Paint(AntiAlias=True, Color=col)
                    if "soft" in opt:
                        paint.setMaskFilter(skia.MaskFilter.MakeBlur(
                            skia.kNormal_BlurStyle, float(opt["soft"])))
                    sets = [pts]
                    if mirror is not None:
                        sets.append([(2 * mirror - x, y, p) for x, y, p in pts])
                    for pset in sets:
                        canvas.drawPath(outline(pset, size, t_in, t_out), paint)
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


def _render_union(node, w, h, scale):
    """Merge child shape paths via Skia boolean union and stroke only outer silhouette."""
    surf = skia.Surface(w * scale, h * scale)
    c = surf.getCanvas()
    c.scale(scale, scale)
    c.clear(skia.Color(0, 0, 0, 0))
    merged = skia.Path()
    has_any = False
    for line_no, cmd, args, opt, _ in node.commands:
        try:
            paths, _ = _shape_path_from_cmd(cmd, args, opt)
            if paths is None:
                raise CelError(f"union only accepts fill/circle/ellipse/bezier, got '{cmd}'")
            for p in paths:
                if not has_any:
                    merged = skia.Path(p)
                    has_any = True
                else:
                    res = skia.Op(merged, p, skia.PathOp.kUnion_PathOp)
                    if res is not None:
                        merged = res
        except CelError as err:
            raise CelError(f"line {line_no}: {err}") from None
        except (ValueError, IndexError, KeyError) as err:
            raise CelError(f"line {line_no}: bad or missing value ({err})") from None
    if not has_any:
        return surf.makeImageSnapshot()
    if node.color is not None:
        fp = skia.Paint(AntiAlias=True, Color=color(node.color, 1.0))
        if node.to_color is not None:
            b = merged.computeTightBounds()
            fp.setShader(skia.GradientShader.MakeLinear(
                [(0, b.top()), (0, b.bottom())],
                [color(node.color), color(node.to_color)]))
        c.drawPath(merged, fp)
    if node.line_color is not None:
        sp = skia.Paint(AntiAlias=True, Color=color(node.line_color),
                        Style=skia.Paint.kStroke_Style,
                        StrokeWidth=node.line_width,
                        StrokeJoin=skia.Paint.kRound_Join)
        c.drawPath(merged, sp)
    return surf.makeImageSnapshot()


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
    elif node.kind == "union":
        raw = _render_union(node, w, h, scale)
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
        if node.hidden or node.kind == "reference":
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


def get_reference_node(source):
    """Return the first reference layer node in a document, or None."""
    _, _, _, _, nodes = parse_document(source)
    for node in nodes:
        if node.kind == "reference":
            return node
    return None


def compare_with_reference(scene_path, out_path, ref_override=None):
    """Render scene (excluding reference) beside and overlaid on its reference image."""
    with open(scene_path, encoding="utf-8") as handle:
        src = handle.read()
    w, h, _, _, _ = parse_document(src)
    ref_node = get_reference_node(src)
    ref_path = ref_override or (ref_node.ref_path if ref_node else None)
    if not ref_path:
        raise CelError("no reference layer in scene; pass --ref PATH")
    if not os.path.isabs(ref_path) and not os.path.exists(ref_path):
        cand = os.path.join(os.path.dirname(scene_path), ref_path)
        if os.path.exists(cand):
            ref_path = cand
    ref_img = skia.Image.open(ref_path)
    if ref_img is None:
        raise OSError(f"cannot open reference image: {ref_path}")
    rendered, _ = render_layers(src, scale=2)  # fast crisp compare
    # 3-panel output: [reference | render | overlay]
    pw, ph = w, h
    gap = 12
    out_w = pw * 3 + gap * 2
    surf = skia.Surface(out_w, ph)
    c = surf.getCanvas()
    c.clear(skia.Color(26, 26, 30))
    smooth_s = skia.SamplingOptions(skia.CubicResampler.Mitchell())
    dst_ref = skia.Rect.MakeXYWH(0, 0, pw, ph)
    dst_ren = skia.Rect.MakeXYWH(pw + gap, 0, pw, ph)
    dst_ovr = skia.Rect.MakeXYWH((pw + gap) * 2, 0, pw, ph)
    src_ref = skia.Rect.MakeWH(ref_img.width(), ref_img.height())
    src_ren = skia.Rect.MakeWH(rendered.width(), rendered.height())
    c.drawImageRect(ref_img, src_ref, dst_ref, smooth_s)
    c.drawImageRect(rendered, src_ren, dst_ren, smooth_s)
    c.drawImageRect(ref_img, src_ref, dst_ovr, smooth_s)
    ovr_paint = skia.Paint(AntiAlias=True)
    ovr_paint.setAlphaf(0.55)
    c.drawImageRect(rendered, src_ren, dst_ovr, smooth_s, ovr_paint)
    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    data = surf.makeImageSnapshot().encodeToData(skia.EncodedImageFormat.kPNG, 100)
    with open(out_path, "wb") as f:
        f.write(bytes(data))
    return out_path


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
