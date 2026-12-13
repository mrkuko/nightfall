#!/usr/bin/env python3
"""An empty, numbered pixel grid for an image model to paint a sprite sheet on (tools/ref/NAME_pixgrid.png).

usage: pixel_grid.py OUT.png [--cell 40x32] [--cols 5] [--rows 4] [--zoom 14]
  COLS x ROWS cells of CELL sprite pixels on the flat background #0c1012; every sprite pixel is a square with a thin
  line round it, every 5th line brighter, the column and row numbers on the top and left edge of every cell. Make the
  cells larger than the final sprite: the painting is shrunk to sprite size by the rig later. --zoom = image pixels
  per sprite pixel (keep the whole image around 3000 px wide)."""
import argparse
from PIL import Image, ImageDraw, ImageFont

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('--cell', default='40x32', help='cell size in sprite pixels, WxH')
ap.add_argument('--cols', type=int, default=5)
ap.add_argument('--rows', type=int, default=4)
ap.add_argument('--zoom', type=int, default=14, help='image pixels per sprite pixel')
a = ap.parse_args()
CW, CH = (int(v) for v in a.cell.split('x'))
Z = a.zoom
LAB = 22                    # the label strip above and left of a cell
GAP = 8                     # between the cells
font = None
for path in ('/usr/share/fonts/TTF/DejaVuSans.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
             'DejaVuSans.ttf'):
    try:
        font = ImageFont.truetype(path, 12)
        break
    except OSError:
        pass
if font is None:
    font = ImageFont.load_default()

PW, PH = LAB + CW * Z, LAB + CH * Z
W, H = GAP + a.cols * (PW + GAP), GAP + a.rows * (PH + GAP)
im = Image.new('RGB', (W, H), (40, 42, 44))
d = ImageDraw.Draw(im)
for r in range(a.rows):
    for c in range(a.cols):
        x0, y0 = GAP + c * (PW + GAP), GAP + r * (PH + GAP)
        gx, gy = x0 + LAB, y0 + LAB
        d.rectangle([x0, y0, x0 + PW - 1, y0 + PH - 1], fill=(14, 17, 19))
        d.rectangle([gx, gy, gx + CW * Z - 1, gy + CH * Z - 1], fill=(12, 16, 18))
        for X in range(CW + 1):
            d.line([(gx + X * Z, gy), (gx + X * Z, gy + CH * Z)], fill=(58, 66, 72) if X % 5 == 0 else (24, 30, 34))
        for Y in range(CH + 1):
            d.line([(gx, gy + Y * Z), (gx + CW * Z, gy + Y * Z)], fill=(58, 66, 72) if Y % 5 == 0 else (24, 30, 34))
        for X in range(0, CW, 5):
            d.text((gx + X * Z + 1, y0 + 4), str(X), fill=(200, 170, 90), font=font)
        for Y in range(0, CH, 5):
            d.text((x0 + 2, gy + Y * Z - 2), str(Y), fill=(200, 170, 90), font=font)
im.save(a.out)
print('%s: %d x %d cells of %d x %d sprite px, %d image px per sprite px, image %d x %d px'
      % (a.out, a.cols, a.rows, CW, CH, Z, W, H))
print('cell (col c, row r): the sprite grid starts at x = %d + c * %d + %d, y = %d + r * %d + %d'
      % (GAP, PW + GAP, LAB, GAP, PH + GAP, LAB))
