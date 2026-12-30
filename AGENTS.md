# AGENTS.md

Cel is a headless, GPL-3.0-or-later anime animation program for AI agents.

## Scope & Rules
- Windows 10, 8 GB RAM target. No GUI, no 3D, no extra features.
- Stack: Python, `skia-python`, FFmpeg (external subprocess, never bundled).
- Determinism: identical input produces identical pixels.
- Keep files small and focused.
- Replies: max 5 lines; errors include line number and fix.
- Never commit keys, `.env`, photos, audio, personal media, or names.

## CLI Commands
- `python -m cel draw FILE.cel OUT.png [--export-layers DIR]`
- `python -m cel layers FILE.cel`
- `python -m cel brushes`
- `python -m unittest discover -s tests`

## Colours
Any colour field (`color=`, `to=`, `line=`, `glow=`, `tint=`, `canvas` bg) accepts `#rrggbb` or a named colour:
`violet`, `indigo`, `blue`, `green`, `yellow`, `orange`, `red`, `black`, `white`, `grey`, `brown`, `cream`, `skin`, `skin_shadow`.

## Brushes
- Engines: `stamp`, `smudge`, `bristle`, `spray`
- Tips: `round`, `flat`, `chisel`, `star`, `grain`, `speck`
- Textures: `none`, `paper`, `grain`, `canvas`, `hatch`
- Smudge modes: `smear`, `dull` | Sample: `all`, `layer`
- Spray dist: `uniform`, `center`, `ring`
- Curves (`p_size=`, `p_opacity=`, `p_flow=`): `linear`, `soft`, `hard`, `flat`, `s`, `pow:K`, or `x:y,...`
- Define/derive: `brush NAME [from=BASE] key=val ...`
- Use: `use NAME [opt=val ...] x,y[,p] ...` (or call preset name directly)
- Options: `engine=`, `tip=`, `size=`, `spacing=`, `opacity=`, `alpha=`, `flow=`, `hardness=`, `scatter=`, `rot=`, `rotation=`, `rot_jitter=`, `texture=`, `tex=`, `tex_depth=`, `jitter_h=`, `jitter_s=`, `jitter_v=`, `p_size=`, `p_opacity=`, `p_flow=`, `taper=in,out`, `stabilize=`, `smudge_mode=`, `smudge_rate=`, `color_rate=`, `smudge_radius=`, `sample=`, `bristles=`, `spread=`, `shear=`, `depletion=`, `soak=`, `count=`, `density=`, `dist=`, `color=`, `mirror=X`
- Presets (12): `gpen`, `maru`, `pencil`, `charcoal`, `marker`, `airbrush`, `smear`, `blender`, `oil`, `drybrush`, `splatter`, `stars`
- Legacy stroke brushes: `ink`, `pencil`, `marker`, `air` (`size=`, `color=`, `alpha=`, `taper=in,out`, `stabilize=`, `mirror=X`)

## Shapes
- `canvas W H [colour]` (defaults to `#ffffff`)
- `fill [color= to= line= width= soft= alpha= mirror=X] x,y[,p] ...` (3+ points; `p=0` = sharp corner)
- `circle cx cy r [color= to= alpha= soft= line= width= mirror=X]`
- `ellipse cx cy rx ry [rot= color= to= alpha= soft= line= width= mirror=X]`
- `shade [color= to= alpha= soft= mirror=X] x,y[,p] ...` (clipped to last `fill`/`circle`/`ellipse` in layer)

## Layers & Groups
- `layer [NAME] [order=N] [hide=true|false] [visible=true|false] [opacity=0..1] [alpha=0..1] [blend=normal|multiply|screen|add|overlay] [clip=true|false] [blur=S] [glow=S[,colour[,a]]] [glow_color=] [glow_alpha=] [tint=colour[,a]] [tint_alpha=]`
- `group [NAME] [layer options...] ... end`
- `mask [NAME] ... end` (inside a layer; masks layer alpha)

## Example
```cel
canvas 400 300 cream
layer sky
fill color=indigo to=violet 0,0,0 400,0,0 400,300,0 0,300,0
stars size=36 color=yellow count=5 density=0.6 60,70 200,50 340,85
layer orb glow=18,blue,0.85
circle 200 160 64 color=blue to=indigo
layer shadow clip=true blend=multiply opacity=0.55
circle 224 180 72 color=indigo soft=10
layer rim clip=true blend=screen opacity=0.9
gpen size=8 color=white taper=0.3,0.4 148,185,0.3 154,132,1 196,104,0.8
```
