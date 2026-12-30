# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Abhishek Vilas
"""Four deterministic Skia brush engines: stamp, smudge, bristle, spray."""
import colorsys
import math
import random

import skia

from .draw import RENDER_SCALE, outline, resolve_hex, smooth, stabilize_points

_TEX_CACHE = {}


def eval_curve(spec, pressure):
    """Map pressure 0..1 through a named, power, or x:y LUT curve."""
    x = max(0.0, min(1.0, pressure))
    if spec == "linear":
        return x
    if spec == "flat":
        return 1.0
    if spec == "soft":
        return x ** 0.6
    if spec == "hard":
        return x ** 1.7
    if spec == "s":
        return x * x * (3.0 - 2.0 * x)
    if spec.startswith("pow:"):
        return x ** float(spec[4:])
    pts = [tuple(float(v) for v in pair.split(":")) for pair in spec.split(",")]
    if x <= pts[0][0]:
        return max(0.0, min(1.0, pts[0][1]))
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            t = (x - x0) / (x1 - x0)
            # Smoothstep ease between LUT knots to avoid width corners.
            t = t * t * (3.0 - 2.0 * t)
            return max(0.0, min(1.0, y0 + (y1 - y0) * t))
    return max(0.0, min(1.0, pts[-1][1]))


def _hex_rgb(text):
    h = resolve_hex(text).lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def jitter_color(hex_color, rng, jh, js, jv, alpha=1.0):
    """Apply deterministic HSV jitter to #rrggbb and return skia.Color."""
    r, g, b = (c / 255.0 for c in _hex_rgb(hex_color))
    if jh or js or jv:
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        if jh:
            h = (h + rng.uniform(-jh, jh) / 360.0) % 1.0
        if js:
            s = max(0.0, min(1.0, s + rng.uniform(-js, js)))
        if jv:
            v = max(0.0, min(1.0, v + rng.uniform(-jv, jv)))
        r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return skia.Color(round(r * 255), round(g * 255), round(b * 255),
                      round(255 * max(0.0, min(1.0, alpha))))


def _make_texture_shader(name, depth):
    """Generate a deterministic 64x64 alpha-mask shader for procedural paper/grain."""
    if name == "none" or depth <= 0:
        return None
    key = (name, round(depth, 3))
    if key in _TEX_CACHE:
        return _TEX_CACHE[key]
    size = 64
    surf = skia.Surface(size, size)
    c = surf.getCanvas()
    c.clear(skia.Color(255, 255, 255, 255))
    # Use deterministic seed per texture name (avoid Python's salted hash).
    seed = sum((i + 1) * ord(ch) for i, ch in enumerate(name))
    rng = random.Random(seed)
    p = skia.Paint(AntiAlias=False)
    if name in ("paper", "grain"):
        step = 2 if name == "paper" else 3
        for y in range(0, size, step):
            for x in range(0, size, step):
                v = 1.0 - depth * rng.random() * (0.65 if name == "paper" else 0.9)
                a = round(255 * max(0.1, min(1.0, v)))
                p.setColor(skia.Color(255, 255, 255, a))
                c.drawRect(skia.Rect.MakeXYWH(x, y, step, step), p)
    elif name == "canvas":
        for i in range(0, size, 4):
            a = round(255 * max(0.15, 1.0 - depth * 0.65))
            p.setColor(skia.Color(255, 255, 255, a))
            c.drawRect(skia.Rect.MakeXYWH(i, 0, 2, size), p)
            c.drawRect(skia.Rect.MakeXYWH(0, i, size, 2), p)
    elif name == "hatch":
        p.setColor(skia.Color(255, 255, 255, round(255 * max(0.1, 1.0 - depth * 0.8))))
        p.setStrokeWidth(1.5)
        for i in range(-size, size * 2, 6):
            c.drawLine(i, 0, i + size, size, p)
    img = surf.makeImageSnapshot()
    shader = img.makeShader(skia.TileMode.kRepeat, skia.TileMode.kRepeat)
    _TEX_CACHE[key] = shader
    return shader


