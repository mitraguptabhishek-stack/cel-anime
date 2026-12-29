# AGENTS.md

Cel is a headless, GPL-3.0-or-later anime animation program for AI agents.

## Scope & Rules
- Windows 10, 8 GB RAM target. No GUI, no 3D, no extra features.
- Stack: Python, `skia-python`, FFmpeg (external subprocess, never bundled).
- Determinism: identical input must produce identical frames.
- Keep files small and focused.
- Replies: max 5 lines; errors include line number and fix.
- Never commit keys, `.env`, photos, audio, personal media, or names.

## Planned Commands
- `cel check <scene>`
- `cel preview <scene> <frame>`
- `cel render <scene> <out.mp4>`

## Tests
Run `python -m unittest discover -s tests`.

## Drawing (works now)
`python -m cel draw scene.cel out.png` (tests: `python -m unittest discover -s tests`)

    canvas W H #bg
    ink|pencil|marker|air size= color= alpha= taper=in,out mirror=X  x,y[,pressure] ...
    fill color= to= line= width= soft= alpha= mirror=X  x,y ... (3+ points; x,y,0 = sharp)
    shade color= alpha= soft=  x,y ...   (clipped to the last fill)
    layer alpha= blend=normal|multiply|screen|add
Example: examples/brushes.cel
