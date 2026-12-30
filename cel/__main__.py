# SPDX-License-Identifier: GPL-3.0-or-later
"""python -m cel draw FILE.cel OUT.png [--export-layers DIR] | layers FILE.cel | brushes"""
import os
import sys

import skia

from .brushes import list_brushes
from .draw import CelError, render
from .layers import list_layers


def main(argv):
    if len(argv) == 1 and argv[0] == "brushes":
        for line in list_brushes():
            print(line)
        return 0

    if len(argv) == 2 and argv[0] == "layers":
        try:
            with open(argv[1], encoding="utf-8") as handle:
                lines = list_layers(handle.read())
            for line in lines:
                print(line)
        except (CelError, OSError) as error:
            print(f"error: {error}")
            return 1
        return 0

    export_dir = None
    if len(argv) == 5 and argv[0] == "draw" and argv[3] == "--export-layers":
        export_dir = argv[4]
    elif len(argv) != 3 or argv[0] != "draw":
        print("use: python -m cel draw FILE.cel OUT.png [--export-layers DIR]")
        print("     python -m cel layers FILE.cel")
        print("     python -m cel brushes")
        return 2
    try:
        out_path = argv[2]
        parent = os.path.dirname(out_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(argv[1], encoding="utf-8") as handle:
            img = render(handle.read(), export_dir=export_dir)
        data = img.encodeToData(skia.EncodedImageFormat.kPNG, 100)
        if data is None:
            raise OSError("failed to encode PNG")
        with open(out_path, "wb") as out:
            out.write(bytes(data))
    except (CelError, OSError) as error:
        print(f"error: {error}")
        return 1
    print(f"ok: {argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))