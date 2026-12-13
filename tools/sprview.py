#!/usr/bin/env python3
"""Contact sheet of a .spr's frames with their names (palette base colours, 8x).

usage: sprview.py SPR OUT.png [NAME_PREFIXES,comma,separated] [COLS]
  Needs ImageMagick (`magick`) for the labels; also leaves OUT.ppm."""
import subprocess
import sys

src, outp = sys.argv[1], sys.argv[2]
if outp.endswith('.png'):
    outp = outp[:-4]
names = sys.argv[3].split(',') if len(sys.argv) > 3 and sys.argv[3] else None
cols = int(sys.argv[4]) if len(sys.argv) > 4 else 4
pal, frames, cur, inpal = {}, {}, None, False
for line in open(src):
    l = line.rstrip('\n')
    if l.startswith('palette'):
        inpal = True; continue
    if inpal:
        if l.strip() == 'end':
            inpal = False; continue
        p = l.split()
        if len(p) >= 2 and len(p[1]) == 6:
            pal[p[0]] = p[1]
        continue
    if l.startswith('frame '):
        cur = l.split()[1]; frames[cur] = []; continue
    if l.startswith('|') and cur:
        frames[cur].append(l[1:]); continue
    if l.strip():
        cur = None
sel = [n for n in frames if names is None or any(n.startswith(x) for x in names)]
SC = 8
cw = max(max((len(r) for r in frames[n]), default=1) for n in sel) * SC + 16
ch = max(len(frames[n]) for n in sel) * SC + 30
rows = (len(sel) + cols - 1) // cols
W, H = cw * cols, ch * rows
img = bytearray([24, 28, 30] * W * H)
for i, n in enumerate(sel):
    ox, oy = (i % cols) * cw + 8, (i // cols) * ch + 24
    for y, r in enumerate(frames[n]):
        for x, k in enumerate(r):
            if k in pal:
                h = pal[k]; c = bytes((int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)))
                for dy in range(SC):
                    p = ((oy + y * SC + dy) * W + ox + x * SC) * 3
                    img[p:p + 3 * SC] = c * SC
open(outp + '.ppm', 'wb').write(b'P6 %d %d 255\n' % (W, H) + img)
args = ['magick', outp + '.ppm']
for i, n in enumerate(sel):
    args += ['-fill', 'white', '-pointsize', '18', '-annotate', '+%d+%d' % ((i % cols) * cw + 8, (i // cols) * ch + 18), n]
subprocess.run(args + [outp + '.png'], check=True)
print('wrote', outp + '.png')
