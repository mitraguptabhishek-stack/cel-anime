# SPDX-License-Identifier: GPL-3.0-or-later
"""python -m cel draw FILE.cel OUT.png"""
import os
import sys

import skia

from .draw import CelError, render


def main(argv):
    if len(argv) != 3 or argv[0] != "draw":
        print("use: python -m cel draw FILE.cel OUT.png")
        return 2
    try:
        out_path = argv[2]
        parent = os.path.dirname(out_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(argv[1], encoding="utf-8") as handle:
            img = render(handle.read())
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
