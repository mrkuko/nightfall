#!/usr/bin/env python3
"""Pose grid for repainting: the chosen frames of a .spr on a flat dark background, anchors aligned.

usage: pose_grid.py SPR OUT.png POSES [--scale 6] [--cols 6]
  POSES = comma list of frame names in reading order (pick ~12 distinct poses, no blinks / near-duplicates)
Prints the cell geometry (needed later to predict where the painted figures are)."""
import argparse
from PIL import Image

ap = argparse.ArgumentParser()
ap.add_argument('spr'); ap.add_argument('out'); ap.add_argument('poses')
ap.add_argument('--scale', type=int, default=6); ap.add_argument('--cols', type=int, default=6)
ap.add_argument('--margin', type=int, default=4)
a = ap.parse_args()
order = a.poses.split(',')
pal, frames, anchors, cur, inpal = {}, {}, {}, None, False
default_anchor = (0, 0)
for line in open(a.spr):
    l = line.rstrip('\n')
    if l.startswith('anchor '):
        default_anchor = tuple(int(v) for v in l.split()[1:3]); continue
    if l.startswith('palette'):
        inpal = True; continue
    if inpal:
        if l.strip() == 'end':
            inpal = False; continue
        p = l.split()
        if len(p) >= 2 and len(p[1]) == 6:
            pal[p[0]] = tuple(int(p[1][i:i + 2], 16) for i in (0, 2, 4))
        continue
    if l.startswith('frame '):
        p = l.split(); cur = p[1]; frames[cur] = []
        anchors[cur] = (int(p[3]), int(p[4])) if len(p) >= 5 and p[2] == 'at' else default_anchor
        continue
    if l.startswith('|') and cur:
        frames[cur].append(l[1:]); continue
    if l.strip():
        cur = None
missing = [n for n in order if n not in frames]
if missing:
    raise SystemExit('no such frames: %s (have: %s)' % (', '.join(missing), ' '.join(frames)))
left = max(anchors[n][0] for n in order); up = max(anchors[n][1] for n in order)
right = max(max(len(r) for r in frames[n]) - anchors[n][0] for n in order)
down = max(len(frames[n]) - anchors[n][1] for n in order)
M, S = a.margin, a.scale
cw, ch = left + right + 2 * M, up + down + 2 * M
rows = (len(order) + a.cols - 1) // a.cols
BG = (12, 16, 18)
im = Image.new('RGB', (cw * a.cols * S, ch * rows * S), BG)
px = im.load()
for i, n in enumerate(order):
    cx, cy = (i % a.cols) * cw + M + left, (i // a.cols) * ch + M + up
    ax, ay = anchors[n]
    for y, r in enumerate(frames[n]):
        for x, k in enumerate(r):
            if k not in pal:
                continue
            X, Y = (cx - ax + x) * S, (cy - ay + y) * S
            for dy in range(S):
                for dx in range(S):
                    px[X + dx, Y + dy] = pal[k]
im.save(a.out)
print('grid %s: %d x %d cells of %d x %d sprite px, scale %d, anchor at (%d, %d) in a cell, image %d x %d'
      % (a.out, a.cols, rows, cw, ch, S, M + left, M + up, im.size[0], im.size[1]))
print('anchor of cell i in the grid image: x = (i %% cols * %d + %d) * %d, y = (i // cols * %d + %d) * %d'
      % (cw, M + left, S, ch, M + up, S))
