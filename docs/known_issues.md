# Known Issues (Stage 1)

- **CPU render speed:** Full 1200×840 demo renders in ~5–6s at 3× supersampling on CPU. Stage 2 layer caching will reduce redundant work for animation frames.
- **No dynamic supersampling yet:** `RENDER_SCALE = 3` is fixed globally rather than skipping supersampling for pure flat fills or draft previews.
- **Per-stroke texture masking:** `texture` multiplies the entire stroke's layer alpha via `kDstIn`, not individual dabs.
- **Static smudge snapshot:** `smudge` reads the stroke's initial bounding-box snapshot once per stroke, so self-overlapping zig-zags do not smear freshly laid dabs within the same stroke.
- **Spray engine:** Keeps discrete particles and uses `spacing` as configured; very high `count` values scale linearly in CPU time.
- **Planned features not yet built:** Layer groups, clipping masks, layer blur/glow, and animation caching are deferred to Stage 2.
