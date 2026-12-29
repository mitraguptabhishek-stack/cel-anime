# Brush Engine Research Notes

Clean-room notes based on Krita's official documentation (`docs.krita.org`) and paintop module layout (`invent.kde.org/graphics/krita/plugins/paintops/`). No Krita brush images, tips, presets, or C++ source files are copied.

## 1. Pixel / Stamp Engine (`defaultpaintops` / `KisBrushOp`)
- **Idea:** Resample the stroke path by arc length and stamp a brush tip ("dab") at intervals of `spacing * size`.
- **Opacity vs. Flow (Wash mode):** `flow` sets each individual dab's alpha so overlapping dabs build up smoothly; `opacity` caps the entire stroke by compositing the stroke inside an offscreen layer (`saveLayer`) at `opacity`.
- **Hardness:** Controls the radial alpha falloff of the tip (`1.0` crisp edge, `0.0` soft gradient).
- **Scatter & Rotation:** Offset dabs perpendicular/radially from the path by a fraction of size; rotate tip by static angle, stroke tangent (`follow`), or random jitter.
- **Texture & Color Jitter:** Modulate dab alpha with a repeating procedural pattern tile (`tex_depth`), and perturb HSV per dab (`jitter_h`, `jitter_s`, `jitter_v`).
- **Pressure Curves:** Map stylus pressure `0..1` through a transfer curve (`linear`, `soft`, `hard`, `flat`, `s`, `pow:k`, or custom `x:y,...` LUT) independently for `size`, `opacity`, and `flow`.

## 2. Color Smudge Engine (`colorsmudge` / `KisColorSmudgeOp`)
- **Idea:** Sample existing canvas colors underneath the dab and blend them with the foreground color.
- **Smearing vs. Dulling:**
  - `smear`: keeps a carry color buffer from previous dabs and drags it forward (`smudge_rate` controls persistence).
  - `dull`: samples the canvas directly under the current dab before stamping, producing localized soft blending without long drag tails.
- **Color Rate:** Controls how much active foreground color mixes into the dab (`0.0` = pure blender, `1.0` = full paint injection).
- **Smudge Radius:** Controls the sampling footprint around the dab center (`smudge_radius * size`).
- **Cel implementation:** Snapshot the `skia.Surface` bytes deterministically per stroke via `readPixels` and sample the local average box for fast, repeatable CPU mixing within 8 GB RAM.

## 3. Bristle Engine (`hairy` / `KisHairyPaintOp`)
- **Idea:** Simulate a bundle of individual hairs/bristles instead of a single solid stamp.
- **Scale/Spread vs. Density:** `bristles` sets the hair count; `spread` scales how far apart the hairs sit across the stroke normal.
- **Shear:** Tilts the bristle cross-section relative to the stroke tangent, mimicking a flat or angled brush.
- **Ink Depletion & Soak:** `depletion` fades each hair along the stroke arc length as it runs dry; `soak` lets each bristle pick up canvas color along the path.
- **Cel implementation:** Compute parallel offset polylines with deterministic per-hair length/wobble seeded by line number, draw tapered anti-aliased paths via Skia.

## 4. Spray Engine (`spray` / `KisSprayOp`)
- **Idea:** Scatter discrete particles or tip copies inside the brush area around each dab.
- **Distribution:** `dist` selects radial falloff (`uniform`, `center` concentrated near the core, or `ring` biased toward the rim); `count` and `density` control particle population.
- **Per-particle Variation:** Independent deterministic jitter for position, scale, rotation, opacity, and HSV color.
- **Cel implementation:** Seed `random.Random` per stroke, emit Skia tip shapes per dab inside the wash layer so identical input yields identical pixels.

## License Note
Cel is licensed under **GPL-3.0-or-later**. All engines in `cel/brushes.py` and `cel/engines.py` are original Python implementations using `skia-python`.
