# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
"""Drawing engine: a short text file in, a layered illustration out."""
import math
import random
import shlex

import skia

BRUSHES = ("ink", "pencil", "marker", "air")
BLENDS = {"normal": skia.BlendMode.kSrcOver, "multiply": skia.BlendMode.kMultiply,
          "screen": skia.BlendMode.kScreen, "add": skia.BlendMode.kPlus}


class CelError(Exception):
    pass


def color(text, alpha=1.0):
    h = text.lstrip("#")
    if len(h) != 6:
        raise CelError(f"bad colour '{text}', use #rrggbb")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return skia.Color(r, g, b, round(255 * max(0, min(1, alpha))))


RENDER_SCALE = 3


def stabilize_points(points, amount=0.0):
    """Smooth shaky input points while keeping start and end anchored."""
    if amount <= 0 or len(points) < 3:
        return list(points)
    strength = max(0.0, min(1.0, amount))
    passes = max(1, int(round(strength * 4)))
    w = 0.25 + 0.5 * strength
    pts = list(points)
    for _ in range(passes):
        nxt = [pts[0]]
        for i in range(1, len(pts) - 1):
            a, b, c = pts[i - 1], pts[i], pts[i + 1]
            nxt.append((
                b[0] * (1.0 - w) + 0.5 * (a[0] + c[0]) * w,
                b[1] * (1.0 - w) + 0.5 * (a[1] + c[1]) * w,
                b[2] * (1.0 - w) + 0.5 * (a[2] + c[2]) * w,
            ))
        nxt.append(pts[-1])
        pts = nxt
    return pts


def _catmull_point(p0, p1, p2, p3, t0, t1, t2, t3, t):
    """Centripetal Catmull-Rom evaluation (Barry-Goldman pyramidal formula)."""
    def lerp(a, b, ta, tb):
        denom = tb - ta
        if abs(denom) < 1e-6:
            return a
        w1 = (tb - t) / denom
        w2 = (t - ta) / denom
        return tuple(a[j] * w1 + b[j] * w2 for j in range(3))

    a1 = lerp(p0, p1, t0, t1)
    a2 = lerp(p1, p2, t1, t2)
    a3 = lerp(p2, p3, t2, t3)
    b1 = lerp(a1, a2, t0, t2)
    b2 = lerp(a2, a3, t1, t3)
    c = lerp(b1, b2, t1, t2)
    return (c[0], c[1], max(0.0, min(1.0, c[2])))


def smooth(points, closed=False, step=1.0):
    """Centripetal Catmull-Rom spline with smooth pressure, resampled every `step` px.
    A point ending in pressure 0 on a closed shape is a sharp corner."""
    n = len(points)
    if n < 2:
        return list(points)
    dense = []
    alpha = 0.5
    for i in range(n if closed else n - 1):
        p1, p2 = points[i], points[(i + 1) % n]
        p0 = points[(i - 1) % n] if closed or i > 0 else (
            2 * p1[0] - p2[0], 2 * p1[1] - p2[1], p1[2])
        p3 = points[(i + 2) % n] if closed or i + 2 < n else (
            2 * p2[0] - p1[0], 2 * p2[1] - p1[1], p2[2])
        if closed and p1[2] == 0:
            p0 = (2 * p1[0] - p2[0], 2 * p1[1] - p2[1], p1[2])
        if closed and p2[2] == 0:
            p3 = (2 * p2[0] - p1[0], 2 * p2[1] - p1[1], p2[2])
        t0 = 0.0
        t1 = t0 + max(1e-3, math.dist(p0[:2], p1[:2]) ** alpha)
        t2 = t1 + max(1e-3, math.dist(p1[:2], p2[:2]) ** alpha)
        t3 = t2 + max(1e-3, math.dist(p2[:2], p3[:2]) ** alpha)
        count = max(6, int(math.dist(p1[:2], p2[:2]) / max(0.5, step * 0.5)))
        for k in range(count):
            t = t1 + (t2 - t1) * (k / count)
            dense.append(_catmull_point(p0, p1, p2, p3, t0, t1, t2, t3, t))
    dense.append(points[0] if closed else points[-1])
    if step <= 0 or len(dense) < 2:
        return dense
    # Arc-length resample at uniform `step` px intervals.
    dists = [0.0]
    for a, b in zip(dense, dense[1:]):
        dists.append(dists[-1] + math.dist(a[:2], b[:2]))
    total = dists[-1]
    if total < 1e-4:
        return [dense[0], dense[-1]]
    out = []
    pos = 0.0
    idx = 0
    while pos < total:
        while idx < len(dists) - 2 and dists[idx + 1] < pos:
            idx += 1
        d0, d1 = dists[idx], dists[idx + 1]
        u = (pos - d0) / (d1 - d0) if d1 > d0 else 0.0
        a, b = dense[idx], dense[idx + 1]
        out.append((a[0] + (b[0] - a[0]) * u,
                    a[1] + (b[1] - a[1]) * u,
                    a[2] + (b[2] - a[2]) * u))
        pos += step
    out.append(dense[-1])
    return out


