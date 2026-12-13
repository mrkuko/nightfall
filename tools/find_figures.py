#!/usr/bin/env python3
"""Find the painted figures in a repainted reference: rows, per-row ground line, figure boxes, column pitch, and
dark eye candidates inside the fur.

usage: find_figures.py REF.png [--grid-width W --cell-w CW --grid-scale S --anchor-x AX] [--eyes]
  With the grid numbers (from pose_grid.py) it also predicts each column's anchor x and the sprite scale, assuming
  the image model rescaled the grid uniformly in x (check it against the boxes!)."""
import argparse
import collections
from PIL import Image

ap = argparse.ArgumentParser()
ap.add_argument('ref')
ap.add_argument('--grid-width', type=float); ap.add_argument('--cell-w', type=float)
ap.add_argument('--grid-scale', type=float); ap.add_argument('--anchor-x', type=float)
ap.add_argument('--cols', type=int, default=6)
ap.add_argument('--eyes', action='store_true')
a = ap.parse_args()
im = Image.open(a.ref).convert('RGB'); px = im.load(); W, H = im.size
bg = collections.Counter(px[x, y] for x in range(0, W, 7) for y in range(0, H, 7)).most_common(1)[0][0]
print('image %d x %d, background ~ #%02x%02x%02x' % (W, H, *bg))


def op(c, t=40):
    return abs(c[0] - bg[0]) + abs(c[1] - bg[1]) + abs(c[2] - bg[2]) > t


def segs(arr, mn=2, gap=6):
    out, s, last = [], None, None
    for i, v in enumerate(arr):
        if v >= mn:
            if s is None:
                s = i
            last = i
        elif s is not None and i - last > gap:
            out.append((s, last)); s = None
    if s is not None:
        out.append((s, last))
    return out


rows = segs([sum(op(px[x, y]) for x in range(W)) for y in range(H)])
k = sc = None
if a.grid_width:
    k = W / a.grid_width
    sc = a.grid_scale * k
    print('uniform x rescale %.4f -> %.3f reference px per sprite px' % (k, sc))
figs = []
for r, (y0, y1) in enumerate(rows):
    cs = segs([sum(op(px[x, y]) for y in range(y0, y1 + 1)) for x in range(W)], 1, 8)
    bottoms = []
    print('row %d: y %d-%d, %d figures' % (r, y0, y1, len(cs)))
    for (x0, x1) in cs:
        ys = [y for y in range(y0, y1 + 1) if any(op(px[x, y]) for x in range(x0, x1 + 1))]
        bottoms.append(ys[-1])
        figs.append((r, x0, x1, ys[0], ys[-1]))
        print('   x %4d-%4d (w %3d)  y %4d-%4d (h %3d)' % (x0, x1, x1 - x0 + 1, ys[0], ys[-1], ys[-1] - ys[0] + 1))
    print('   ground line (most common feet bottom): y = %d' % collections.Counter(bottoms).most_common(1)[0][0])
if k:
    print('predicted anchor x per column: ' + ', '.join('%.1f' % ((i * a.cell_w + a.anchor_x) * a.grid_scale * k)
                                                       for i in range(a.cols)))
    print('  = x0 + pitch * col with x0 = %.1f, pitch = %.1f' % (a.anchor_x * a.grid_scale * k, a.cell_w * a.grid_scale * k))
if a.eyes:
    print('eye candidates (reference px, centroids; dark spots surrounded by lit fur, count = size; body shadows also'
          ' show up) - only hints: the rig measures the eye itself (find_eye in fox())')
    for (r, x0, x1, y0, y1) in figs:
        cand = []
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                if sum(px[x, y]) < 90 and all(op(q, 24) and sum(q) > 150 for q in
                                              (px[min(W - 1, x + 8), y], px[max(0, x - 8), y],
                                               px[x, min(H - 1, y + 8)], px[x, max(0, y - 8)])):
                    cand.append((x, y))
        cl = []                      # [sum x, sum y, n] - report the CENTROID, not the first pixel found
        for (x, y) in cand:
            for c in cl:
                if abs(c[0] / c[2] - x) < 10 and abs(c[1] / c[2] - y) < 10:
                    c[0] += x; c[1] += y; c[2] += 1; break
            else:
                cl.append([x, y, 1])
        print('   figure x %d-%d: %s' % (x0, x1, [(round(c[0] / c[2]), round(c[1] / c[2]), c[2]) for c in cl if c[2] >= 3]))