def _resample_dabs(samples, base_size, spacing, taper_in, taper_out):
    """Walk spline by arc length, emitting (x, y, pressure, tangent_deg, s)."""
    dists = [0.0]
    for a, b in zip(samples, samples[1:]):
        dists.append(dists[-1] + math.dist(a[:2], b[:2]))
    total = dists[-1] or 1.0
    step = max(0.8, base_size * spacing)
    out = []
    pos = 0.0
    idx = 0
    while pos <= total:
        while idx < len(dists) - 2 and dists[idx + 1] < pos:
            idx += 1
        d0, d1 = dists[idx], dists[idx + 1]
        t = (pos - d0) / (d1 - d0) if d1 > d0 else 0.0
        a, b = samples[idx], samples[idx + 1] if idx + 1 < len(samples) else samples[idx]
        x = a[0] + (b[0] - a[0]) * t
        y = a[1] + (b[1] - a[1]) * t
        pr = a[2] + (b[2] - a[2]) * t
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        s = pos / total
        fade = 1.0
        if taper_in:
            fade *= min(1.0, s / taper_in) ** 0.7
        if taper_out:
            fade *= min(1.0, (1.0 - s) / taper_out) ** 0.7
        out.append((x, y, pr * fade, ang, s))
        pos += step
    return out


def _draw_tip(canvas, tip, radius, hardness, rgba, angle_deg, tex_shader=None):
    """Draw a single tip centered at origin."""
    r_val = max(0.35, radius)
    a_byte = skia.ColorGetA(rgba)
    cr, cg, cb = skia.ColorGetR(rgba), skia.ColorGetG(rgba), skia.ColorGetB(rgba)
    paint = skia.Paint(AntiAlias=True, Color=rgba)
    if hardness < 0.99 and tip in ("round", "grain", "speck"):
        inner = max(0.0, min(0.98, hardness))
        edge_col = skia.Color(cr, cg, cb, 0)
        paint.setShader(skia.GradientShader.MakeRadial(
            (0, 0), r_val, [rgba, rgba, edge_col], [0.0, inner, 1.0]))
    elif hardness < 0.99:
        paint.setMaskFilter(skia.MaskFilter.MakeBlur(
            skia.kNormal_BlurStyle, max(0.2, (1.0 - hardness) * r_val * 0.45)))

    canvas.save()
    if angle_deg:
        canvas.rotate(angle_deg)
    if tip == "round":
        canvas.drawCircle(0, 0, r_val, paint)
    elif tip == "flat":
        canvas.drawOval(skia.Rect.MakeLTRB(-r_val, -r_val * 0.35, r_val, r_val * 0.35), paint)
    elif tip == "chisel":
        canvas.drawRect(skia.Rect.MakeLTRB(-r_val, -r_val * 0.25, r_val, r_val * 0.25), paint)
    elif tip == "star":
        path = skia.Path()
        for i in range(8):
            ang = i * math.pi / 4.0
            rad = r_val if i % 2 == 0 else r_val * 0.32
            pt = (math.cos(ang) * rad, math.sin(ang) * rad)
            path.moveTo(*pt) if i == 0 else path.lineTo(*pt)
        path.close()
        canvas.drawPath(path, paint)
    elif tip == "grain":
        # Rough jagged polygon for pencil/charcoal character.
        path = skia.Path()
        n = 7
        for i in range(n):
            ang = i * 2 * math.pi / n
            rad = r_val * (0.68 + 0.32 * ((i * 37) % 5) / 4.0)
            pt = (math.cos(ang) * rad, math.sin(ang) * rad)
            path.moveTo(*pt) if i == 0 else path.lineTo(*pt)
        path.close()
        canvas.drawPath(path, paint)
    else:  # speck
        canvas.drawOval(skia.Rect.MakeLTRB(-r_val, -r_val * 0.72, r_val, r_val * 0.72), paint)
    canvas.restore()

    if tex_shader is not None and a_byte > 0:
        # Texture applied at layer level in engine for speed & seamless tiling.
        pass


def _resolve_angle(spec, tangent_deg, rng):
    if spec.rotation == "follow":
        ang = tangent_deg
    elif spec.rotation == "random":
        ang = rng.uniform(0.0, 360.0)
    else:
        ang = float(spec.rotation)
    if spec.rot_jitter:
        ang += rng.uniform(-spec.rot_jitter, spec.rot_jitter)
    return ang


def _apply_texture_mask(canvas, tex_shader):
    """Multiply the current layer's alpha by the procedural texture shader."""
    if tex_shader is None:
        return
    p = skia.Paint(BlendMode=skia.BlendMode.kDstIn)
    p.setShader(tex_shader)
    canvas.drawPaint(p)