def _taper_factor(s, taper_in, taper_out):
    """Smooth sine-eased taper envelope at stroke ends."""
    fade = 1.0
    if taper_in > 0 and s < taper_in:
        u = max(0.0, min(1.0, s / taper_in))
        fade *= math.sin(u * math.pi * 0.5) ** 1.15
    if taper_out > 0 and (1.0 - s) < taper_out:
        u = max(0.0, min(1.0, (1.0 - s) / taper_out))
        fade *= math.sin(u * math.pi * 0.5) ** 1.15
    return fade


def outline(samples, size, taper_in, taper_out):
    """One continuous closed contour following smooth pressure and needle-point tips."""
    if len(samples) < 2:
        p = skia.Path()
        if samples:
            p.addCircle(samples[0][0], samples[0][1], max(0.0, size * 0.5))
        return p
    length = [0.0]
    for a, b in zip(samples, samples[1:]):
        length.append(length[-1] + math.dist(a[:2], b[:2]))
    total = length[-1] or 1.0
    left, right, centers, radii = [], [], [], []
    for i, (x, y, pressure) in enumerate(samples):
        a, b = samples[max(i - 2, 0)], samples[min(i + 2, len(samples) - 1)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / d, dx / d
        s = length[i] / total
        fade = _taper_factor(s, taper_in, taper_out)
        half = max(0.0, size * max(0.0, pressure) * fade * 0.5)
        left.append((x + nx * half, y + ny * half))
        right.append((x - nx * half, y - ny * half))
        centers.append((x, y))
        radii.append(half)

    # Smooth width along the whole stroke to eliminate corners on pressure curves.
    if len(radii) >= 5:
        for _ in range(3):
            smoothed = [radii[0]]
            for i in range(1, len(radii) - 1):
                smoothed.append(0.25 * radii[i - 1] + 0.5 * radii[i] + 0.25 * radii[i + 1])
            smoothed.append(radii[-1])
            radii = smoothed
        left, right = [], []
        for i, (x, y) in enumerate(centers):
            a, b = samples[max(i - 2, 0)], samples[min(i + 2, len(samples) - 1)]
            dx, dy = b[0] - a[0], b[1] - a[1]
            d = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / d, dx / d
            h = radii[i]
            left.append((x + nx * h, y + ny * h))
            right.append((x - nx * h, y - ny * h))

    # Trim degenerate sub-pixel tails where anti-aliasing would speck into dots.
    min_r = 0.14 if (taper_in > 0 or taper_out > 0) else 0.0
    start_i = 0
    while start_i < len(radii) - 2 and radii[start_i] < min_r:
        start_i += 1
    end_i = len(radii) - 1
    while end_i > start_i + 1 and radii[end_i] < min_r:
        end_i -= 1

    path = skia.Path()
    path.setFillType(skia.PathFillType.kWinding)
    if start_i > 0:
        # Sharp needle tip at exact start point.
        path.moveTo(*centers[start_i - 1])
        for i in range(start_i, end_i + 1):
            path.lineTo(*left[i])
    else:
        path.moveTo(*left[start_i])
        for i in range(start_i + 1, end_i + 1):
            path.lineTo(*left[i])

    # End cap: sharp point if tapered thin, smooth arc if blunt.
    ex, ey = centers[end_i]
    er = radii[end_i]
    if end_i < len(radii) - 1 or er < 0.7:
        path.lineTo(*centers[min(end_i + 1, len(centers) - 1)])
    else:
        a_end = math.atan2(left[end_i][1] - ey, left[end_i][0] - ex)
        for k in range(1, 6):
            ang = a_end - math.pi * (k / 6.0)
            path.lineTo(ex + math.cos(ang) * er, ey + math.sin(ang) * er)

    for i in range(end_i, start_i - 1, -1):
        path.lineTo(*right[i])

    if start_i == 0 and radii[0] >= 0.7:
        sx, sy = centers[0]
        sr = radii[0]
        a_start = math.atan2(right[0][1] - sy, right[0][0] - sx)
        for k in range(1, 6):
            ang = a_start - math.pi * (k / 6.0)
            path.lineTo(sx + math.cos(ang) * sr, sy + math.sin(ang) * sr)
    path.close()
    return path


def shape_path(points):
    samples = smooth(points, closed=True)
    path = skia.Path()
    path.addPoly([skia.Point(x, y) for x, y, _ in samples], True)
    return path


def stroke(canvas, brush, points, opt, seed):
    size = float(opt.get("size", 8))
    alpha = float(opt.get("alpha", 1))
    ink = opt.get("color", "#1a1420")
    t_in, t_out = (float(v) for v in opt.get("taper", "0.28,0.38").split(","))
    stab = float(opt.get("stabilize", 0))
    samples = smooth(stabilize_points(points, stab), step=1.0)
    if brush == "ink":
        canvas.drawPath(outline(samples, size, t_in, t_out),
                        skia.Paint(AntiAlias=True, Color=color(ink, alpha)))
    elif brush == "marker":
        canvas.drawPath(outline(samples, size, 0, 0),
                        skia.Paint(AntiAlias=True, Color=color(ink, alpha * 0.55)))
    elif brush == "air":
        paint = skia.Paint(AntiAlias=True, Color=color(ink, alpha * 0.85))
        paint.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, size / 2.2))
        canvas.drawPath(outline(samples, size, t_in, t_out), paint)
    else:  # pencil: many thin, slightly shaken lines
        rng = random.Random(seed)
        paint = skia.Paint(AntiAlias=True, Color=color(ink, alpha * 0.45))
        for _ in range(5):
            shaken = [(x + rng.gauss(0, size * 0.13), y + rng.gauss(0, size * 0.13), p)
                      for x, y, p in samples]
            canvas.drawPath(outline(shaken, size * 0.28, t_in, t_out), paint)


