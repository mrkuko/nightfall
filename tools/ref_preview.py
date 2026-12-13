#!/usr/bin/env python3
"""Pixelize the painted figures straight to sprite scale (the same sampling the rig uses) to judge the result and
to measure parts.

usage: ref_preview.py REF.png OUT.png --scale S --x0 X0 --pitch P --grounds Y0,Y1 [--cols 6] [--frame 46x28]
                  [--anchor 23,26] [--cell I --zoom 22]
  Column i of row r is anchored at (x0 + pitch * i, ground[r]). Without --cell: all cells side by side.
  With --cell I: that one cell big, with a sprite-px coordinate grid (labels every 5 px) for measuring legs,
  hips, the belly line, tail / head regions and the eye."""
import argparse
from PIL import Image, ImageDraw

ap = argparse.ArgumentParser()
ap.add_argument('ref'); ap.add_argument('out')
ap.add_argument('--scale', type=float, required=True); ap.add_argument('--x0', type=float, required=True)
ap.add_argument('--pitch', type=float, required=True); ap.add_argument('--grounds', required=True)
ap.add_argument('--cols', type=int, default=6); ap.add_argument('--frame', default='46x28')
ap.add_argument('--anchor', default='23,26'); ap.add_argument('--cell', type=int)
ap.add_argument('--zoom', type=int, default=22); ap.add_argument('--thresh', type=int, default=24)
a = ap.parse_args()
im = Image.open(a.ref).convert('RGB'); px = im.load(); W, H = im.size
FW, FH = (int(v) for v in a.frame.split('x')); AX, AY = (int(v) for v in a.anchor.split(','))
grounds = [float(v) for v in a.grounds.split(',')]
bg = (12, 16, 18)


def op(c):
    return abs(c[0] - bg[0]) + abs(c[1] - bg[1]) + abs(c[2] - bg[2]) > a.thresh


def frame(i):
    ax, gy = a.x0 + a.pitch * (i % a.cols), grounds[i // a.cols]
    fr = Image.new('RGB', (FW, FH), bg); fp = fr.load()
    for Y in range(FH):
        for X in range(FW):
            cx, cy = ax + (X + 0.5 - AX) * a.scale, gy + (Y - AY) * a.scale
            got = []
            for dx in (-0.3, -0.1, 0.1, 0.3):
                for dy in (-0.3, -0.1, 0.1, 0.3):
                    rx, ry = int(cx + dx * a.scale), int(cy + dy * a.scale)
                    if 0 <= rx < W and 0 <= ry < H and op(px[rx, ry]):
                        got.append(px[rx, ry])
            if len(got) >= 6:
                got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2]); fp[X, Y] = got[len(got) // 2]
    return fr


if a.cell is None:
    n = a.cols * len(grounds)
    out = Image.new('RGB', (a.cols * (FW * 6 + 10), len(grounds) * (FH * 6 + 10)), (30, 34, 38))
    for i in range(n):
        out.paste(frame(i).resize((FW * 6, FH * 6), Image.NEAREST), ((i % a.cols) * (FW * 6 + 10), (i // a.cols) * (FH * 6 + 10)))
    out.save(a.out)
else:
    Z = a.zoom
    fr = frame(a.cell).resize((FW * Z, FH * Z), Image.NEAREST); d = ImageDraw.Draw(fr)
    for X in range(FW):
        d.line([(X * Z, 0), (X * Z, FH * Z)], fill=(40, 50, 60) if X % 5 else (90, 110, 130))
    for Y in range(FH):
        d.line([(0, Y * Z), (FW * Z, Y * Z)], fill=(40, 50, 60) if Y % 5 else (90, 110, 130))
    for X in range(0, FW, 5):
        d.text((X * Z + 2, 2), str(X), fill=(200, 200, 90))
    for Y in range(0, FH, 5):
        d.text((2, Y * Z + 2), str(Y), fill=(200, 200, 90))
    fr.save(a.out)
print('wrote', a.out)