def _stroke_bounds(samples, spec):
    """Tight bounding box in user coordinates for fast saveLayer and pixel reads."""
    xs = [p[0] for p in samples]
    ys = [p[1] for p in samples]
    pad = spec.size * (1.2 + spec.scatter * 2.0 + spec.spread * 0.5) + 12.0
    return skia.Rect.MakeLTRB(min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def _sample_surface_rgb(buf, bw, bh, ox, oy, cx, cy, rad, scale=RENDER_SCALE):
    """Average RGB in a small square around (cx, cy) from a cropped RGBA buffer."""
    sx, sy = cx * scale - ox, cy * scale - oy
    r_int = max(1, int(rad * scale))
    x0, x1 = max(0, int(sx) - r_int), min(bw, int(sx) + r_int + 1)
    y0, y1 = max(0, int(sy) - r_int), min(bh, int(sy) + r_int + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    step = max(1, max(x1 - x0, y1 - y0) // 6)
    tr = tg = tb = cnt = 0
    for y in range(y0, y1, step):
        row = y * bw * 4
        for x in range(x0, x1, step):
            off = row + x * 4
            if buf[off + 3] > 0:
                tr += buf[off]
                tg += buf[off + 1]
                tb += buf[off + 2]
                cnt += 1
    if cnt == 0:
        return None
    return (tr / cnt, tg / cnt, tb / cnt)


def _snapshot_rgba(surface, bounds=None, scale=RENDER_SCALE):
    """Read RGBA pixels only inside `bounds` (user coordinates) for speed & low RAM."""
    if surface is None:
        return None, 0, 0, 0, 0
    sw, sh = surface.width(), surface.height()
    if bounds is not None:
        x0 = max(0, int(bounds.left() * scale))
        y0 = max(0, int(bounds.top() * scale))
        x1 = min(sw, int(math.ceil(bounds.right() * scale)))
        y1 = min(sh, int(math.ceil(bounds.bottom() * scale)))
    else:
        x0, y0, x1, y1 = 0, 0, sw, sh
    bw, bh = max(1, x1 - x0), max(1, y1 - y0)
    info = skia.ImageInfo.Make(bw, bh, skia.ColorType.kRGBA_8888_ColorType,
                               skia.AlphaType.kUnpremul_AlphaType)
    buf = bytearray(bw * bh * 4)
    surface.readPixels(info, buf, bw * 4, x0, y0)
    return buf, bw, bh, x0, y0


def _stroke_stamp(canvas, spec, samples, dabs, rng, tex_shader):
    # Solid round ink brushes with no scatter/jitter render as ONE continuous outline.
    if (spec.tip == "round" and spec.hardness >= 0.9 and spec.scatter == 0
            and not (spec.jitter_h or spec.jitter_s or spec.jitter_v)):
        curved = [(x, y, eval_curve(spec.p_size, pr)) for x, y, pr in samples]
        alpha = spec.flow
        col = jitter_color(spec.color, rng, 0, 0, 0, alpha)
        path = outline(curved, spec.size, spec.taper_in, spec.taper_out)
        canvas.drawPath(path, skia.Paint(AntiAlias=True, Color=col))
        _apply_texture_mask(canvas, tex_shader)
        return
    for x, y, pr, ang_tan, _ in dabs:
        r = max(0.35, spec.size * eval_curve(spec.p_size, pr) * 0.5)
        alpha = spec.flow * eval_curve(spec.p_flow, pr) * eval_curve(spec.p_opacity, pr)
        if alpha <= 0.002:
            continue
        dx = rng.gauss(0, spec.scatter * spec.size) if spec.scatter else 0.0
        dy = rng.gauss(0, spec.scatter * spec.size) if spec.scatter else 0.0
        col = jitter_color(spec.color, rng, spec.jitter_h, spec.jitter_s, spec.jitter_v, alpha)
        ang = _resolve_angle(spec, ang_tan, rng)
        canvas.save()
        canvas.translate(x + dx, y + dy)
        _draw_tip(canvas, spec.tip, r, spec.hardness, col, ang)
        canvas.restore()
    _apply_texture_mask(canvas, tex_shader)


def _stroke_smudge(canvas, surface, spec, bounds, dabs, rng, tex_shader, under_surface=None, scale=RENDER_SCALE):
    src = surface if (spec.sample == "layer" or under_surface is None) else under_surface
    buf, bw, bh, ox, oy = _snapshot_rgba(src, bounds, scale=scale)
    fg = _hex_rgb(spec.color)
    carry = None
    for x, y, pr, ang_tan, _ in dabs:
        r = max(0.8, spec.size * eval_curve(spec.p_size, pr) * 0.5)
        sample_rad = max(2.0, spec.size * spec.smudge_radius * 0.5)
        under = _sample_surface_rgb(buf, bw, bh, ox, oy, x, y, sample_rad, scale=scale) if buf is not None else None
        if spec.smudge_mode == "smear":
            if under is not None:
                if carry is None:
                    carry = under
                else:
                    k = spec.smudge_rate
                    carry = tuple(carry[i] * k + under[i] * (1.0 - k) for i in range(3))
            base = carry if carry is not None else fg
        else:  # dull
            base = under if under is not None else fg
        cr = spec.color_rate
        mixed = tuple(round(base[i] * (1.0 - cr) + fg[i] * cr) for i in range(3))
        hex_mix = f"#{mixed[0]:02x}{mixed[1]:02x}{mixed[2]:02x}"
        alpha = spec.flow * eval_curve(spec.p_flow, pr) * eval_curve(spec.p_opacity, pr)
        col = jitter_color(hex_mix, rng, spec.jitter_h, spec.jitter_s, spec.jitter_v, alpha)
        ang = _resolve_angle(spec, ang_tan, rng)
        canvas.save()
        canvas.translate(x, y)
        _draw_tip(canvas, spec.tip, r, min(spec.hardness, 0.25), col, ang)
        canvas.restore()
    _apply_texture_mask(canvas, tex_shader)


def _stroke_bristle(canvas, surface, spec, bounds, samples, rng, tex_shader, scale=RENDER_SCALE):
    """Unified overlapping brush body with thin streaks only at edges and tail."""
    buf, bw, bh, ox, oy = _snapshot_rgba(surface, bounds, scale=scale) if spec.soak > 0 else (None, 0, 0, 0, 0)
    fg = _hex_rgb(spec.color)
    n = spec.bristles
    total_len = sum(math.dist(a[:2], b[:2]) for a, b in zip(samples, samples[1:])) or 1.0
    shear_rad = math.radians(spec.shear * 45.0)
    # Precompute smooth normals along the spline once.
    norms = []
    for i in range(len(samples)):
        a = samples[max(i - 2, 0)]
        b = samples[min(i + 2, len(samples) - 1)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        d = math.hypot(dx, dy) or 1.0
        tx, ty = dx / d, dy / d
        nx, ny = -ty, tx
        if shear_rad:
            nx, ny = (nx * math.cos(shear_rad) + tx * math.sin(shear_rad),
                      ny * math.cos(shear_rad) + ty * math.sin(shear_rad))
        norms.append((nx, ny))

    # Solid inner brush body so center reads as one unified stroke, not separate lines.
    core_pts = [(x, y, max(0.05, eval_curve(spec.p_size, pr) * (1.0 - spec.depletion * 0.55 * (i / max(1, len(samples) - 1)))))
                for i, (x, y, pr) in enumerate(samples)]
    core_limit = max(2, int(len(core_pts) * (1.0 - spec.depletion * 0.42)))
    core_col = jitter_color(f"#{fg[0]:02x}{fg[1]:02x}{fg[2]:02x}", rng, 0, 0, 0,
                            max(0.2, spec.flow * 0.88))
    canvas.drawPath(outline(core_pts[:core_limit], spec.size * 0.72 * spec.spread, 0.05, 0.35),
                    skia.Paint(AntiAlias=True, Color=core_col))

    for b_idx in range(n):
        frac = (b_idx / max(1, n - 1)) - 0.5 if n > 1 else 0.0
        edge = abs(frac) * 2.0  # 0 at center, 1 at outer rim
        offset_jitter = rng.uniform(-0.04, 0.04) * spec.size
        offset_base = frac * spec.size * spec.spread + offset_jitter
        # Center hairs overlap widely; outer hairs are thinner streaks.
        hair_thick = max(0.7, (spec.size / max(2, n)) * (2.3 - 1.35 * edge) * rng.uniform(0.85, 1.25))
        dry_limit = rng.uniform(1.0 - spec.depletion * (0.28 + 0.42 * edge), 1.0) if spec.depletion else 1.0
        drift_amp = rng.uniform(0.18, 0.9) * (0.4 + 0.6 * edge)
        drift_freq = rng.uniform(3.0, 7.0)
        phase = rng.uniform(0.0, 2.0 * math.pi)
        base_col = fg
        if buf is not None:
            s0 = _sample_surface_rgb(buf, bw, bh, ox, oy, samples[0][0], samples[0][1], spec.size * 0.35, scale=scale)
            if s0 is not None:
                base_col = tuple(round(fg[i] * (1.0 - spec.soak) + s0[i] * spec.soak) for i in range(3))
        hex_col = f"#{base_col[0]:02x}{base_col[1]:02x}{base_col[2]:02x}"
        acc = 0.0
        hair_pts = []
        for i, (x, y, pr) in enumerate(samples):
            if i > 0:
                acc += math.dist(samples[i - 1][:2], (x, y))
            s = acc / total_len
            if s > dry_limit:
                break
            nx, ny = norms[i]
            p_env = eval_curve(spec.p_size, pr)
            drift = drift_amp * math.sin(s * drift_freq + phase)
            off = offset_base * (0.78 + 0.22 * p_env) + drift
            taper_dry = (1.0 - spec.depletion * 0.55 * (s / dry_limit)) if spec.depletion else 1.0
            hair_pts.append((x + nx * off, y + ny * off, max(0.05, p_env * taper_dry)))
        if len(hair_pts) < 2:
            continue
        alpha = max(0.2, spec.flow * rng.uniform(0.75, 1.0))
        col = jitter_color(hex_col, rng, spec.jitter_h, spec.jitter_s, spec.jitter_v, alpha)
        t_in = 0.05
        t_out = 0.16 + 0.26 * spec.depletion
        path = outline(hair_pts, hair_thick, t_in, t_out)
        canvas.drawPath(path, skia.Paint(AntiAlias=True, Color=col))
    _apply_texture_mask(canvas, tex_shader)


def _stroke_spray(canvas, spec, dabs, rng, tex_shader):
    for x, y, pr, ang_tan, _ in dabs:
        radius = max(1.0, spec.size * eval_curve(spec.p_size, pr) * 0.5)
        n = max(1, int(round(spec.count * (0.4 + 0.6 * spec.density))))
        for _ in range(n):
            theta = rng.uniform(0.0, 2.0 * math.pi)
            if spec.dist == "center":
                rad = radius * (rng.random() ** 1.8)
            elif spec.dist == "ring":
                rad = radius * (0.55 + 0.45 * rng.random())
            else:  # uniform area
                rad = radius * math.sqrt(rng.random())
            px = x + math.cos(theta) * rad
            py = y + math.sin(theta) * rad
            p_size = max(0.8, radius * rng.uniform(0.08, 0.28))
            alpha = spec.flow * rng.uniform(0.45, 1.0) * eval_curve(spec.p_flow, pr)
            col = jitter_color(spec.color, rng, spec.jitter_h, spec.jitter_s, spec.jitter_v, alpha)
            ang = _resolve_angle(spec, ang_tan, rng)
            canvas.save()
            canvas.translate(px, py)
            _draw_tip(canvas, spec.tip, p_size, spec.hardness, col, ang)
            canvas.restore()
    _apply_texture_mask(canvas, tex_shader)


def draw_stroke(canvas, surface, spec, points, seed, under_surface=None, scale=RENDER_SCALE):
    """Render one stroke using any of the 4 engines, deterministically."""
    rng = random.Random(seed)
    pts = stabilize_points(points, spec.stabilize)
    samples = smooth(pts, step=1.0)
    bounds = _stroke_bounds(samples, spec)
    tex_shader = _make_texture_shader(spec.texture, spec.tex_depth)
    layer_paint = skia.Paint()
    layer_paint.setAlphaf(max(0.0, min(1.0, spec.opacity)))
    canvas.saveLayer(bounds, layer_paint)
    try:
        if spec.engine == "stamp":
            sp = min(spec.spacing, 0.08)
            dabs = _resample_dabs(samples, spec.size, sp, spec.taper_in, spec.taper_out)
            _stroke_stamp(canvas, spec, samples, dabs, rng, tex_shader)
        elif spec.engine == "smudge":
            sp = min(spec.spacing, 0.06)
            dabs = _resample_dabs(samples, spec.size, sp, spec.taper_in, spec.taper_out)
            _stroke_smudge(canvas, surface, spec, bounds, dabs, rng, tex_shader, under_surface, scale=scale)
        elif spec.engine == "bristle":
            _stroke_bristle(canvas, surface, spec, bounds, samples, rng, tex_shader, scale=scale)
        else:  # spray
            dabs = _resample_dabs(samples, spec.size, spec.spacing, spec.taper_in, spec.taper_out)
            _stroke_spray(canvas, spec, dabs, rng, tex_shader)
    finally:
        canvas.restore()