def parse_points(tokens, need):
    points = []
    for t in tokens:
        v = [float(n) for n in t.split(",")]
        if len(v) not in (2, 3):
            raise CelError(f"point '{t}' must be x,y or x,y,pressure")
        points.append((v[0], v[1], v[2] if len(v) == 3 else 1.0))
    if len(points) < need:
        raise CelError(f"need at least {need} points")
    return points


def render(source):
    """Render drawing text to a skia.Image (3x supersampled and downscaled)."""
    from .brushes import PRESETS, apply_options, parse_brush_line
    from .engines import draw_stroke

    surface = None
    out_w = out_h = 0
    clip = None          # last fill: shade and light stay inside it
    layer_open = False
    registry = dict(PRESETS)
    for number, line in enumerate(source.splitlines(), 1):
        try:
            words = shlex.split(line)
            if not words or words[0].startswith("//"):
                continue
            cmd, rest = words[0], words[1:]
            opt = dict(w.split("=", 1) for w in rest if "=" in w)
            args = [w for w in rest if "=" not in w]
            if cmd == "brush":
                parse_brush_line(line, registry=registry, line_no=number)
                continue
            if cmd == "canvas":
                out_w, out_h = int(args[0]), int(args[1])
                surface = skia.Surface(out_w * RENDER_SCALE, out_h * RENDER_SCALE)
                canvas = surface.getCanvas()
                canvas.scale(RENDER_SCALE, RENDER_SCALE)
                canvas.clear(color(args[2] if len(args) > 2 else "#ffffff"))
                continue
            if surface is None:
                raise CelError("start with: canvas WIDTH HEIGHT #colour")
            if cmd == "layer":
                if layer_open:
                    canvas.restore()
                if opt.get("blend", "normal") not in BLENDS:
                    raise CelError(f"blend must be one of {' '.join(BLENDS)}")
                paint = skia.Paint(BlendMode=BLENDS[opt.get("blend", "normal")])
                paint.setAlphaf(float(opt.get("alpha", 1)))
                canvas.saveLayer(None, paint)
                layer_open, clip = True, None
                continue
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
                for idx, points in enumerate(sets):
                    draw_stroke(canvas, surface, spec, points, seed=number * 31 + idx)
                continue
            if cmd in BRUSHES:
                sets = [parse_points(args, 2)]
            elif cmd in registry:
                spec = apply_options(registry[cmd], opt)
                sets = [parse_points(args, 2)]
                if mirror is not None:
                    sets.append([(2 * mirror - x, y, p) for x, y, p in sets[0]])
                for idx, points in enumerate(sets):
                    draw_stroke(canvas, surface, spec, points, seed=number * 31 + idx)
                continue
            elif cmd in ("fill", "shade"):
                sets = [parse_points(args, 3)]
            else:
                raise CelError(f"unknown command '{cmd}'")
            if mirror is not None:
                sets.append([(2 * mirror - x, y, p) for x, y, p in sets[0]])
            if cmd in BRUSHES:
                for points in sets:
                    stroke(canvas, cmd, points, opt, seed=number)
                continue
            paths = [shape_path(points) for points in sets]
            paint = skia.Paint(AntiAlias=True, Color=color(opt.get("color", "#888888"),
                                                           float(opt.get("alpha", 1))))
            if "to" in opt:  # gradient from color (top) to 'to' (bottom)
                ys = [p[1] for points in sets for p in points]
                paint.setShader(skia.GradientShader.MakeLinear(
                    [(0, min(ys)), (0, max(ys))],
                    [color(opt.get("color", "#888888")), color(opt["to"])]))
            if "soft" in opt:
                paint.setMaskFilter(skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle,
                                                             float(opt["soft"])))
            if cmd == "shade":
                if clip is None:
                    raise CelError("shade needs a fill before it")
                canvas.save()
                canvas.clipPath(clip, doAntiAlias=True)
                for path in paths:
                    canvas.drawPath(path, paint)
                canvas.restore()
                continue
            clip = skia.Path()
            for path in paths:
                canvas.drawPath(path, paint)
                clip.addPath(path)
                if "line" in opt:
                    canvas.drawPath(path, skia.Paint(
                        AntiAlias=True, Color=color(opt["line"]), Style=skia.Paint.kStroke_Style,
                        StrokeWidth=float(opt.get("width", 4)), StrokeJoin=skia.Paint.kRound_Join))
        except CelError as error:
            raise CelError(f"line {number}: {error}") from None
        except (ValueError, IndexError, KeyError) as error:
            raise CelError(f"line {number}: bad or missing value ({error})") from None
    if surface is None:
        raise CelError("empty drawing")
    if layer_open:
        canvas.restore()
    big = surface.makeImageSnapshot()
    if RENDER_SCALE == 1:
        return big
    out_surface = skia.Surface(out_w, out_h)
    out_canvas = out_surface.getCanvas()
    sampling = skia.SamplingOptions(skia.CubicResampler.Mitchell())
    out_canvas.drawImageRect(
        big,
        skia.Rect.MakeWH(big.width(), big.height()),
        skia.Rect.MakeWH(out_w, out_h),
        sampling,
        skia.Paint(AntiAlias=True),
    )
    return out_surface.makeImageSnapshot()
