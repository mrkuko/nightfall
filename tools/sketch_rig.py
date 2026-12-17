#!/usr/bin/env python3
"""sketch_rig.py — an OPTIONAL helper for sketching creature poses into the .spr format.

The NIGHTFALL runtime is pure C and does not need this script. It only serves for quickly
drafting basic shapes (body, head, ears, paws as ellipses/capsules with automatic
shading from the upper right and depth through palette keys).
The result is saved as .spr and can be refined by hand afterwards.

Usage:
    python3 tools/sketch_rig.py rabbit > assets/creatures/rabbit.spr
    python3 tools/sketch_rig.py --all assets/creatures     # all creatures
    python3 tools/sketch_rig.py --list

WARNING: --all overwrites the .spr files. If you have edited them by hand, generate only
a single creature into another file and carry the changes over manually.

Diely:
    E(cx, cy, rx, ry, ang, keys, fuzz)     elipsa
    C(x0, y0, x1, y1, r0, r1, keys, fuzz)  capsule (limb, ear, tail)
    P(x, y, key)                           jeden pixel (oko, nos, odlesk)
    keys = 'lmd' -> palette keys for the (light, middle, dark) part of the piece
    fuzz = 0..1 -> randomly ragged edge (fur, tail, spines)
Depth is set by the palette: e.g. the keys of the far limbs have z-2.
"""
import math
import os
import sys


# --------------------------------------------------------------------------
# primitives
# --------------------------------------------------------------------------

def h2(x, y, s=0):
    v = (x * 374761393 + y * 668265263 + s * 2246822519) & 0xFFFFFFFF
    v = ((v ^ (v >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((v ^ (v >> 16)) & 0xFFFF) / 65535.0


class E:
    def __init__(s, cx, cy, rx, ry, ang=0.0, keys='bad', fuzz=0.0):
        s.cx, s.cy, s.rx, s.ry, s.ang, s.keys, s.fuzz = cx, cy, rx, ry, ang, keys, fuzz

    def inside(s, x, y):
        dx, dy = x - s.cx, y - s.cy
        c, n = math.cos(-s.ang), math.sin(-s.ang)
        u, v = dx * c - dy * n, dx * n + dy * c
        return (u / s.rx) ** 2 + (v / s.ry) ** 2 <= 1.0


class C:
    def __init__(s, x0, y0, x1, y1, r0, r1=None, keys='bad', fuzz=0.0):
        s.x0, s.y0, s.x1, s.y1 = x0, y0, x1, y1
        s.r0, s.r1 = r0, (r0 if r1 is None else r1)
        s.keys, s.fuzz = keys, fuzz

    def inside(s, x, y):
        vx, vy = s.x1 - s.x0, s.y1 - s.y0
        vv = vx * vx + vy * vy
        t = 0.0 if vv == 0 else max(0.0, min(1.0, ((x - s.x0) * vx + (y - s.y0) * vy) / vv))
        px, py = s.x0 + vx * t, s.y0 + vy * t
        r = s.r0 + (s.r1 - s.r0) * t
        return (x - px) ** 2 + (y - py) ** 2 <= r * r + 0.15


class P:
    def __init__(s, x, y, key):
        s.x, s.y, s.key = x, y, key


class Clear:
    """Clears the pixels in an ellipse (e.g. the gap between the legs)."""
    def __init__(s, cx, cy, rx, ry):
        s.e = E(cx, cy, rx, ry)


def chain(points, radii, keys, fuzz=0.0):
    """A smooth "tube" along points (tails): interpolated circles with a ~0.7 px step,
    drawn as a single piece so that the individual links are not visible."""
    circles = []
    for i in range(len(points) - 1):
        (x0, y0), (x1, y1) = points[i], points[i + 1]
        r0, r1 = radii[i], radii[i + 1]
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 0.7))
        for k in range(n):
            t = k / n
            circles.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, r0 + (r1 - r0) * t))
    circles.append((points[-1][0], points[-1][1], radii[-1]))
    return [Union(circles, keys, fuzz)]


class Merge:
    """Several shapes drawn as one piece (one outline, no seams where they overlap)."""
    def __init__(s, shapes, keys, fuzz=0.0):
        s.shapes, s.keys, s.fuzz = shapes, keys, fuzz

    def inside(s, x, y):
        return any(p.inside(x, y) for p in s.shapes)


class Poly:
    """A closed outline through control points, smoothed (Catmull-Rom) — organic silhouettes in one piece."""
    def __init__(s, pts, keys='bad', fuzz=0.0, steps=6):
        s.keys, s.fuzz = keys, fuzz
        n = len(pts)
        out = []
        for i in range(n):
            p0, p1, p2, p3 = pts[(i - 1) % n], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
            for k in range(steps):
                t = k / steps
                t2, t3 = t * t, t * t * t
                out.append(tuple(0.5 * (2 * p1[j] + (-p0[j] + p2[j]) * t + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t2
                                        + (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t3) for j in (0, 1)))
        s.pts = out
        s.x0, s.x1 = min(p[0] for p in out), max(p[0] for p in out)
        s.y0, s.y1 = min(p[1] for p in out), max(p[1] for p in out)

    def inside(s, x, y):
        if x < s.x0 or x > s.x1 or y < s.y0 or y > s.y1:
            return False
        c = False
        pts = s.pts
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                c = not c
            j = i
        return c


class Inter:
    """Pixels inside both shapes (shading regions clipped to the body)."""
    def __init__(s, a, b, keys='bad', fuzz=0.0):
        s.a, s.b, s.keys, s.fuzz = a, b, keys, fuzz

    def inside(s, x, y):
        return s.a.inside(x, y) and s.b.inside(x, y)


class Diff:
    """Pixels inside a but not inside b."""
    def __init__(s, a, b, keys='bad', fuzz=0.0):
        s.a, s.b, s.keys, s.fuzz = a, b, keys, fuzz

    def inside(s, x, y):
        return s.a.inside(x, y) and not s.b.inside(x, y)


class Shift:
    """A shape moved by (dx, dy): Diff(A, Shift(A, 0, 3)) = the 3 px band along A's upper edge."""
    def __init__(s, a, dx, dy):
        s.a, s.dx, s.dy = a, dx, dy

    def inside(s, x, y):
        return s.a.inside(x - s.dx, y - s.dy)


class Union:
    def __init__(s, circles, keys, fuzz):
        s.circles, s.keys, s.fuzz = circles, keys, fuzz

    def inside(s, x, y):
        return any((x - cx) ** 2 + (y - cy) ** 2 <= r * r for cx, cy, r in s.circles)


def render(parts, w, h, rot=0.0, pivot=(0, 0), seed=1, owner=None):
    """owner: an optional h x w list of lists, filled with the index of the part that drew each pixel."""
    grid = [['.'] * w for _ in range(h)]
    cr, sr = math.cos(-rot), math.sin(-rot)
    px0, py0 = pivot

    def to_local(x, y):
        dx, dy = x - px0, y - py0
        return px0 + dx * cr - dy * sr, py0 + dx * sr + dy * cr

    for pi, part in enumerate(parts):
        if isinstance(part, P):
            dx, dy = part.x - px0, part.y - py0
            c2, s2 = math.cos(rot), math.sin(rot)
            x, y = round(px0 + dx * c2 - dy * s2), round(py0 + dx * s2 + dy * c2)
            if 0 <= x < w and 0 <= y < h:
                grid[y][x] = part.key
                if owner is not None:
                    owner[y][x] = pi
            continue
        if isinstance(part, Clear):
            for y in range(h):
                for x in range(w):
                    if part.e.inside(*to_local(x + 0.5, y + 0.5)):
                        grid[y][x] = '.'
                        if owner is not None:
                            owner[y][x] = None
            continue
        mask = [[part.inside(*to_local(x + 0.5, y + 0.5)) for x in range(w)] for y in range(h)]
        if part.fuzz > 0:
            edge = [[mask[y][x] and any(
                not (0 <= y + dy < h and 0 <= x + dx < w and mask[y + dy][x + dx])
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))) for x in range(w)] for y in range(h)]
            for y in range(h):
                for x in range(w):
                    if edge[y][x] and h2(x, y, seed + pi) < part.fuzz * 0.6:
                        mask[y][x] = False
        lk, mk, dk = part.keys[0], part.keys[1], part.keys[2]
        for y in range(h):
            for x in range(w):
                if not mask[y][x]:
                    continue
                up = y > 0 and mask[y - 1][x]
                right = x < w - 1 and mask[y][x + 1]
                down = y < h - 1 and mask[y + 1][x]
                left = x > 0 and mask[y][x - 1]
                upright = y > 0 and x < w - 1 and mask[y - 1][x + 1]
                if not up or (not right and not upright):
                    k = lk
                elif not down or not left:
                    k = dk
                else:
                    k = mk
                grid[y][x] = k
                if owner is not None:
                    owner[y][x] = pi
    return grid


def emit_frame(out, name, parts, w, h, at=None, rot=0.0, pivot=None):
    grid = render(parts, w, h, rot, pivot or (w / 2, h / 2))
    out.append('frame %s%s' % (name, (' at %d %d' % at) if at else ''))
    for r in grid:
        out.append('|' + ''.join(r).rstrip('.').ljust(1, '.'))
    out.append('')


def legs_walk(phase, hip_x, hip_y, ground, length, swing=0.38, lift=1.2):
    """Foot position while walking: phase 0..2π, returns the foot's (x, y)."""
    a = math.sin(phase) * swing
    fx = hip_x + math.sin(a) * length
    fy = min(ground, hip_y + math.cos(a) * length)
    if math.cos(phase) > 0.2:          # the leg is swinging forward -> lifted
        fy -= lift * math.cos(phase)
    return fx, fy


# ==========================================================================
# RABBIT
# ==========================================================================
def rabbit(out):
    """Wild rabbit coloured straight from the painted reference tools/ref/rabbit_ref.png (painted over the empty pixel
    grid tools/ref/rabbit_pixgrid.png: 5 x 4 poses), like the bear and the roe deer: every sprite pixel is the median
    of 4 x 4 samples of the painting, every pose a painted one - the hop (4 frames) and the fast run (4) too; the
    variants only move a head, the ears, the paws or a foot by whole pixels. The eye is one dark pixel on the painted
    eye (shut in the binky, while washing and scratching), the nose a pink pixel on the tip of the muzzle. The clips and
    the creature profile are the ones the old shape-built rabbit had (its behaviour does not change)."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'rabbit_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 8.0                                  # reference px per sprite px: sitting it is 20 px long
    FW, FH, OX, OY = 34, 29, 18, 27           # frame size and anchor (the bottom row of the feet)
    MIN = 5                                   # samples of 16 on the rabbit for a pixel (the thin ears need few)
    CELLS = ['sit', 'sniff', 'up', 'look', 'freeze',
             'hop0', 'hop1', 'hop2', 'hop3', 'graze',
             'run0', 'run1', 'run2', 'run3', 'rest',
             'wash', 'scratch', 'thump', 'binky', 'dig']
    # the feet's bottom in every cell (the painting does not keep one line per row); the airborne ones take their row's
    GROUND = dict(sit=223, sniff=222, up=230, look=223, freeze=217, hop0=472, hop1=473, hop2=473, hop3=474, graze=468,
                  run0=694, run1=692, run2=694, run3=694, rest=683, wash=966, scratch=966, thump=969, binky=967,
                  dig=966)
    # the painted eyes (reference px, the middle of the dark almond); 'look' faces the viewer (both eyes and the nose
    # painted, left as they are); shut in 'wash', 'scratch' and 'binky'
    EYE = dict(sit=(213.5, 120.0), sniff=(540.0, 125.0), up=(805.0, 77.0), freeze=(1476.0, 184.0),
               hop0=(218.0, 391.0), hop1=(550.0, 366.0), hop2=(860.0, 355.5), hop3=(1168.5, 398.5),
               graze=(1463.5, 441.0), run0=(222.0, 620.0), run1=(540.5, 623.5), run2=(859.0, 619.5),
               run3=(1172.5, 623.5), rest=(1476.5, 650.0), thump=(807.0, 853.0), dig=(1449.5, 929.0))

    def cell_xy(cell):
        i = CELLS.index(cell)
        return 163.1 + 310.4 * (i % 5), GROUND[cell] + 0.5

    EYES = {c: ((x - cell_xy(c)[0]) / SP, (y - cell_xy(c)[1]) / SP) for c, (x, y) in EYE.items()}
    BAND = ((0, 270), (270, 520), (520, 740), (740, 1011))    # the painting's rows: a tall frame must not reach the next

    def opaque(c):
        return abs(c[0] - 11) + abs(c[1] - 15) + abs(c[2] - 18) > 24

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the rabbit: 4 x 4 samples
        over one sprite pixel, at least MIN of them on the rabbit, their median colour"""
        ax, gy = cell_xy(cell)
        y0, y1 = BAND[CELLS.index(cell) // 5]
        cx, cy = ax + u * SP, gy + v * SP
        got = []
        for dx in (-0.3, -0.1, 0.1, 0.3):
            for dy in (-0.3, -0.1, 0.1, 0.3):
                rx, ry = int(cx + dx * SP), int(cy + dy * SP)
                if 0 <= rx < RW and y0 <= ry < min(y1, RH) and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < MIN:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    def shift(dx, dy):
        """the inverse of moving a region by whole sprite pixels (dy < 0 = up)"""
        return lambda u, v: (u - dx, v - dy)

    ident = lambda u, v: (u, v)

    def build(cell, layers=(), eye=True):
        """layers: (cls, region, inverse transform) from the top down; the region is tested where the pixel is
        drawn (a moved head leaves no gap behind). The rest of the cell is 'body'. eye: open (False = closed)."""
        g = [[None] * FW for _ in range(FH)]
        src = [[None] * FW for _ in range(FH)]      # where in the cell each pixel took its colour from
        for Y in range(FH):
            for X in range(FW):
                u = X + 0.5 - OX
                v = Y + 0.5 - (OY + 1)
                for cls, region, inv in list(layers) + [('body', lambda a, b: True, ident)]:
                    if not region(u, v):
                        continue
                    su, sv = inv(u, v)
                    c = sample(cell, su, sv)
                    if c:
                        g[Y][X] = (cls, c)
                        src[Y][X] = (su, sv)
                    break
        # lone pixels (a stray hair) go
        for Y in range(FH):
            for X in range(FW):
                if g[Y][X] and not any(0 <= X + i < FW and 0 <= Y + j < FH and g[Y + j][X + i]
                                       for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                    g[Y][X] = None
                    src[Y][X] = None
        if cell in EYES:
            # the eye: ONE dark pixel, the one that sampled the painted eye's centre; the rest of the big painted eye
            # becomes fur (no dark blob, no glint); closed = all fur
            ex_, ey_ = EYES[cell]
            best, bd = None, 0.7 ** 2
            for Y in range(FH):
                for X in range(FW):
                    if src[Y][X]:
                        d = (src[Y][X][0] - ex_) ** 2 + (src[Y][X][1] - ey_) ** 2
                        if d < bd:
                            best, bd = (X, Y), d
            if best:
                X, Y = best
                g[Y][X] = ('pupil', None) if eye else ('lid', None)
                # the pink nose: the tip of the muzzle, the frontmost pixel near the eye
                tip = max(((x, y) for y in range(max(0, Y - 1), min(FH, Y + 4)) for x in range(X + 1, FW) if g[y][x]),
                          key=lambda p: (p[0], -p[1]), default=None)
                if tip:
                    g[tip[1]][tip[0]] = ('nose', None)
        return g

    def moved(region, dx, dy):
        """a part moved by whole pixels; the region is where it is drawn"""
        return ('body', region, shift(dx, dy))

    # the parts of the painted poses (sprite px from the anchor)
    head_sit = lambda u, v: u > 2.0 and v < -8.5
    ears_sit = lambda u, v: u < 6.0 and v < -15.0
    head_sniff = lambda u, v: u > 4.0 and v < -7.5
    head_graze = lambda u, v: u > 5.0 and v > -12.0
    paws_wash = lambda u, v: u > 0.0 and -16.0 < v < -9.0
    foot_scratch = lambda u, v: u < 4.0 and -14.0 < v < -5.0
    paws_dig = lambda u, v: u > 4.0 and v > -4.0
    tex = []
    tex.append(('sit', build('sit')))
    tex.append(('sit_blink', build('sit', eye=False)))
    tex.append(('sit_ear', build('sit', [moved(ears_sit, -1, 0)])))
    tex.append(('sit_ear2', build('sit', [moved(ears_sit, -1, 1)])))
    tex.append(('nod', build('sit', [moved(head_sit, 0, 1)])))
    tex.append(('sniff', build('sniff')))
    tex.append(('sniff2', build('sniff', [moved(head_sniff, 0, 1)])))
    tex.append(('freeze', build('freeze')))
    tex.append(('alert', build('up')))
    tex.append(('alert_blink', build('up', eye=False)))
    tex.append(('look', build('look')))
    tex.append(('eat', build('graze')))
    tex.append(('eat2', build('graze', [moved(head_graze, 0, 1)])))
    tex.append(('groom', build('wash', eye=False)))
    tex.append(('groom2', build('wash', [moved(paws_wash, 0, -1)], eye=False)))
    tex.append(('rest', build('rest')))
    tex.append(('rest_blink', build('rest', eye=False)))
    for i in range(4):
        tex.append(('hop%d' % i, build('hop%d' % i)))
    for i in range(4):
        tex.append(('run%d' % i, build('run%d' % i)))
    # the poses for what is still to come (scratching, the alarm thump, the binky, digging)
    tex.append(('scratch', build('scratch', eye=False)))
    tex.append(('scratch2', build('scratch', [moved(foot_scratch, 0, -1)], eye=False)))
    tex.append(('thump', build('thump')))
    tex.append(('binky', build('binky', eye=False)))
    tex.append(('dig', build('dig')))
    tex.append(('dig2', build('dig', [moved(paws_dig, 1, 0)])))

    header = """# rabbit — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/rabbit_ref.png)
sprite rabbit
tags creature ground small mammal shy
anchor %d %d
palette
PALETTE
end
""" % (OX, OY)
    clips = """
clip idle loop fps=6 : sit*24 sit_blink sit*16 sit_ear sit_ear sit_ear2 sit*12 sniff sit sniff sit*10 sit_blink sit*8 nod*4 sit*4
clip blink once fps=8 : sit sit_blink sit
clip ear_twitch once fps=8 : sit sit_ear sit_ear2 sit_ear sit
clip sniff loop fps=6 : sniff sniff2 sniff sit sniff sniff2 sit*4
clip alert loop fps=4 : alert*12 alert_blink alert*6
clip look loop fps=4 : look*10 sit look*6
clip eat loop fps=6 : eat eat2 eat eat2 eat eat*4 eat2
clip groom loop fps=7 : groom groom2 groom groom2 groom groom2 sit
clip scratch loop fps=10 : scratch scratch2 scratch scratch2 scratch scratch2 scratch scratch2 sit*3
clip rest loop fps=3 : rest*14 rest_blink*8 rest*6
clip freeze loop fps=2 : freeze
clip hop loop fps=10 speed=24 : hop0 hop1 hop2 hop3
clip run loop fps=14 speed=46 : run0 run1 run2 run3
clip thump loop fps=6 : sit*2 thump sit thump sit*4
clip binky once fps=8 : hop1 binky binky hop3 sit
clip dig loop fps=8 : dig dig2 dig dig2 dig dig2 sit*2
"""
    profile = """creature
  move ground
  lane 0.45
  speed walk=16 run=46
  anim idle=idle move=hop run=run look=look alert=alert eat=eat groom=groom|scratch rest=rest freeze=freeze sniff=sniff play=binky
  intents forage=5 wander=3 look=3 groom=2 rest=1 hide=2 leave=1
  shelter rain            # goes under big leaves when it rains
  homes bush log hollow
  fear 0.6
  curiosity 0.5
  size small
  point head 7 -12
end
end
"""
    emit_textured(out, header, tex, dict(body=(24, '')),
                  dict(pupil=('e', '140a06'), lid=('l', '5a4a3c'), nose=('N', 'b8707a')), clips, profile)


# ==========================================================================
# SQUIRREL
# ==========================================================================

def squirrel(out):
    """Red squirrel coloured straight from the painted reference tools/ref/squirrel_ref.png (painted over the empty
    pixel grid tools/ref/squirrel_pixgrid.png: 5 x 4 poses), like the badger and the owl: every sprite pixel is the
    median of 4 x 4 samples of the painting. On the ground it is seen from the side, on a trunk from behind (the
    anchor in the middle of the body). The climbing cycle reaches up with the right and the left foreleg in turns:
    the left one is the painted right one mirrored. While it clings to the bark only the head (and the tail) moves:
    all those frames share one body. The eye is one dark pixel, the nose a dark pixel on the tip of the snout."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'squirrel_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 8.5                                  # reference px per sprite px: sitting it is 20 px tall
    MIN = 6
    SIDE, BARK = (30, 25, 14, 23), (18, 29, 9, 14)      # frame w, h, anchor x, y
    G1, G2, Y3, Y4 = 235.5, 478.5, 680, 950   # the ground of rows 1 and 2, the anchor's height in rows 3 and 4
    R1, R2, R3, R4 = (0, 290), (290, 530), (530, 812), (812, RH)
    # cell: (frame, anchor x, y (reference px), the cell's box, the painted eyes, the nose)
    CELLS = dict(
        sit=(SIDE, 152, G1, (20, 290) + R1, [(201, 116)], (222, 126)),
        eat=(SIDE, 431, G1, (290, 560) + R1, [(469, 119)], (490, 130)),
        look=(SIDE, 711, G1, (560, 830) + R1, [(729, 117), (755, 117)], (743, 131)),
        alert=(SIDE, 988, G1, (850, 1100) + R1, [(1016, 77)], (1038, 83)),
        flick=(SIDE, 1264, G1, (1120, RW) + R1, [(1313, 116)], (1334, 126)),
        run0=(SIDE, 162, G2, (10, 280) + R2, [(221.5, 416)], (242, 427)),
        run1=(SIDE, 428, G2, (285, 555) + R2, [(502.6, 398)], (523, 408)),
        run2=(SIDE, 700, G2, (560, 835) + R2, [(779.3, 386.5)], (800, 396)),
        run3=(SIDE, 993, G2, (840, 1110) + R2, [(1054.3, 416.2)], (1075, 426)),
        lie=(SIDE, 1255, G2, (1125, RW) + R2, [(1324, 436)], (1345, 443)),
        climb0=(BARK, 152, Y3, (60, 250) + R3, [], None), climb1=(BARK, 428, Y3, (340, 520) + R3, [], None),
        climb2=(BARK, 706, Y3, (620, 800) + R3, [], None), climb3=(BARK, 981, Y3, (890, 1070) + R3, [], None),
        left=(BARK, 1262, Y3, (1170, RW) + R3, [(1239.3, 601.5)], (1220, 608)),
        down0=(BARK, 147, Y4, (60, 250) + R4, [(139, 1031), (159, 1031)], (150, 1046)),
        down1=(BARK, 427, Y4, (340, 520) + R4, [(418, 1034.5), (438, 1034.5)], (428, 1050)),
        down2=(BARK, 700, Y4, (620, 800) + R4, [(691.6, 1034.8), (710.2, 1034.8)], (702, 1050)),
        down3=(BARK, 975, Y4, (890, 1070) + R4, [(966, 1028.6), (985, 1028.6)], (977, 1044)),
        right=(BARK, 1258, 953, (1170, RW) + R4, [(1285.2, 877.4)], (1307, 883)))

    def opaque(c):
        return abs(c[0] - 9) + abs(c[1] - 14) + abs(c[2] - 17) > 24

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the squirrel"""
        _, ax, ay, (x0, x1, y0, y1), _, _ = CELLS[cell]
        got = []
        for dx in (-0.3, -0.1, 0.1, 0.3):
            for dy in (-0.3, -0.1, 0.1, 0.3):
                rx, ry = int(ax + (u + dx) * SP), int(ay + (v + dy) * SP)
                if x0 <= rx < x1 and y0 <= ry < y1 and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < MIN:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    ident = lambda u, v: (u, v)
    everywhere = lambda u, v: True

    def moved(region, dx, dy, cell=None):
        return region, lambda u, v: (u - dx, v - dy), cell

    def build(cell, layers=None, eye=True, mirror=False):
        """layers: (region, inverse transform, cell or None = this one) from the top down; where one is empty the next
        shows through (None = just the cell). The eyes and the nose go to the pixels that sampled them."""
        FW, FH, OX, OY = CELLS[cell][0]
        g = [[None] * FW for _ in range(FH)]
        src = {}
        for Y in range(FH):
            for X in range(FW):
                u, v = X + 0.5 - OX, Y + 0.5 - (OY + 1)
                for region, inv, other in layers or [(everywhere, ident, None)]:
                    if not region(u, v):
                        continue
                    su, sv = inv(u, v)
                    c = sample(other or cell, su, sv)
                    if c:
                        g[Y][X] = ('hi' if sum(c) > 430 else 'body', c)
                        src[X, Y] = (other or cell, CELLS[other or cell][1] + su * SP, CELLS[other or cell][2] + sv * SP)
                        break
        for X, Y in list(src):
            if not any((X + i, Y + j) in src for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j):
                g[Y][X] = None
                del src[X, Y]
        for name in {s[0] for s in src.values()}:
            _, _, _, _, eyes, nose = CELLS[name]
            for k, (ex, ey) in enumerate(eyes + ([nose] if nose else [])):
                near = [((s[1] - ex) ** 2 + (s[2] - ey) ** 2, p) for p, s in src.items() if s[0] == name]
                d, (X, Y) = min(near)
                if d < (1.3 * SP) ** 2:
                    g[Y][X] = (('pupil' if eye and cell != 'lie' else 'lid') if k < len(eyes) else 'nose', None)
        if mirror:
            g = [[row[2 * OX - X] if 0 <= 2 * OX - X < FW else None for X in range(FW)] for row in g]
        return g

    # the parts of the poses (sprite px from the anchor)
    head_eat = lambda u, v: u > 0.0 and v < -11.0
    tail_flick = lambda u, v: u < -1.0 and v < -9.0
    # on the bark: the body without the head, the head, the tail's lower half and its tip
    body = lambda u, v: v > -6.4 or u > 2.8
    head = lambda u, v: v < -6.0 and abs(u) < 2.8
    head_r = lambda u, v: v < -5.4 and u > -3.5
    head_l = lambda u, v: v < -6.0 and u < 2.8
    tail_low = lambda u, v: v > 5.5 and abs(u) < 4.6

    def cling(head_layer, tail=0):
        layers = [head_layer]
        if tail:
            layers += [(lambda u, v: v > 9.0, lambda u, v: (u - tail, v), 'left'),
                       (lambda u, v: v <= 9.0 and body(u, v), ident, 'left')]
        else:
            layers.append((body, ident, 'left'))
        return build('left', layers)

    behind = (head, ident, 'climb0')
    tex = [
        ('sit', build('sit')),
        ('sit_blink', build('sit', eye=False)),
        ('eat', build('eat')),
        ('eat2', build('eat', [moved(head_eat, 0, 1), (lambda u, v: not head_eat(u, v), ident, None)])),
        ('look', build('look')),
        ('look_blink', build('look', eye=False)),
        ('alert', build('alert')),
        ('flick1', build('flick')),
        ('flick2', build('flick', [moved(tail_flick, 1, 0), (lambda u, v: not tail_flick(u, v), ident, None)])),
        ('lie', build('lie')),
        ('lie2', build('lie', [moved(lambda u, v: u < -2.5 and v < -5.0, 0, -1), (everywhere, ident, None)])),
    ]
    for i in range(4):
        tex.append(('run%d' % i, build('run%d' % i)))
    bark = ' at %d %d' % BARK[2:]
    for i, (c, m) in enumerate((('climb2', False), ('climb1', False), ('climb2', True), ('climb3', False))):
        tex.append(('climb%d%s' % (i, bark), build(c, mirror=m)))
    for i in range(4):
        tex.append(('down%d%s' % (i, bark), build('down%d' % i)))
    for n, f in (('cling', cling(behind)), ('cling_l', cling((head_l, ident, 'left'))),
                 ('cling_r', cling((head_r, ident, 'right'))), ('cling_t1', cling(behind, -1)),
                 ('cling_t2', cling(behind, 1)), ('cling_up', cling(moved(head, 0, -1, 'climb0')))):
        tex.append((n + bark, f))

    header = """# squirrel — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/squirrel_ref.png)
sprite squirrel
tags creature ground climber small mammal
anchor %d %d
palette
PALETTE
end
""" % SIDE[2:]
    clips = """
clip idle loop fps=5 : sit*20 sit_blink sit*12 flick1 flick2 flick1 sit*8 look*6 look_blink look*2 sit*6
clip eat loop fps=8 : eat eat2 eat eat2 eat eat eat2 eat
clip look loop fps=4 : look*8 sit*2
clip alert loop fps=4 : alert*10 sit_blink alert*4
clip flick loop fps=10 : sit flick1 flick2 flick1 flick2 flick1 sit*9
clip sleep loop fps=2 : lie*3 lie2*2
clip run loop fps=14 speed=55 : run0 run1 run2 run3
clip move loop fps=10 speed=24 : run0 run1 run2 run3
clip climb loop fps=10 speed=30 : climb0 climb1 climb2 climb3
clip climb_down loop fps=8 speed=22 : down0 down1 down2 down3
clip cling loop fps=5 : cling*4 cling_r*5 cling*2 cling_t1 cling_t2 cling_t1 cling*3 cling_l*5 cling_up*2 cling*2
"""
    profile = """creature
  move ground climb
  lane 0.2
  speed walk=20 run=55 climb=30
  anim idle=idle move=run run=run look=look eat=eat climb=climb climb_down=climb_down cling=cling alert=alert groom=flick rest=sleep
  intents forage=4 wander=3 climb=5 look=3 rest=1 hide=2 leave=2
  homes hollow branch
  fear 0.5
  curiosity 0.7
  size small
  point head 5 -14
end
end
"""
    emit_textured(out, header, tex, dict(body=(26, ''), hi=(5, '')),
                  dict(pupil=('e', '0c0806'), lid=('l', '4a2415'), nose=('N', '160c0a')), clips, profile)


# ==========================================================================
# FOX
# ==========================================================================

def fox(out):
    """Red fox coloured straight from the painted reference tools/ref/fox_ref.png (painted over the grid
    tools/ref/fox_grid.png: 6 x 2 poses). The poses that were painted (stand, look, alert, sniff, sit, crouch, leap,
    landing) are sampled directly from their cells; walking and trotting are made from the painted stand: every
    painted leg swings round its hip, the swinging leg shortens a little (the foot lifts), the tail sways. Small
    variants (a nod, a tail wag) turn a region of a painted pose round a pivot. The eye is one dark pixel on the
    painted eye."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'fox_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    FW, FH, AX, AY = 46, 28, 23, 26          # frame size and anchor (the bottom row of the feet)
    SC = 7.51                                 # reference px per sprite px
    CELLS = ['stand', 'look', 'alert', 'sniff', 'sit', 'crouch', 'walk0', 'walk3', 'trot0', 'trot2', 'leap', 'land']

    def cell_xy(cell):
        i = CELLS.index(cell)
        return 165.0 + 330.5 * (i % 6), (308.0, 575.0)[i // 6]

    def opaque(c):
        return abs(c[0] - 11) + abs(c[1] - 15) + abs(c[2] - 18) > 24

    def sample(cell, u, v):
        """the painted colour at sprite point (u, v) of a cell (pixel centres at .5), or None off the fox"""
        ax, gy = cell_xy(cell)
        cx, cy = ax + (u - AX) * SC, gy + (v - 0.5 - AY) * SC
        got = []
        for dx in (-0.3, -0.1, 0.1, 0.3):
            for dy in (-0.3, -0.1, 0.1, 0.3):
                rx, ry = int(cx + dx * SC), int(cy + dy * SC)
                if 0 <= rx < RW and 0 <= ry < RH and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < 6:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    def find_eye(cell, hint):
        """The painted eye: the centre of the dark almond nearest to `hint` (sprite coordinates, within ~1.5 px).
        Measured in the painting itself, so the sprite eye sits where the painted one is in every pose."""
        ax, gy = cell_xy(cell)
        hx, hy = ax + (hint[0] - AX) * SC, gy + (hint[1] - 0.5 - AY) * SC
        R = int(1.5 * SC)
        dark = {(x, y) for x in range(int(hx) - R, int(hx) + R) for y in range(int(hy) - R, int(hy) + R)
                if sum(rpx[x, y]) < 110}
        best, bd = None, 1e9
        while dark:
            st, comp = [dark.pop()], []
            while st:
                q = st.pop()
                comp.append(q)
                for ddx in (-1, 0, 1):
                    for ddy in (-1, 0, 1):
                        n_ = (q[0] + ddx, q[1] + ddy)
                        if n_ in dark:
                            dark.remove(n_)
                            st.append(n_)
            if len(comp) < 12:
                continue
            cx = sum(q[0] for q in comp) / len(comp)
            cy = sum(q[1] for q in comp) / len(comp)
            d = (cx - hx) ** 2 + (cy - hy) ** 2
            if d < bd:
                best, bd = (cx, cy), d
        if best is None:
            return hint
        return AX + (best[0] - ax) / SC, AY + 0.5 + (best[1] - gy) / SC

    def turn(pivot, ang, stretch=1.0):
        """the inverse of turning a region by ang round pivot (and shortening it along the leg by `stretch`)"""
        px_, py_ = pivot
        c_, s_ = math.cos(ang), math.sin(ang)

        def inv(u, v):
            x, y = u - px_, v - py_
            x, y = x * c_ - y * s_, x * s_ + y * c_
            return px_ + x, py_ + y / stretch
        return inv

    def lift(lo, hi, dy):
        """the inverse of moving a region (the head) dy px up / down, eased in from u = lo to u = hi across the neck:
        the whole head moves by a whole pixel, so the eye, ear and nose move together"""
        def inv(u, v):
            return u, v - dy * min(1.0, max(0.0, (u - lo) / (hi - lo)))
        return inv

    ident = lambda u, v: (u, v)

    def build(cell, layers=(), dx=0.0, dy=0.0, eye=None):
        """layers: (cls, region(u, v) in the cell, inverse transform) from the top down; the rest of the cell is
        'body'. dx/dy move the whole pose, eye = where the glowing eye goes (cell coordinates)."""
        g = [[None] * FW for _ in range(FH)]
        src = [[None] * FW for _ in range(FH)]      # where in the cell each pixel took its colour from
        regions = [r for (_, r, _) in layers]
        for Y in range(FH):
            for X in range(FW):
                u, v = X + 0.5 - dx, Y + 0.5 - dy
                for cls, region, inv in list(layers) + [('body', lambda a, b: not any(r(a, b) for r in regions), ident)]:
                    su, sv = inv(u, v)
                    if not region(su, sv):
                        continue
                    c = sample(cell, su, sv)
                    if c:
                        g[Y][X] = (cls, c)
                        src[Y][X] = (su, sv)
                        break
        # a stray pixel left by a turned region (no neighbour) goes
        for Y in range(FH):
            for X in range(FW):
                if g[Y][X] and not any(0 <= X + i < FW and 0 <= Y + j < FH and g[Y + j][X + i]
                                       for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                    g[Y][X] = None
        if eye:
            # the eye: ONE dark pixel, the one that SAMPLED the painted eye's centre - so in a turned head (a sniffing
            # nod) it moves exactly with the head's pixels. No glowing glint: a light pixel in front of a dark one
            # read as the fox looking backwards (and as a silly face).
            best, bd = None, 0.75 ** 2
            for Y in range(FH):
                for X in range(FW):
                    if src[Y][X]:
                        d = (src[Y][X][0] - eye[0]) ** 2 + (src[Y][X][1] - eye[1]) ** 2
                        if d < bd:
                            best, bd = (X, Y), d
            if best:
                ex, ey = best
                g[ey][ex] = ('pupil', None)
        # the black nose (under half a pixel in the painting, it would vanish): the frontmost pixel of the head, level
        # with or a little below the eye (open or closed: a blink keeps it)
        at = eye or EYES.get(cell)
        if at:
            ey_ = int(at[1] + dy)
            tip = max(((x, y) for y in range(max(0, ey_ - 2), min(FH, ey_ + 6)) for x in range(FW)
                       if g[y][x] and g[y][x][0] != 'pupil'), key=lambda p: (p[0], -p[1]), default=None)
            if tip:
                g[tip[1]][tip[0]] = ('nose', None)
        return g

    # the painted stand: legs (columns, below the belly) and their hips, the tail, the head
    LEGS = dict(nh=((12.6, 15.6), (14.1, 20.0)), fh=((16.6, 19.4), (18.0, 20.0)),
                nf=((28.6, 30.6), (29.6, 20.0)), ff=((30.6, 33.0), (31.8, 20.0)))
    BELLY = 20.6
    TAIL = (lambda u, v: u < 11.5 and v < 24.0, (11.5, 16.5))

    def leg_region(k):
        (x0, x1), _ = LEGS[k]
        return lambda u, v: x0 <= u < x1 and v > BELLY

    # rough hints (sprite coordinates); the eyes themselves are measured in the painting
    EYES = {c: find_eye(c, h) for c, h in dict(stand=(35.8, 11.0), look=(34.6, 9.2), alert=(34.0, 8.6),
                                               sniff=(34.8, 21.6), sit=(27.8, 10.0), crouch=(34.0, 20.5),
                                               leap=(34.8, 14.0), land=(35.2, 22.0)).items()}

    def gait(angles, lifts, tail=0.0, dy=0.0):
        layers = []
        for k in ('nh', 'nf'):                                   # near legs over the body
            layers.append(('near', leg_region(k), turn(LEGS[k][1], angles[k], 1.0 - lifts[k])))
        layers.append(('body', TAIL[0], turn(TAIL[1], tail)))
        layers.append(('body', lambda u, v: not any(leg_region(k)(u, v) for k in LEGS) and not TAIL[0](u, v), ident))
        for k in ('fh', 'ff'):                                   # far legs behind it
            layers.append(('far', leg_region(k), turn(LEGS[k][1], angles[k], 1.0 - lifts[k])))
        return build('stand', layers, dy=dy, eye=EYES['stand'])

    tex = []
    still = lambda: {k: 0.0 for k in LEGS}
    tex.append(('stand', gait(still(), still())))
    tex.append(('stand_blink', build('stand')))
    tex.append(('look', build('look', eye=EYES['look'])))
    tex.append(('alert', build('alert', eye=EYES['alert'])))
    tex.append(('sniff', build('sniff', eye=EYES['sniff'])))
    # sniffing: the lowered head bobs a pixel down and up
    head_sniff = lambda u, v: u > 29.0
    tex.append(('sniff2', build('sniff', [('body', head_sniff, lift(29.0, 31.5, 1.0))],
                                eye=EYES['sniff'])))
    tex.append(('sit', build('sit', dx=4.0, eye=EYES['sit'])))
    tex.append(('sit_blink', build('sit', dx=4.0)))
    tex.append(('pcrouch', build('crouch', eye=EYES['crouch'])))
    tail_crouch = lambda u, v: u < 9.5
    for n_, a_ in (('pwiggle1', 0.14), ('pwiggle2', -0.14)):
        tex.append((n_, build('crouch', [('body', tail_crouch, turn((9.5, 21.5), a_))], eye=EYES['crouch'])))
    tex.append(('pleap', build('leap', eye=EYES['leap'])))
    tex.append(('pland', build('land', eye=EYES['land'])))
    head_land = lambda u, v: u > 29.0
    tex.append(('pland2', build('land', [('body', head_land, lift(29.0, 31.5, 1.0))],
                                eye=EYES['land'])))
    tex.append(('pshake', build('stand', [('body', TAIL[0], turn(TAIL[1], -0.25)),
                                          ('body', lambda u, v: u > 29.5 and v < 17.0, lift(29.5, 32.0, -1.0))],
                                eye=EYES['stand'])))
    # walk: a four-beat walk, the swinging foot lifts
    for i in range(6):
        ph = i * 2 * math.pi / 6
        off = dict(nh=0.0, nf=math.pi / 2, fh=math.pi, ff=3 * math.pi / 2)
        ang = {k: 0.32 * math.sin(ph + o) for k, o in off.items()}
        lift = {k: 0.14 * max(0.0, math.cos(ph + o)) for k, o in off.items()}
        tex.append(('walk%d' % i, gait(ang, lift, tail=0.06 * math.sin(ph))))
    # trot: diagonal pairs, longer strides, a moment of suspension (the body a pixel up), the tail held out
    for i in range(4):
        ph = i * 2 * math.pi / 4 + math.pi / 4
        off = dict(nh=0.0, ff=0.0, nf=math.pi, fh=math.pi)
        ang = {k: 0.5 * math.sin(ph + o) for k, o in off.items()}
        lift = {k: 0.2 * max(0.0, math.cos(ph + o)) for k, o in off.items()}
        tex.append(('trot%d' % i, gait(ang, lift, tail=-0.12, dy=-1.0 if i % 2 else 0.0)))

    # small bright accents (the white chest, chin and tail tip) get their own palette entries
    def accent(c):
        return c and c[0] + c[1] + c[2] > 520
    tex = [(name, [[('hi', e[1]) if e and e[0] == 'body' and accent(e[1]) else e for e in row] for row in f])
           for name, f in tex]
    header = """# fox — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/fox_ref.png)
sprite fox
tags creature ground medium mammal predator
anchor %d %d
palette
PALETTE
end
""" % (AX, AY)
    clips = """
clip pounce loop fps=8 : pcrouch*4 pwiggle1 pwiggle2 pwiggle1 pwiggle2 pwiggle1 pwiggle2 pcrouch pleap pleap pland*3 pland2 pland*2 pshake pland stand*3
clip idle loop fps=5 : stand*18 stand_blink stand*10 look*8 stand*6
clip look loop fps=4 : look*10 alert*4 look*4
clip alert loop fps=4 : alert*10
clip sniff loop fps=6 : sniff sniff2 sniff sniff2 sniff*3 sniff2
clip sit loop fps=4 : sit*14 sit_blink sit*10
clip walk loop fps=9 speed=14 : walk0 walk1 walk2 walk3 walk4 walk5
clip trot loop fps=12 speed=60 : trot0 trot1 trot2 trot3
"""
    profile = """creature
  move ground
  lane 0.3
  speed walk=14 run=60
  anim idle=idle move=walk run=trot look=look alert=alert eat=sniff sniff=sniff rest=sit sit=sit play=pounce
  intents wander=4 sniff=4 look=3 rest=2 chase=3 leave=2
  shelter rain            # goes under big leaves when it rains
  homes edge
  fear 0.2
  curiosity 0.6
  size medium
  chases rabbit mouse mole
  scares rabbit squirrel mouse hedgehog frog mole
  meets badger            # stops nose to nose with a badger and sniffs it
  point head 12 -15
end
end
"""
    emit_textured(out, header, tex, dict(body=(24, ''), hi=(5, ''), near=(7, ' z+1'), far=(6, ' z-2')),
                  dict(pupil=('e', '140a06'), nose=('N', '120c0a')), clips, profile)


# ==========================================================================
# OWL
# ==========================================================================

def owl(out):
    """Long-eared owl coloured straight from the painted reference tools/ref/owl_ref.png (painted over the empty pixel
    grid tools/ref/owl_pixgrid.png: 5 x 4 poses), like the badger: every sprite pixel is the median of 4 x 4 samples of
    the painting, every pose a painted one. Unlike the other animals it keeps its big orange eyes (it looks straight
    at the viewer): they are set by whole pixels on the painted ones, each with one dark pupil pixel. The heads for
    looking out of a hollow are painted larger and sampled at their own scale. In the flying poses the anchor hangs on
    the eye, so the head stays still while the wings beat; `strike` is anchored so that the talons close at
    HUNT_TALON_DX / HUNT_TALON_DY (src/actor.c). The eyes alone, glowing in a dark hollow, are drawn here."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'owl_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP, SH = 8.0, 13.2                        # reference px per sprite px: the whole owl / the large heads of row 4
    MIN = 6
    PERCH, FLY, HOL = (34, 27, 12, 25), (40, 33, 19, 17), (18, 15, 9, 8)    # frame w, h, anchor x, y
    # cell: (frame, scale, anchor x, anchor y (reference px), the painted eyes, the cell's box)
    FLYEYE = (52, -16)                        # the eye from the anchor (reference px) in the flying poses

    def fly(ex, ey, box):
        return FLY, SP, ex - FLYEYE[0], ey - FLYEYE[1], [(ex, ey)], box
    R1, R2, R3, R4 = (0, 260), (260, 515), (515, 790), (790, RH)
    CELLS = dict(
        perch=(PERCH, SP, 155.5, 235, [(144, 100), (175, 100)], (60, 260) + R1),
        left=(PERCH, SP, 451.5, 235, [(434.5, 100)], (360, 560) + R1),
        right=(PERCH, SP, 745.5, 235, [(772.5, 100)], (650, 850) + R1),
        ruffle=(PERCH, SP, 1040.5, 235, [(1029.5, 100), (1060, 100)], (930, 1160) + R1),
        sleep=(PERCH, SP, 1336, 235, [(1325, 102), (1356, 102)], (1220, 1460) + R1),
        fly0=fly(217.5, 412, (20, 290) + R2), fly1=fly(512, 390, (300, 610) + R2),
        fly2=fly(804, 379, (610, 880) + R2), fly3=fly(1082.5, 384.5, (880, 1215) + R2),
        stoop=(FLY, SP, 1336, 413, [(1392.5, 445)], (1230, 1460) + R2),
        strike=fly(202.5, 670, (10, 300) + R3), carry0=fly(523.5, 663.5, (320, 590) + R3),
        carry1=fly(810.5, 642, (600, 900) + R3), carry2=fly(1096.5, 633.5, (905, 1170) + R3),
        carry3=fly(1382, 638.5, (1180, RW) + R3),
        head=(HOL, SH, 152, 938, [(134.5, 930), (183.5, 930)], (50, 270) + R4),
        head_l=(HOL, SH, 449.5, 938, [(427, 930)], (350, 560) + R4),
        head_r=(HOL, SH, 742, 938, [(778.5, 930)], (640, 860) + R4),
        head_shut=(HOL, SH, 1038, 938, [(1020, 933), (1070, 933)], (930, 1160) + R4),
        stretch=(PERCH, SP, 1280.5, 1014, [(1269.5, 868), (1299.5, 868)], (1190, RW) + R4))

    FRONT = ('perch', 'left', 'right', 'stretch')       # the poses that show the streaked breast
    SHUT = ('sleep', 'head_shut')
    # the caught mouse in the talons (reference px): brightened, it is tiny
    MOUSE = dict(carry0=(434, 492, 718, 764), carry1=(718, 778, 704, 751), carry2=(1022, 1079, 720, 767),
                 carry3=(1298, 1358, 690, 737))

    def on_mouse(cell, x, y):
        b = MOUSE.get(cell)
        return b and b[0] <= x < b[1] and b[2] <= y < b[3]

    def opaque(c):
        return abs(c[0] - 9) + abs(c[1] - 14) + abs(c[2] - 17) > 24

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the owl"""
        _, S, ax, ay, _, (x0, x1, y0, y1) = CELLS[cell]
        got = []
        for dx in (-0.3, -0.1, 0.1, 0.3):
            for dy in (-0.3, -0.1, 0.1, 0.3):
                rx, ry = int(ax + (u + dx) * S), int(ay + (v + dy) * S)
                if x0 <= rx < x1 and y0 <= ry < y1 and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < MIN:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        # on the pale breast the thin dark streaks would drown in the median: take a darker sample there
        breast = cell in FRONT and abs(u - 0.5) < 4.5 and -13.0 < v < -2.0
        c = got[len(got) * (5 if breast else 8) // 16]
        if c[2] > c[0] and sum(c) > 330:            # the moonlit edge: a soft one, not white dots
            c = tuple(int(k * 0.78) for k in c)
        if on_mouse(cell, ax + u * S, ay + v * S) and c[0] - c[1] > 25:
            c = tuple(min(255, int(k * 1.3)) for k in c)
        return c

    def build(cell, layers=(), lids=0, drop=0):
        """layers: (region, inverse transform, cell or None) from the top down; what no region takes is the cell
        itself. lids: 0 = the eyes open, 1 = half shut (only their lower row glows), 2 = shut. drop: the head
        (and so the eyes) is drawn this many pixels lower."""
        (FW, FH, OX, OY), S, ax, ay, eyes, _ = CELLS[cell]
        g = [[None] * FW for _ in range(FH)]
        for Y in range(FH):
            for X in range(FW):
                u, v = X + 0.5 - OX, Y + 0.5 - (OY + 1)
                for region, inv, other in list(layers) + [(lambda a, b: True, lambda a, b: (a, b), None)]:
                    if region(u, v):
                        c = sample(other or cell, *inv(u, v))
                        if c:
                            mouse = on_mouse(cell, ax + u * S, ay + v * S)
                            vivid = c[0] > 120 and c[0] - c[2] > 80
                            g[Y][X] = ('mouse' if mouse and (c[0] - c[1] > 25) else 'talon' if vivid else
                                       'hi' if sum(c) > 400 else 'body', c)
                        break
        for Y in range(FH):
            for X in range(FW):
                if g[Y][X] and not any(0 <= X + i < FW and 0 <= Y + j < FH and g[Y + j][X + i]
                                       for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j):
                    g[Y][X] = None
        if cell in SHUT:
            lids = 2
        for k, (ex, ey) in enumerate(eyes):
            # two by two pixels on the painted eye; facing the viewer one on each side of the beak's column
            X, Y = int(round((ex - ax) / S)) + OX - 1, int(round((ey - ay) / S)) + OY + drop
            if len(eyes) == 2:
                X = OX - 2 if k == 0 else OX + 1
            if lids < 2:
                for i in (0, 1):
                    g[Y][X + i] = ('iris', None) if lids == 0 else ('rim', None)
                    g[Y + 1][X + i] = ('iris', None)
            else:
                g[Y + 1][X] = g[Y + 1][X + 1] = ('rim', None)
            if lids == 0:
                g[Y][X + (0 if len(eyes) == 2 or cell in ('left', 'head_l') else 1)] = ('pupil', None)
            if k == 1:
                g[Y + 1][OX] = g[Y + 2][OX] = ('beak', None)
        return g

    def hollow(top, low):
        """only the eyes, glowing in the dark of a hollow (the rest almost black)"""
        FW, FH, OX, OY = 18, 13, 9, 7
        g = [[None] * FW for _ in range(FH)]
        for Y, row in ((6, ' hhhh '), (7, top), (8, low), (9, ' hhhh ')):
            for i, k in enumerate(row):
                if k != ' ':
                    g[Y][6 + i] = (dict(h='dark', E='iris', e='pupil')[k], None)
        return g

    ident = lambda u, v: (u, v)
    face = lambda u, v: abs(u) < 5.0 and -19.0 < v < -14.0              # the facial disc of the perched owl
    head = lambda u, v: v < -12.0
    wing = lambda u, v: u > 5.0
    half = lambda u, v: (5.0 + (u - 5.0) / 0.5, v - 1.0)                # the wing half open
    tex = [
        ('perch', build('perch')),
        ('blink_half', build('perch', lids=1)),
        ('blink', build('perch', [(face, ident, 'sleep')], lids=2)),
        ('look_l', build('left')),
        ('look_r', build('right')),
        ('ruffle', build('ruffle')),
        ('sleep', build('sleep')),
        ('sleep2', build('sleep', [(head, lambda u, v: (u, v - 1.0), None)], drop=1)),
        ('stretch0', build('stretch', [(wing, half, None)])),
        ('stretch1', build('stretch')),
        ('stretch2', build('stretch', [(wing, lambda u, v: (u, v + (1.0 if u > 12.0 else 0.0)), None)])),
    ]
    air = ' at %d %d' % FLY[2:]
    for c in ('fly0', 'fly1', 'fly2', 'fly3', 'stoop', 'strike', 'carry0', 'carry1', 'carry2', 'carry3'):
        tex.append((c + air, build(c)))
    for n, top, low in (('eyes', 'hEEhEE', 'hEEhEE'), ('half', 'hhhhhh', 'hEEhEE'), ('closed', 'hhhhhh', 'hhhhhh'),
                        ('l', 'hEEhEE', 'heEheE'), ('r', 'hEEhEE', 'hEehEe')):
        tex.append(('hol_%s at 9 7' % n, hollow(top, low)))
    for n, c in (('peek', 'head'), ('peek_l', 'head_l'), ('peek_r', 'head_r'), ('peek_blink', 'head_shut')):
        tex.append(('%s at %d %d' % ((n,) + HOL[2:]), build(c)))

    header = """# owl — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/owl_ref.png)
sprite owl
tags creature air perch medium bird
anchor %d %d
palette
PALETTE
end
""" % PERCH[2:]
    clips = """
clip in_hollow loop fps=4 : hol_eyes*16 hol_half hol_closed hol_half hol_eyes*10 hol_l*6 hol_eyes*4 hol_r*6 hol_eyes*6 hol_half hol_eyes*4
clip hollow_peek loop fps=4 : peek*8 peek_l*5 peek*3 peek_r*5 peek_blink peek*4
clip idle loop fps=4 : perch*16 blink_half blink blink_half perch*10 look_l*8 perch*4 look_r*8 perch*6
clip look loop fps=4 : look_l*8 perch*2 look_r*8 perch*2
clip alert loop fps=4 : ruffle*3 perch*10
clip stretch loop fps=5 : perch*2 stretch0 stretch1*5 stretch2*2 stretch1*4 stretch0 perch*3 ruffle*4 perch*6
clip sleep loop fps=2 : sleep*4 sleep2*3 sleep*4 sleep2*3 sleep*4 sleep2*3
clip fly loop fps=8 speed=30 : fly0 fly1 fly2 fly1 fly0 fly1 fly2 fly1 fly3*6 fly1
clip swoop loop fps=8 : stoop
clip strike loop fps=8 : strike
clip carry loop fps=8 speed=30 : carry0 carry1 carry2 carry1 carry0 carry1 carry2 carry1 carry3*4 carry1
"""
    profile = """creature
  move air perch
  speed walk=30 run=60
  anim idle=idle move=fly run=fly look=look alert=alert rest=sleep groom=stretch hollow=in_hollow hollow_peek=hollow_peek swoop=swoop strike=strike carry=carry
  intents perch=5 roost=5 look=4 rest=2 groom=6 leave=1 hunt=3     # groom counts a fifth off the ground
  hunts mouse
  homes branch hollow
  fear 0.1
  curiosity 0.4
  size medium
  point head 0 -16
end
end
"""
    emit_textured(out, header, tex, dict(body=(24, ''), hi=(5, ''), talon=(4, ''), mouse=(5, '')),
                  dict(iris=('E', 'f0a030 glow'), pupil=('e', '0c0806'), rim=('R', '2a211b'), beak=('K', '17130f'), dark=('q', '141210')),
                  clips, profile)


# ==========================================================================
# HEDGEHOG
# ==========================================================================

def hedgehog(out):
    """European hedgehog coloured straight from the painted reference tools/ref/hedgehog_ref.png (painted over the
    empty pixel grid tools/ref/hedgehog_pixgrid.png: 5 x 3 poses), like the badger: every sprite pixel is the median of
    4 x 4 samples of the painting, only the thin pale tips of the spines win over it where they cover a quarter of a
    pixel. Both painted strides have the near foreleg in front: for the second one the near and the far legs change
    their shades. It rolls up and unrolls through painted stages (`curl_in`, `curl`, `curl_out`: the nose first, a
    look, then the rest). The eye is one dark pixel, the nose a dark pixel on the tip of the snout."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'hedgehog_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 12.0                                 # reference px per sprite px: standing it is 21 px long
    FW, FH, OX, OY = 24, 17, 11, 15           # frame size and anchor (the bottom row of the feet)
    MIN = 6
    G = (229.5, 485.5, 739.5)                 # the feet's bottom in every row of the painting
    # cell: (row, anchor x, the painted eye, the nose (reference px))
    CELLS = dict(
        stand=(0, 200, (283, 155), (324, 166)), walk0=(0, 593, (674, 155), (716, 163)),
        walk1=(0, 984, (1066, 155), (1108, 165)), walk3=(0, 1771, (1850, 155), (1892, 164)),
        sniff=(1, 195, (273, 458), (306, 481)), up=(1, 588, (659, 370), (700, 351)),
        eat=(1, 982, (1046, 434), (1080, 459)), scratch=(1, 1376, (1444, 376), (1487, 366)),
        startle=(1, 1768, (1840, 438), (1869, 461)),
        tuck=(2, 198, None, None), ball=(2, 601, None, None), peek=(2, 978, None, (1066, 729)),
        half=(2, 1368, (1437, 673), (1479, 684)), sleep=(2, 1768, (1828, 717), (1846, 734)))

    def opaque(c):
        return abs(c[0] - 11) + abs(c[1] - 16) + abs(c[2] - 19) > 24

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the hedgehog"""
        r, ax, _, _ = CELLS[cell]
        got = []
        for dx in (-0.36, -0.12, 0.12, 0.36):
            for dy in (-0.36, -0.12, 0.12, 0.36):
                rx, ry = int(ax + (u + dx) * SP), int(G[r] + (v + dy) * SP)
                if abs(rx - ax) < 185 and 0 <= rx < RW and r * 264 <= ry < min((r + 1) * 264 + 10, RH) and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < MIN:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        if sum(sum(c) > 470 for c in got) >= 4:
            return tuple(int(k * 0.88) for k in got[-3])
        return got[len(got) // 2]

    def build(cell, moves=(), eye=True, legs=None, swap=False):
        """moves: (region, dx, dy) - parts of the pose moved by whole pixels, over the rest of it; legs: the cell the
        legs come from (the body stays the same one, so its spines do not flicker while it walks); swap: the near and
        the far legs change their shades"""
        g = [[None] * FW for _ in range(FH)]
        src = {}
        r, ax, eyep, nose = CELLS[cell]
        layers = [(reg, dx, dy) for reg, dx, dy in moves] + [(lambda u, v: True, 0, 0)]
        for Y in range(FH):
            for X in range(FW):
                u, v = X + 0.5 - OX, Y + 0.5 - (OY + 1)
                for region, dx, dy in layers:
                    if not region(u, v):
                        continue
                    c = sample(legs if legs and v > -3.0 else cell, u - dx, v - dy)
                    if c:
                        if swap and v > -2.0:
                            k = 0.58 if sum(c) > 250 else 1.7
                            c = tuple(min(255, int(a * k)) for a in c)
                        worm = cell == 'eat' and c[0] - c[1] > 60 and v > -3.0
                        g[Y][X] = ('worm' if worm else 'hi' if sum(c) > 430 else 'body', c)
                        src[X, Y] = (ax + (u - dx) * SP, G[r] + (v - dy) * SP)
                        break
        for X, Y in list(src):
            if not any((X + i, Y + j) in src for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j):
                g[Y][X] = None
                del src[X, Y]
        for p, cls in ((eyep, 'pupil' if eye and cell != 'sleep' else 'lid'), (nose, 'nose')):
            if p:
                X, Y = min(src, key=lambda q: (src[q][0] - p[0]) ** 2 + (src[q][1] - p[1]) ** 2)
                g[Y][X] = (cls, None)
        return g

    # the parts of the poses (sprite px from the anchor)
    snout = lambda u, v: u > 4.0 and v > -5.0
    head_up = lambda u, v: u > 4.5 and v < -8.0
    head_eat = lambda u, v: u > 4.0 and v > -7.0
    hind_foot = lambda u, v: -6.0 < u < -1.0 and v > -6.0
    tex = [
        ('stand', build('stand')), ('stand_blink', build('stand', eye=False)),
        ('walk0', build('stand', legs='walk0')), ('walk1', build('stand', legs='walk1')),
        ('walk2', build('stand', legs='walk0', swap=True)), ('walk3', build('stand', legs='walk3')),
        ('sniff', build('sniff')), ('sniff2', build('sniff', [(snout, 1, 0)])),
        ('up', build('up')), ('up2', build('up', [(head_up, 0, 1)])),
        ('eat', build('eat')), ('eat2', build('eat', [(head_eat, 0, -1)])),
        ('scratch', build('scratch')), ('scratch2', build('scratch', [(hind_foot, 0, -1)])),
        ('startle', build('startle')), ('tuck', build('tuck')), ('ball', build('ball')), ('peek', build('peek')),
        ('half', build('half')), ('half_blink', build('half', eye=False)),
        ('sleep', build('sleep')), ('sleep2', build('sleep', [(lambda u, v: u < 3.0 and v < -7.0, 0, -1)])),
    ]

    header = """# hedgehog — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/hedgehog_ref.png)
sprite hedgehog
tags creature ground small mammal slow
anchor %d %d
palette
PALETTE
end
""" % (OX, OY)
    clips = """
clip idle loop fps=5 : stand*14 stand_blink stand*8 sniff sniff2 sniff sniff2 stand*6 up*3 up2 up*2 up2 up*3 stand*4
clip walk loop fps=7 speed=7 : walk0 walk1 walk2 walk3
clip run loop fps=12 speed=14 : walk0 walk1 walk2 walk3
clip sniff loop fps=7 : sniff sniff2 sniff sniff2 sniff sniff stand
clip look loop fps=5 : up*4 up2 up*2 up2 up*5 stand*5
clip eat loop fps=6 : sniff sniff2 sniff sniff2 eat*2 eat2 eat eat2 eat eat2 eat*2 stand*3
clip startle loop fps=4 : startle*8
clip scratch loop fps=10 : scratch scratch2 scratch scratch2 scratch scratch2 scratch scratch2 scratch*4
clip curl loop fps=4 : ball*18 peek*4 ball*8
clip curl_in once fps=8 : startle*2 tuck*2
clip curl_out once fps=4 : peek*5 half*4 half_blink half*4 stand
clip sleep loop fps=2 : sleep*3 sleep2*3
clip sleep_in once fps=4 : sniff*2 tuck*2
clip sleep_out once fps=4 : half*3 stand_blink*2
"""
    profile = """creature
  move ground
  lane 0.55
  speed walk=7 run=14
  anim idle=idle move=walk run=run look=look eat=eat freeze=curl alert=startle sniff=sniff groom=scratch rest=sleep
  intents forage=6 wander=4 sniff=2 rest=1 groom=1 leave=2
  shelter rain            # goes under big leaves when it rains
  homes log bush
  fear 0.3
  curiosity 0.3
  size small
  point head 8 -6
end
end
"""
    emit_textured(out, header, tex, dict(body=(24, ''), hi=(5, ''), worm=(3, '')),
                  dict(pupil=('e', '0a0808'), lid=('l', '4a352c'), nose=('N', '0e0c0d')), clips, profile)


# ==========================================================================
# MOUSE
# ==========================================================================

def mouse(out):
    """Wood mouse coloured straight from the painted reference tools/ref/mouse_ref.png (painted over the empty pixel
    grid tools/ref/mouse_pixgrid.png: 5 x 3 poses), like the weasel: every sprite pixel is the median of 6 x 6 samples
    of the painting, every pose a painted one. It is the smallest mammal (17 px with the tail), so the painted eye is
    left out of the fur's colours and put back as one dark pixel; the nose is one dark pink pixel. The acorn it
    sometimes carries is laid over both strides of the walk."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'mouse_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 16.0                                 # reference px per sprite px
    FW, FH, OX, OY = 20, 14, 11, 12           # frame size and anchor (the bottom row of the feet)
    MIN = 9                                   # of 36 samples (the tail is thinner than a sprite pixel)
    ROWS = ((0, 270), (270, 530), (530, RH))
    FUR = (112, 84, 58)
    # cell: (row, anchor x, the ground y, the painted eye, the nose (reference px))
    CELLS = dict(
        sit=(0, 232, 214.5, (299, 157), (325, 173)), sniff=(0, 642, 214.5, (706, 121), (736, 120)),
        eat=(0, 1040, 215.5, (1081, 108), (1107, 126)), groom=(0, 1436, 214.5, (1471, 132), None),
        up=(0, 1862, 215.5, (1886, 65), (1916, 71)),
        run0=(1, 232, 457.5, (305, 400), (331, 415)), run1=(1, 645, 457.5, (723, 395), (750, 411)),
        run2=(1, 1042, 457.5, (1132, 364), (1159, 378)), run3=(1, 1448, 457.5, (1531, 406), (1556, 423)),
        flat=(1, 1858, 453.5, (1939, 425), (1970, 440)),
        walk0=(2, 242, 711.5, (312, 646), (339, 661)), walk1=(2, 650, 711.5, (721, 646), (747, 661)),
        carry=(2, 1041, 711.5, (1113, 646), (1140, 659)), dig=(2, 1445, 711.5, (1492, 680), (1503, 702)),
        sleep=(2, 1835, 713.5, (1891, 675), (1909, 700)))
    NUT = dict(eat=(1083, 1112, 130, 166), carry=(1112, 1154, 664, 704))       # the acorn

    def opaque(c):
        return abs(c[0] - 13) + abs(c[1] - 17) + abs(c[2] - 18) > 34

    def sample(cell, u, v):
        """(class, the painted colour) at (u, v) sprite px from the cell's anchor, or None off the mouse"""
        r, ax, ay, eye, _ = CELLS[cell]
        got, n = [], 0
        for i in range(6):
            for j in range(6):
                rx, ry = int(ax + (u + (i - 2.5) / 6.4) * SP), int(ay + (v + (j - 2.5) / 6.4) * SP)
                if abs(rx - ax) < 190 and 0 <= rx < RW and ROWS[r][0] <= ry < ROWS[r][1]:
                    c = rpx[rx, ry]
                    if abs(rx - eye[0]) < 10 and abs(ry - eye[1]) < 9 and (sum(c) < 130 or sum(c) > 560):
                        n += 1                          # the painted eye: not a colour of the fur
                    elif opaque(c):
                        n += 1
                        got.append(c)
        if n < MIN:
            return None
        if not got:
            return 'body', FUR
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        c = got[len(got) // 2]
        b = NUT.get(cell)
        if b and b[0] <= ax + u * SP < b[1] and b[2] <= ay + v * SP < b[3] and c[0] - c[2] > 45:
            return 'nut', c
        return ('pink' if c[0] - c[1] > 42 and c[1] - c[2] < 24 else 'hi' if sum(c) > 430 else 'body'), c

    def build(cell, moves=(), eye=True, nut=False):
        """moves: (region, dx, dy) - parts of the pose moved by whole pixels, over the rest of it; nut: with the acorn
        of the pose `carry` in its mouth"""
        g = [[None] * FW for _ in range(FH)]
        src = {}
        _, ax, ay, eyep, nose = CELLS[cell]
        layers = list(moves) + [(lambda u, v: True, 0, 0)]
        for Y in range(FH):
            for X in range(FW):
                u, v = X + 0.5 - OX, Y + 0.5 - (OY + 1)
                for region, dx, dy in layers:
                    if not region(u, v):
                        continue
                    e = sample(cell, u - dx, v - dy)
                    if e:
                        g[Y][X] = e
                        src[X, Y] = (ax + (u - dx) * SP, ay + (v - dy) * SP)
                        break
        for X, Y in list(src):
            if not any((X + i, Y + j) in src for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j):
                g[Y][X] = None
                del src[X, Y]
        for p, cls in ((nose, 'nose'), (eyep, 'pupil' if eye and cell != 'sleep' else 'lid')):
            if p:
                X, Y = min(src, key=lambda q: (src[q][0] - p[0]) ** 2 + (src[q][1] - p[1]) ** 2)
                if cls != 'nose' and (X + 1, Y) not in src and (X - 1, Y) in src:
                    X -= 1                              # never on the outline: there it would melt into the night
                g[Y][X] = (cls, None)
        if nut:
            for Y in range(FH):
                for X in range(FW):
                    e = sample('carry', X + 0.5 - OX, Y + 0.5 - (OY + 1))
                    if e and e[0] == 'nut':
                        g[Y][X] = e
        return g

    # the parts of the poses (sprite px from the anchor)
    head = lambda u, v: u > 2.0 and v < -3.0
    head_up = lambda u, v: u > -0.5 and v < -5.0
    forepaws = lambda u, v: u > 1.0 and v > -2.0
    tex = [
        ('sit', build('sit')), ('sit_blink', build('sit', eye=False)),
        ('sniff', build('sniff')), ('sniff2', build('sniff', [(head, 0, 1)])),
        ('eat', build('eat')), ('eat2', build('eat', [(head_up, 0, 1)])),
        ('groom', build('groom', eye=False)), ('groom2', build('groom', [(head_up, 0, 1)], eye=False)),
        ('up', build('up')), ('up_blink', build('up', eye=False)), ('flat', build('flat')),
        ('dig', build('dig')), ('dig2', build('dig', [(forepaws, -1, 0)])),
        ('sleep', build('sleep')), ('sleep2', build('sleep', [(lambda u, v: v < -3.0, 0, -1)])),
    ]
    for i in range(4):
        tex.append(('run%d' % i, build('run%d' % i)))
    for i in range(2):
        tex.append(('walk%d' % i, build('walk%d' % i)))
        tex.append(('carry%d' % i, build('walk%d' % i, nut=True)))

    header = """# mouse — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/mouse_ref.png)
sprite mouse
tags creature ground tiny mammal shy
anchor %d %d
palette
PALETTE
end
""" % (OX, OY)
    clips = """
clip idle loop fps=6 : sit*10 sniff sniff2 sniff sit*6 sit_blink sit*4 sniff sniff2 sit*4
clip sniff loop fps=8 : sniff sniff2 sniff sniff2 sit
clip look loop fps=6 : up*8 up_blink up*8 sit*3
clip eat loop fps=8 : eat eat2 eat eat2 eat eat2 eat*4
clip dig loop fps=10 : dig dig2 dig dig2 dig dig2 dig*2 sit*3
clip groom loop fps=8 : groom groom2 groom groom2 groom groom2 groom*3
clip freeze loop fps=4 : flat*8
clip sleep loop fps=2 : sleep*3 sleep2*3
clip walk loop fps=9 speed=14 : walk0 walk1
clip carry loop fps=9 speed=14 : carry0 carry1
clip run loop fps=16 speed=48 : run0 run1 run2 run3
"""
    profile = """creature
  move ground
  lane 0.6
  speed walk=14 run=48
  anim idle=idle move=walk|walk|walk|carry run=run look=look|sniff alert=look eat=eat|eat|dig sniff=sniff groom=groom freeze=freeze rest=sleep
  intents forage=6 wander=4 hide=3 groom=1 rest=0.5 leave=2
  homes log bush hollow
  fear 0.8
  curiosity 0.6
  size tiny
  point head 5 -4
end
end
"""
    emit_textured(out, header, tex, dict(body=(22, ''), hi=(4, ''), pink=(6, ''), nut=(3, '')),
                  dict(pupil=('e', '080607'), lid=('l', '38271b'), nose=('N', '7a3a3c')), clips, profile)


# ==========================================================================
# FROG
# ==========================================================================

FROG_HEAD = '''# frog (toad) — generated by tools/sketch_rig.py
sprite frog
tags creature ground small amphibian
anchor 7 10
palette
  b 5e6a3a ~6
  a 44502a ~5
  d 2c341c ~3
  B 5e6a3a ~5 z+1
  A 44502a ~4 z+1
  D 2c341c ~3 z+1
  c 8a8a5a ~3
  q b0ac80 z+1
  E d8a838 glow
  e 0a0806
end
'''

FROG_TAIL = '''
creature
  move ground
  lane 0.65
  speed walk=10 run=26
  anim idle=idle move=hop run=hop look=idle eat=croak
  intents wander=3 rest=4 leave=1
  homes stone log
  fear 0.4
  curiosity 0.2
  size small
  point head 3 -6
end
end
'''


def frog_parts(pose):
    p = dict(by=7.0, croak=0.0, eye=1, legs='sit', bang=-0.1)
    p.update(pose)
    by = p['by']
    parts = [E(7.0, by, 4.8, 3.0, p['bang'], 'bad', 0.1)]
    parts.append(E(10.4, by - 0.8, 2.6, 2.0, 0.1, 'bad'))
    parts.append(E(10.0, by - 2.6, 1.4, 1.2, 0, 'bad'))
    if p['croak'] > 0:
        parts.append(E(11.6, by + 1.4, 1.2 + p['croak'], 1.0 + p['croak'] * 0.8, 0, 'qqc'))
    else:
        parts.append(E(10.8, by + 0.8, 1.8, 0.8, 0, 'ccc'))
    if p['legs'] == 'sit':
        parts.append(E(4.2, by + 2.0, 3.0, 1.5, 0, 'BAD'))
        parts.append(C(10.8, by + 1.4, 11.4, 9.6, 0.7, 0.6, 'BAD'))
    else:
        parts.append(C(4.0, by + 1.0, 0.4, by + 3.0, 1.0, 0.7, 'BAD'))
        parts.append(C(11.0, by + 1.0, 13.0, by + 2.4, 0.7, 0.6, 'BAD'))
    if p['eye']:
        parts += [P(10, round(by - 3), 'E'), P(11, round(by - 3), 'e')]
    else:
        parts.append(P(10, round(by - 3), 'd'))
    for (x, y) in ((5, by - 1), (8, by - 2), (6, by + 1)):
        parts.append(P(x, round(y), 'd'))
    return parts


def frog(out):
    out.append(FROG_HEAD)
    poses = [
        ('sit', {}),
        ('sit_blink', dict(eye=0)),
        ('croak1', dict(croak=0.8)),
        ('croak2', dict(croak=1.6)),
        ('hop0', dict(by=5.6, legs='jump', bang=-0.35)),
        ('hop1', dict(by=4.6, legs='jump', bang=0.0)),
    ]
    for name, pose in poses:
        emit_frame(out, name, frog_parts(pose), 15, 11)
    out.append('''
clip idle loop fps=4 : sit*20 sit_blink sit*12 croak1 croak2 croak1 croak2 croak1 sit*10
clip croak loop fps=6 : croak1 croak2 croak1 croak2 sit*4
clip hop loop fps=8 speed=20 : sit hop0 hop1 hop0
''')
    out.append(FROG_TAIL)


# ==========================================================================
# SNAIL, BEETLE, MOTH, BAT, EYES, FOREST SPIRIT
# ==========================================================================

SMALL = '''# small creatures — generated by tools/sketch_rig.py
'''


def snail(out):
    out.append('''sprite snail
tags creature ground tiny slow
anchor 7 7
palette
  h 8a6a44 ~5 z+1
  H 6a4e30 ~4 z+1
  j 3e2c1a ~3 z+1
  s 241a10 z+1
  m 8a8c84 ~4
  M 6a6c66 ~3
  K 4a4c48 ~2
  o 20201e
end
''')
    def parts(stretch=0.0, hide=False, eyes=1.0):
        ps = []
        if not hide:
            ps.append(C(1.5 - stretch, 6.4, 12.0 + stretch, 6.4, 1.1, 1.2, 'mMK'))
            ps.append(C(11.0 + stretch, 5.6, 12.2 + stretch, 5.6 - 2.6 * eyes, 0.45, 0.35, 'mMK'))
            ps.append(C(10.4 + stretch, 5.8, 10.8 + stretch, 5.8 - 2.0 * eyes, 0.45, 0.35, 'MKK'))
            ps.append(P(round(12.4 + stretch), round(5.6 - 2.8 * eyes), 'o'))
        else:
            ps.append(C(3.0, 6.6, 9.6, 6.6, 0.9, 0.9, 'MKK'))
        ps.append(E(6.4, 3.8, 3.6, 3.2, 0, 'hHj'))
        for (x, y) in ((6, 2), (7, 3), (7, 4), (6, 5), (5, 4), (5, 3)):
            ps.append(P(x, y, 's'))
        return ps
    for name, kw in (('crawl0', {}), ('crawl1', dict(stretch=1.0)), ('look', dict(eyes=1.3)),
                     ('hide', dict(hide=True))):
        emit_frame(out, name, parts(**kw), 15, 8)
    out.append('''
clip idle loop fps=2 : crawl0*6 look*4
clip crawl loop fps=2 speed=1.5 : crawl0 crawl1
clip hide loop fps=1 : hide
creature
  move ground
  lane 0.8
  speed walk=1.5 run=1.5
  anim idle=idle move=crawl run=crawl freeze=hide alert=hide
  intents wander=6 rest=2
  fear 0.2
  size tiny
end
end
''')


def beetle(out):
    out.append('''sprite beetle
tags creature ground tiny insect
anchor 4 5
palette
  b 3c4a5a ~6 z+1
  a 263040 ~4 z+1
  d 141a24 ~2 z+1
  l 1a1c20
  w 8aa0b8 glow
end
''')
    def parts(step):
        ps = []
        for i, x in enumerate((2, 4, 6)):
            dx = step if i % 2 == 0 else -step
            ps.append(P(x + dx, 5, 'l'))
        ps += [E(4.0, 3.0, 3.0, 1.8, 0, 'bad'), E(7.4, 3.4, 1.0, 1.0, 0, 'bad'), P(3, 2, 'w')]
        return ps
    emit_frame(out, 'crawl0', parts(0), 9, 6)
    emit_frame(out, 'crawl1', parts(1), 9, 6)
    out.append('''
clip idle loop fps=1 : crawl0
clip crawl loop fps=8 speed=5 : crawl0 crawl1
creature
  move ground
  lane 0.75
  speed walk=5 run=9
  anim idle=idle move=crawl run=crawl
  intents wander=8 leave=1
  fear 0.1
  size tiny
end
end
''')


def moth(out):
    out.append('''sprite moth
tags creature air tiny insect
anchor 6 4
palette
  b b8ae98 ~6 z+1
  a 98907c ~5 z+1
  d 6a6456 ~3 z+1
  k 3a3630 z+1
end
''')
    def parts(k):
        ps = []
        if k == 0:
            ps += [E(4.4, 1.8, 1.6, 2.2, 0.3, 'bad'), E(7.6, 1.8, 1.6, 2.2, -0.3, 'bad')]
        elif k == 1:
            ps += [E(3.6, 3.4, 2.6, 1.6, 0.3, 'bad'), E(8.4, 3.4, 2.6, 1.6, -0.3, 'bad')]
        else:
            ps += [E(4.0, 5.0, 2.2, 1.4, -0.4, 'bad'), E(8.0, 5.0, 2.2, 1.4, 0.4, 'bad')]
        ps.append(C(6.0, 2.4, 6.0, 5.6, 0.6, 0.5, 'kkk'))
        return ps
    for k in range(3):
        emit_frame(out, 'flap%d' % k, parts(k), 13, 8)
    out.append('''
clip idle loop fps=14 : flap0 flap1 flap2 flap1
clip fly loop fps=14 speed=12 : flap0 flap1 flap2 flap1
creature
  move air
  speed walk=10 run=18
  anim idle=idle move=fly run=fly
  intents wander=6 follow=3 leave=1
  attracted glow
  fear 0.1
  size tiny
end
end
''')


def bat(out):
    out.append('''sprite bat
tags creature air small mammal
anchor 10 5
palette
  b 3a3438 ~3 z+1
  a 2a2428 ~2 z+1
  d 1a1618 z+1
  m 46383c ~3 z+1
  e c8a050 glow
end
''')
    def parts(k):
        wy = (-3.6, 0.0, 3.0)[k]
        ps = [
            C(10.0, 4.6, 1.0, 4.6 + wy, 1.6, 0.6, 'mad', 0.3),
            C(10.0, 4.6, 19.0, 4.6 + wy, 1.6, 0.6, 'mad', 0.3),
            C(5.0, 4.6 + wy * 0.5, 2.0, 5.6 + wy, 0.9, 0.5, 'mad', 0.4),
            C(15.0, 4.6 + wy * 0.5, 18.0, 5.6 + wy, 0.9, 0.5, 'mad', 0.4),
            E(10.0, 5.0, 1.8, 2.2, 0, 'bad'),
            C(9.0, 3.0, 8.6, 1.4, 0.5, 0.3, 'bad'), C(11.0, 3.0, 11.4, 1.4, 0.5, 0.3, 'bad'),
            P(9, 4, 'e'), P(11, 4, 'e'),
        ]
        return ps
    for k in range(3):
        emit_frame(out, 'flap%d' % k, parts(k), 21, 10)

    # --- hanging upside down: the anchor = the little claws at the top (they attach to the line under a branch) ---
    def hang(breath=0.0, look=0, wings=0.0, flip=0.0):
        cx = 6.0
        ps = [P(5, 0, 'd'), P(7, 0, 'd'), C(5.4, 0.6, 5.8, 2.4, 0.4, 0.4, 'ddd'), C(6.8, 0.6, 6.4, 2.4, 0.4, 0.4, 'ddd')]
        if wings > 0:
            # spread wings (stretching / transition when landing)
            ps.append(C(cx, 3.0, cx - 4.4 * wings - 1.0, 8.0 - 3.0 * flip, 1.2, 0.6, 'mad', 0.3))
            ps.append(C(cx, 3.0, cx + 4.4 * wings + 1.0, 8.0 - 3.0 * flip, 1.2, 0.6, 'mad', 0.3))
        ps.append(E(cx, 5.4, 2.4 + breath * 0.3, 3.4, 0, 'mad', 0.15))     # folded wings around the body
        ps.append(E(cx, 5.6, 1.6, 2.6, 0, 'bad'))
        hx = cx + look * 0.6
        ps.append(E(hx, 9.4, 1.7, 1.5, 0, 'bad'))                          # head down
        ps += [C(hx - 0.8, 10.4, hx - 1.4, 12.4, 0.5, 0.3, 'bad'), C(hx + 0.8, 10.4, hx + 1.4, 12.4, 0.5, 0.3, 'bad')]
        ps += [P(round(hx - 0.6), 9, 'e'), P(round(hx + 0.8), 9, 'e')]
        return ps
    for name, kw in (('hang0', {}), ('hang1', dict(breath=1.0)), ('hang_l', dict(look=-1)), ('hang_r', dict(look=1)),
                     ('hang_stretch', dict(wings=1.0)), ('land0', dict(wings=1.2, flip=1.0)), ('land1', dict(wings=0.8, flip=0.5))):
        emit_frame(out, name, hang(**kw), 14, 14, at=(6, 0))
    out.append('''
clip idle loop fps=12 : flap0 flap1 flap2 flap1
clip fly loop fps=12 speed=34 : flap0 flap1 flap2 flap1
clip hang loop fps=4 : hang0*10 hang1*4 hang0*8 hang_l*6 hang0*4 hang_r*6 hang0*6 hang_stretch*3 hang1*3 hang0*4
clip land once fps=8 : land0 land1 hang_stretch hang0
clip takeoff once fps=10 : hang0 hang_stretch land1 land0
creature
  move air perch
  speed walk=24 run=40
  anim idle=idle move=fly run=fly hang=hang land=land takeoff=takeoff
  intents wander=4 roost=6 leave=2
  fear 0.2
  size small
  rare 1
end
end
''')


def eyes(out):
    out.append('''sprite eyes
tags creature hidden eyes tiny
anchor 4 1
palette
  E e8b84a glow
  G 9ae070 glow
  e 0a0806 glow
  h 6a5022 glow
  x 0a0a0a
end
''')
    frames = {
        'open':   ['EE...EE', 'EE...EE'],
        'look_l': ['eE...eE', 'EE...EE'],
        'look_r': ['Ee...Ee', 'EE...EE'],
        'half':   ['hh...hh', 'EE...EE'],
        'closed': ['.......', 'hh...hh'],
        'none':   ['x......', '.......'],
    }
    for name, rows in frames.items():
        out.append('frame %s at 3 1' % name)
        for r in rows:
            out.append('|' + r)
        out.append('')
    out.append('''
clip idle loop fps=6 : open*14 half closed half open*10 look_l*6 open*4 look_r*6 open*4
clip blink once fps=10 : open half closed half open
clip appear once fps=6 : none closed half open
clip vanish once fps=6 : open half closed none
clip look loop fps=4 : look_l*6 open*2 look_r*6 open*2
creature
  move hidden
  anim idle=idle look=look appear=appear vanish=vanish
  intents watch=6 follow=3 vanish=2
  homes bush hollow log
  size tiny
  point head 0 0
end
end
''')


def spirit(out):
    """Forest spirit — a mossy creature with lantern eyes (rare, mildly fantasy)."""
    out.append('''sprite spirit
tags creature ground small fantasy rare glow
anchor 8 15
palette
  b 3e6a46 ~8
  a 2a4e34 ~6
  d 1a3424 ~4
  B 4e7a50 ~6 z+1
  A 2e5638 ~5 z+1
  D 1a3424 ~3 z+1
  l 6a9a4a ~6 z+2
  L 3e6a30 ~4 z+2
  k 4a3a2a z+2
  E 9ae8d8 glow
  q 6ad0b0 glow
  e 0a1210
end
''')
    def parts(squash=0.0, blink=False, step=0, look=0):
        ps = [
            C(6.0 + step, 12.0, 5.6 + step, 15.0, 0.8, 0.7, 'aad'),
            C(10.0 - step, 12.0, 10.4 - step, 15.0, 0.8, 0.7, 'aad'),
            E(8.0, 9.0 + squash * 0.5, 5.4 + squash * 0.5, 4.8 - squash * 0.6, 0, 'bad', 0.55),
            E(8.0, 9.6, 4.2, 3.6, 0, 'BAD', 0.4),
            C(8.0, 4.6 + squash, 8.4, 2.0 + squash, 0.4, 0.3, 'kkk'),
            C(8.4, 2.4 + squash, 12.0, 0.8 + squash, 1.4, 0.6, 'lLL'),
        ]
        ey = round(8.6 + squash * 0.5)
        if blink:
            ps += [P(6 + look, ey, 'd'), P(10 + look, ey, 'd')]
        else:
            ps += [P(6 + look, ey, 'E'), P(10 + look, ey, 'E'), P(6 + look, ey + 1, 'q'), P(10 + look, ey + 1, 'q')]
        ps += [P(4, 11, 'q'), P(12, 9, 'q')]
        return ps
    for name, kw in (('idle0', {}), ('idle1', dict(squash=0.8)), ('blink', dict(blink=True)),
                     ('walk0', dict(step=1)), ('walk1', dict(step=-1, squash=0.5)),
                     ('look_l', dict(look=-1)), ('look_r', dict(look=1))):
        emit_frame(out, name, parts(**kw), 16, 16)
    out.append('''
clip idle loop fps=3 : idle0*4 idle1*3 idle0*4 idle1*3 blink idle0*2 look_l*4 idle0 look_r*4
clip walk loop fps=6 speed=8 : walk0 idle0 walk1 idle1
clip look loop fps=3 : look_l*4 idle0 look_r*4 idle0
creature
  move ground
  lane 0.4
  speed walk=8 run=12
  anim idle=idle move=walk run=walk look=look
  intents wander=4 look=4 hide=2 leave=2
  homes bush hollow
  fear 0.3
  curiosity 0.9
  size small
  rare 1
  point head 0 -6
end
end
''')


# ==========================================================================
# QUADRUPEDS — shared skeleton (badger, boar, wildcat)
# ==========================================================================

QUAD_KEYS = 'bad BAD gfF cCa kKK jJJ'


def jointed_leg(L, r0, r1, keys, hoofkeys, k):
    """A leg in two segments (hip -> knee/hock -> foot): L = (hx, hy, kx, ky, fx, fy)."""
    hx, hy, kx, ky, fx, fy = L
    rk = (r0 + r1) * 0.5
    return [C(hx, hy, kx, ky, r0 * k, rk, keys),
            C(kx, ky, fx, fy, rk * 0.9, r1, keys),
            C(kx + (fx - kx) * 0.55, ky + (fy - ky) * 0.55, fx, fy, r1 * 1.05, r1, hoofkeys)]


def leg_ik(hip, foot, l1, l2, bend):
    """Two-bone leg: the knee for a hip and a foot; bend +1 = joint in front of the line (fore knee),
    -1 = behind it (hind hock). A foot out of reach is pulled in."""
    dx, dy = foot[0] - hip[0], foot[1] - hip[1]
    d = math.hypot(dx, dy)
    if d > l1 + l2 - 0.3:
        s = (l1 + l2 - 0.3) / d
        dx, dy, d = dx * s, dy * s, l1 + l2 - 0.3
    a = (l1 * l1 - l2 * l2 + d * d) / (2 * d)
    h = math.sqrt(max(0.0, l1 * l1 - a * a))
    ux, uy = dx / d, dy / d
    kx, ky = hip[0] + ux * a + bend * uy * h, hip[1] + uy * a - bend * ux * h
    return (hip[0], hip[1], kx, ky, hip[0] + dx, hip[1] + dy)


def _keys(s, ks):
    """Value at s of keyframes [(s0, v0), (s1, v1) ...] with eased (cosine) steps between them."""
    for (s0, v0), (s1, v1) in zip(ks, ks[1:]):
        if s <= s1:
            t = 0.0 if s1 == s0 else (s - s0) / (s1 - s0)
            t = 0.5 - 0.5 * math.cos(math.pi * t)
            return v0 + (v1 - v0) * t
    return ks[-1][1]


def quad_gallop(c, phase, ground, lens, offs, land, push, swing, stance=0.36):
    """Legs of a gallop at phase 0..1 (2-segment legs). offs = each leg's phase offset (a rotary gallop:
    the legs of a pair land one after the other, not together). On the ground a foot sweeps from the landing
    angle `land` back to the push-off angle `push` (angles from straight down, + = forward). In the air the
    leg is driven by angle + extension keyframes `swing[front]` = [(s, angle, extension) ...] around the hip:
    it leaves the ground STRAIGHT (the push-off), folds as it swings forward under the body, then reaches out
    straight again to land. Returns (legs, body bob)."""
    legs = {}
    bob = -1.4 * math.sin(2 * math.pi * (phase + 0.1))
    for k, (hx_, hy_) in c['hips'].items():
        q = (phase + offs[k]) % 1.0
        front = k[1] == 'f'
        l1, l2 = lens[front]
        hip = (hx_, hy_ + bob)
        hh = ground - hip[1]
        xl, xp = hh * math.tan(land[front]), hh * math.tan(push[front])
        if q < stance:                             # on the ground, sweeping back under the body
            t = q / stance
            fx, fy = hip[0] + xl + (xp - xl) * t, ground
        else:                                      # in the air: angle + extension around the hip
            t = (q - stance) / (1 - stance)
            full = l1 + l2
            el = min(1.0, math.hypot(xl, hh) / full)       # the extension at landing / push-off, so the
            ep = min(1.0, math.hypot(xp, hh) / full)       # air path joins the ground path without a jump
            ks = [(0.0, push[front], ep)] + list(swing[front]) + [(1.0, land[front], el)]
            a = _keys(t, [(s_, a_) for s_, a_, _ in ks])
            e = _keys(t, [(s_, e_) for s_, _, e_ in ks])
            fx, fy = hip[0] + e * full * math.sin(a), min(ground, hip[1] + e * full * math.cos(a))
        legs[k] = leg_ik(hip, (fx, fy), l1, l2, 1 if front else -1)
    return legs, bob


def quad(c, pose):
    """A generic quadruped facing right. c = species configuration, pose = changes."""
    p = dict(c)
    p.update(pose)
    parts = []
    hx, hy, ha = p['hx'], p['hy'], p['hang']
    ca, sa = math.cos(ha), math.sin(ha)
    if p.get('tail'):
        parts += chain(p['tail'], p['trad'], p.get('tailkeys', 'gfF'), p.get('tailfuzz', 0.3))
    for t in p.get('tailextra', []):
        parts.append(t)
    lr0, lr1 = p['legr']
    for k in ('ff', 'fh'):
        L = p['legs'].get(k)
        if L and len(L) == 6:
            parts += jointed_leg(L, lr0, lr1, p.get('farlegkeys', 'gfF'), 'jJJ', 1.0)
        elif L:
            x0, y0, x1, y1 = L
            parts.append(C(x0, y0, x1, y1, lr0, lr1, p.get('farlegkeys', 'gfF')))
            parts.append(C(x0 + (x1 - x0) * 0.6, y0 + (y1 - y0) * 0.6, x1, y1, lr1 * 1.05, lr1, 'jJJ'))
    ex, ey, el, er = p['ear']
    if p.get('earkind') == 'round':
        parts.append(E(hx + ex + 1.2, hy + ey, er, er, 0, 'gfF'))
    else:
        parts.append(C(hx + ex + 1.2, hy + ey, hx + ex + 1.6, hy + ey - el, er, 0.4, 'gfF'))
    if p.get('smooth'):
        # body and neck as one piece: a single outline, no seams between the ellipses
        shapes = [E(*b) for b in p['body']]
        if p.get('neck'):
            x0, y0, x1, y1, r0, r1 = p['neck']
            shapes.append(C(x0, y0, x1, y1, r0, r1))
        parts.append(Merge(shapes, 'bad', p.get('fuzz', 0.1)))
    else:
        for b in p['body']:
            parts.append(E(*b, keys='bad', fuzz=p.get('fuzz', 0.1)))
    if p.get('chest'):
        parts.append(E(*p['chest'], keys='cCa', fuzz=0.2))
    for e in p.get('bodyextra', []):
        parts.append(e)
    if p.get('neck') and not p.get('smooth'):
        x0, y0, x1, y1, r0, r1 = p['neck']
        parts.append(C(x0, y0, x1, y1, r0, r1, 'bad', p.get('fuzz', 0.1)))
    hk = p.get('headkeys', 'bad')
    parts.append(E(hx, hy, p['hrx'], p['hry'], ha, hk))
    sl, sr0, sr1 = p['snout']
    sx0, sy0 = hx + p['hrx'] * 0.3 * ca, hy + 0.7 + p['hrx'] * 0.3 * sa
    tx, ty = hx + (p['hrx'] + sl) * ca, hy + 1.0 + (p['hrx'] + sl) * sa
    parts.append(C(sx0, sy0, tx, ty, sr0, sr1, p.get('snoutkeys', hk)))
    if p.get('headextra'):
        parts += p['headextra'](hx, hy, ha, tx, ty)
    for k in ('nf', 'nh'):
        L = p['legs'].get(k)
        if L and len(L) == 6:
            parts += jointed_leg(L, lr0, lr1, p.get('legkeys', 'BAD'), 'kKK', 1.1)
        elif L:
            x0, y0, x1, y1 = L
            parts.append(C(x0, y0, x1, y1, lr0 * 1.1, lr1, p.get('legkeys', 'BAD')))
            parts.append(C(x0 + (x1 - x0) * 0.6, y0 + (y1 - y0) * 0.6, x1, y1, lr1 * 1.1, lr1, 'kKK'))
    if p.get('earkind') == 'round':
        parts.append(E(hx + ex, hy + ey, er, er, 0, p.get('earkeys', 'BAD')))
    else:
        tip = p.get('eartip', 0.4)
        lean = p.get('earlean', -0.4)
        parts.append(C(hx + ex, hy + ey, hx + ex + lean, hy + ey - el, er, tip, p.get('earkeys', 'BAD')))
        if p.get('earinner'):
            # light inner ear
            parts.append(C(hx + ex + 0.2, hy + ey - 0.4, hx + ex + lean + 0.1, hy + ey - el * 0.75,
                           er * 0.45, tip * 0.5, p['earinner']))
    ox, oy = hx + p['hrx'] * 0.35 * ca + 0.5 * sa, hy - 0.6 + p['hrx'] * 0.35 * sa
    if p.get('bigeye'):
        # big dark 2×2 eye with a white highlight; closed = a content little arc
        ix, iy = round(ox), round(oy)
        if p.get('eye', 1):
            parts += [P(ix, iy, 'e'), P(ix + 1, iy, 'e'), P(ix, iy + 1, 'e'), P(ix + 1, iy + 1, 'e'), P(ix, iy, 'w')]
        else:
            parts += [P(ix, iy + 1, 'd'), P(ix + 1, iy + 1, 'd')]
        if p.get('brow'):
            parts.append(P(ix, iy - 1, p['brow']))
    elif p.get('eye', 1):
        if p.get('eyeshine'):
            parts += [P(round(ox), round(oy), 'E'), P(round(ox) + 1, round(oy), 'e')]
        else:
            parts += [P(round(ox), round(oy), 'e'), P(round(ox) + 1, round(oy), 'w')]
    else:
        parts.append(P(round(ox), round(oy), 'd'))
    parts.append(P(round(tx + 0.6 * ca), round(ty + 0.3), 'n'))
    return parts


def quad_walk(c, phase, swing=0.38, lift=1.3, bobamt=0.4, ground=None):
    G = ground if ground is not None else c['G']
    bob = abs(math.sin(phase)) * bobamt
    legs = {}
    for k, off in (('nf', 0.0), ('ff', math.pi), ('nh', math.pi), ('fh', 0.0)):
        hx_, hy_ = c['hips'][k]
        fx, fy = legs_walk(phase + off, hx_, hy_ - bob, G, G - hy_, swing, lift)
        legs[k] = (hx_, hy_ - bob, fx, fy)
    body = [(b[0], b[1] - bob) + tuple(b[2:]) for b in c['body']]
    pose = dict(legs=legs, body=body, hy=c['hy'] - bob)
    if c.get('neck'):
        n = c['neck']
        pose['neck'] = (n[0], n[1] - bob, n[2], n[3] - bob, n[4], n[5])
    if c.get('chest'):
        ch = c['chest']
        pose['chest'] = (ch[0], ch[1] - bob) + tuple(ch[2:])
    if c.get('tail'):
        tw = math.sin(phase) * 0.5
        pose['tail'] = [(x, y - bob + tw * i * 0.3) for i, (x, y) in enumerate(c['tail'])]
    return pose


def stand_legs(c):
    G = c['G']
    return {k: (x, y, x + (0.3 if k[1] == 'f' else -0.2), G) for k, (x, y) in c['hips'].items()}


def emit_quad(out, header, c, poses, walk_frames, w, h, clips, profile, swing=0.38, lift=1.3, bob=0.4):
    out.append(header)
    base = dict(c)
    base['legs'] = stand_legs(c)
    for name, pose in poses:
        pp = dict(base)
        pp.update(pose)
        emit_frame(out, name, quad(pp, {}), w, h)
    for i in range(walk_frames):
        pp = dict(base)
        pp.update(quad_walk(c, i * 2 * math.pi / walk_frames, swing, lift, bob))
        emit_frame(out, 'walk%d' % i, quad(pp, {}), w, h)
    out.append(clips)
    out.append(profile)


class Moved:
    """A shape moved by (dx, dy), keeping its palette keys and fuzz (for drawing a pose into a bigger canvas)."""
    def __init__(s, a, dx, dy):
        s.a, s.dx, s.dy, s.keys, s.fuzz = a, dx, dy, a.keys, a.fuzz

    def inside(s, x, y):
        return s.a.inside(x - s.dx, y - s.dy)


def moved(parts, dx, dy):
    out = []
    for q in parts:
        if isinstance(q, P):
            out.append(P(q.x + dx, q.y + dy, q.key))
        elif isinstance(q, Clear):
            out.append(Clear(q.e.cx + dx, q.e.cy + dy, q.e.rx, q.e.ry))
        else:
            out.append(Moved(q, dx, dy))
    return out


def badger(out):
    """European badger coloured straight from the painted reference tools/ref/badger_ref.png (painted over the empty
    pixel grid tools/ref/badger_pixgrid.png: 5 x 4 poses), like the rabbit: every sprite pixel is the median of 4 x 4
    samples of the painting, every pose a painted one, the walk (4 frames) too. The variants move a head, the paws or
    a foot by whole pixels; the burrow poses (diving in nose first, coming out head first, backing in with the
    bedding) are painted cut at the ground line and sink by whole pixels, placed so that the body meets the ground
    where the sett's mouth is (as the old shape-built badger did: SETT_DIVE_DX / SETT_RISE_DX / SETT_DIG_DX in
    src/actor.c). The soil flying while it digs a sett is added here. The eye is one dark pixel (in the black stripe),
    the nose a dark pixel on the tip of the snout. The clips and the profile are the old ones (`rest` now lies
    curled up)."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'badger_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 6.0                                  # reference px per sprite px: standing it is 34 px long
    FW, FH, OX, OY = 50, 28, 28, 26           # frame size and anchor (the bottom row of the feet)
    MIN = 6
    CELLS = ['stand', 'sniff', 'look', 'sit', 'scratch',
             'walk0', 'walk1', 'walk2', 'walk3', 'dig',
             'kick', 'dive_a', 'dive_b', 'rise_a', 'rise_b',
             'rake', 'haul0', 'haul1', 'backin', 'sleep']
    GROUND = (227, 492, 761, 1040)            # the feet's bottom (and the ground line) in every row of the painting
    BAND = ((0, 300), (300, 560), (560, 840), (840, RH))
    # the painted eyes (reference px, the glint in the middle of the black stripe); none in the burrow poses that
    # show only the rump; 'sleep' has them shut
    EYE = dict(stand=(215, 157.5), sniff=(481.8, 203.8), look=(770.5, 113), sit=(1040.5, 101.8),
               scratch=(1307.5, 107.5), walk0=(218, 433), walk1=(496, 433), walk2=(776, 433), walk3=(1056, 433),
               dig=(1332.5, 465.8), kick=(228, 706), rise_a=(1025, 724.5), rise_b=(1312.5, 699.5),
               rake=(195, 990), haul0=(481.8, 969.5), haul1=(761, 969.5), backin=(1027, 978.5), sleep=(1298, 1021))

    def cell_xy(cell):
        i = CELLS.index(cell)
        return 146.8 + 279.7 * (i % 5), GROUND[i // 5] + 0.5

    EYES = {c: ((x - cell_xy(c)[0]) / SP, (y - cell_xy(c)[1]) / SP) for c, (x, y) in EYE.items()}

    def opaque(c):
        return abs(c[0] - 9) + abs(c[1] - 14) + abs(c[2] - 17) > 24

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the badger: 4 x 4 samples
        over one sprite pixel within the cell (its row and column of the painting: a shifted pose must not pick up
        the neighbour), at least MIN on the badger, their median"""
        ax, gy = cell_xy(cell)
        y0, y1 = BAND[CELLS.index(cell) // 5]
        cx, cy = ax + u * SP, gy + v * SP
        got = []
        for dx in (-0.3, -0.1, 0.1, 0.3):
            for dy in (-0.3, -0.1, 0.1, 0.3):
                rx, ry = int(cx + dx * SP), int(cy + dy * SP)
                if abs(rx - ax) < 139 and 0 <= rx < RW and y0 <= ry < min(y1, RH) and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < MIN:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    def shift(dx, dy):
        """the inverse of moving a region by whole sprite pixels (dy < 0 = up)"""
        return lambda u, v: (u - dx, v - dy)

    ident = lambda u, v: (u, v)

    def build(cell, layers=(), dx=0, sink=0, eye=True):
        """layers: (cls, region, inverse transform) from the top down; the region is tested where the pixel is
        drawn. The rest of the cell is 'body'. dx moves the whole pose by whole pixels; sink > 0 lowers it into the
        ground (whatever comes below the ground line is cut). eye: open (False = shut)."""
        g = [[None] * FW for _ in range(FH)]
        src = [[None] * FW for _ in range(FH)]
        for Y in range(FH):
            for X in range(FW):
                if sink and Y > OY:
                    continue
                u = X + 0.5 - OX - dx
                v = Y + 0.5 - (OY + 1) - sink
                for cls, region, inv in list(layers) + [('body', lambda a, b: True, ident)]:
                    if not region(u, v):
                        continue
                    su, sv = inv(u, v)
                    c = sample(cell, su, sv)
                    if c:
                        g[Y][X] = (cls, c)
                        src[Y][X] = (su, sv)
                    break
        for Y in range(FH):
            for X in range(FW):
                if g[Y][X] and not any(0 <= X + i < FW and 0 <= Y + j < FH and g[Y + j][X + i]
                                       for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                    g[Y][X] = None
                    src[Y][X] = None
        if cell in EYES:
            ex_, ey_ = EYES[cell]
            best, bd = None, 0.7 ** 2
            for Y in range(FH):
                for X in range(FW):
                    if src[Y][X]:
                        d = (src[Y][X][0] - ex_) ** 2 + (src[Y][X][1] - ey_) ** 2
                        if d < bd:
                            best, bd = (X, Y), d
            if best:
                X, Y = best
                g[Y][X] = ('pupil', None) if eye else ('lid', None)
                # the black nose: the tip of the snout, the frontmost pixel near the eye (the snout points down
                # a little, so a few rows below it)
                tip = max(((x, y) for y in range(max(0, Y - 1), min(FH, Y + 5)) for x in range(X + 1, FW) if g[y][x]),
                          key=lambda p: (p[0], -p[1]), default=None)
                if tip:
                    g[tip[1]][tip[0]] = ('nose', None)
        return g

    def moved(region, dx, dy):
        return ('body', region, shift(dx, dy))

    def soil(g, pts):
        """flying soil: (u, v, size) in sprite px from the anchor; size 2 = a lump of two pixels, 1 = a crumb"""
        for i, (u, v, s) in enumerate(pts):
            X, Y = int(round(u)) + OX, int(round(v)) + OY
            for k in range(s):
                if 0 <= X + k < FW and 0 <= Y < FH and not g[Y][X + k]:
                    g[Y][X + k] = ('soil' if (i + k) % 3 else 'soil2', None)
        return g

    def stream(phase, n, spread=1.0):
        """clods thrown back under the belly and out behind the hind legs in an arc; phase 0..1 moves them on"""
        pts = []
        for i in range(n):
            p = (phase + i / n) % 1.0
            u = 8.0 - 36.0 * p * spread
            v = -0.5 - (0.0 if p < 0.4 else 9.0 * math.sin(math.pi * (p - 0.4) / 0.6) * spread)
            pts.append((u, v, 2 if i % 3 == 0 else 1))
        return pts

    # the parts of the painted poses (sprite px from the cell's anchor)
    head_sniff = lambda u, v: u > 5.0 and v > -12.0
    head_look = lambda u, v: u > 6.0 and v < -9.0
    paws_dig = lambda u, v: u > 4.0 and v > -6.0
    feet_kick = lambda u, v: u < -6.0 and v > -8.0
    foot_scratch = lambda u, v: -4.0 < u < 6.0 and -16.0 < v < -6.0
    paws_rake = lambda u, v: u > 3.0 and v > -6.0
    head_rise = lambda u, v: u > 2.0 and v < -4.0
    DIVE_A, DIVE_B, RISE, KICK = 7, 10, -4, -3      # whole-pixel shifts: the body meets the ground at the sett's mouth
    tex = []
    tex.append(('stand', build('stand')))
    tex.append(('stand_blink', build('stand', eye=False)))
    tex.append(('sniff', build('sniff')))
    tex.append(('sniff2', build('sniff', [moved(head_sniff, 0, 1)])))
    tex.append(('look', build('look')))
    tex.append(('dig', build('dig')))
    for i in range(4):
        tex.append(('walk%d' % i, build('walk%d' % i)))
    # digging: the forepaws scrape in turns, the head bobs; a crumb or two flies back (dig), a lot more while it
    # digs a sett (burrow)
    dig_vars = [[], [moved(paws_dig, 1, 0)], [moved(head_sniff, 0, 1)], [moved(paws_dig, -1, 0)]]
    for i in range(4):
        tex.append(('dig%d' % i, soil(build('dig', dig_vars[i]), stream(i / 4.0, 2, 0.6))))
        tex.append(('burrow%d' % i, soil(build('dig', dig_vars[i]), stream(i / 4.0 + 0.05, 7))))
    tex.append(('kick0', soil(build('kick', [moved(feet_kick, 2, 0)], dx=KICK), [(-12, -1, 2), (-15, -2, 1)])))
    tex.append(('kick1', soil(build('kick', dx=KICK), [(-20, -4, 2), (-24, -6, 1), (-26, -2, 2)])))
    tex.append(('sit', build('sit')))
    tex.append(('sit_blink', build('sit', eye=False)))
    tex.append(('scratch0', build('scratch')))
    tex.append(('scratch1', build('scratch', [moved(foot_scratch, 0, 1)])))
    # into the sett nose first: head down at the mouth, the front half under the ground, only the rump, then gone
    tex.append(('dive0', build('sniff', dx=2)))
    tex.append(('dive1', build('dive_a', dx=DIVE_A)))
    tex.append(('dive2', build('dive_b', dx=DIVE_B)))
    tex.append(('dive3', build('dive_b', dx=DIVE_B + 1, sink=4)))
    # out of it head first: the head and shoulders come up (the body still down the tunnel behind), a look round,
    # the forelegs reach out, then the body follows
    tex.append(('rise0', build('rise_a', dx=RISE, sink=4)))
    tex.append(('rise1', build('rise_a', dx=RISE)))
    tex.append(('rise2', build('rise_b', dx=RISE)))
    tex.append(('rise3', build('rise_b', dx=RISE + 2)))
    tex.append(('rise1_blink', build('rise_a', dx=RISE, eye=False)))
    tex.append(('rise1_look', build('rise_a', [moved(head_rise, 0, -1)], dx=RISE)))
    # bedding: raking dry grass to its chest, shuffling backwards with the bundle under its chin, taking it down
    # the sett rump first
    tex.append(('rake0', build('rake')))
    tex.append(('rake1', build('rake', [moved(paws_rake, -1, 0)])))
    for i, c in enumerate(('haul0', 'haul0', 'haul0', 'haul1', 'haul1', 'haul1')):
        tex.append(('haul%d' % i, build(c)))
    tex.append(('backin3', build('haul0')))
    tex.append(('backin2', build('backin', dx=RISE)))
    tex.append(('backin1', build('backin', dx=RISE - 1, sink=3)))
    tex.append(('backin0', build('backin', dx=RISE - 2, sink=6)))
    tex.append(('sleep', build('sleep', eye=False)))
    tex.append(('sleep2', build('sleep', [moved(lambda u, v: u < 4.0 and v < -9.0, 0, -1)], eye=False)))

    # the white stripes and face, and the dry grass of the bundle, get their own palette entries
    def accent(c):
        return c and c[0] + c[1] + c[2] > 470
    def grass(c):
        return c and c[0] > 110 and c[0] - c[2] > 45
    tex = [(name, [[('hi', e[1]) if e and e[0] == 'body' and accent(e[1]) else
                    ('grass', e[1]) if e and e[0] == 'body' and grass(e[1]) else e for e in row] for row in f])
           for name, f in tex]

    header = """# badger — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/badger_ref.png)
sprite badger
tags creature ground medium mammal
anchor %d %d
palette
PALETTE
end
""" % (OX, OY)
    clips = """
clip idle loop fps=5 : stand*16 stand_blink stand*8 look*6 stand*4
clip sniff loop fps=6 : sniff sniff2 sniff sniff2 sniff*2 stand
clip dig loop fps=8 : dig0 dig1 dig2 dig3 dig0 dig1 dig2 dig3 sniff2*3 dig0 dig1 dig2 dig3 sniff*2
clip burrow loop fps=9 : burrow0 burrow1 burrow2 burrow3
clip kick loop fps=7 : kick0 kick1 kick0 kick1 kick0*2
clip look loop fps=4 : look*8 stand_blink look*4
clip sit loop fps=4 : sit*14 sit_blink sit*10
clip scratch loop fps=10 : scratch0 scratch1 scratch0 scratch1 scratch0 scratch1 scratch0 scratch1 sit*4 sit_blink sit*3
clip sleep loop fps=2 : sleep*3 sleep2*3 sleep*3 sleep2*3 sleep*3 sleep2*3
clip dive once fps=7 : stand dive0 dive1 dive2 dive3
clip rise once fps=6 : rise0 rise1 rise1 rise2 rise3 stand
clip peek_up once fps=6 : rise0 rise1
clip peek loop fps=4 : rise1*6 rise1_blink rise1*4 rise1_look*6 rise1*3
clip sink once fps=6 : rise1 rise0
clip rake loop fps=5 : rake0 rake1 rake0 rake1 rake0 rake1 sniff*2
clip haul loop fps=7 speed=4 : haul5 haul4 haul3 haul2 haul1 haul0
clip haul_rest loop fps=4 : haul0*6
clip back_in once fps=5 : haul0 backin3 backin2 backin1 backin0
clip walk loop fps=6 speed=9 : walk0 walk1 walk2 walk3
clip run loop fps=10 speed=24 : walk0 walk1 walk2 walk3
"""
    profile = """creature
  move ground
  lane 0.3
  speed walk=9 run=24
  anim idle=idle move=walk run=run look=look eat=dig sniff=sniff alert=look groom=scratch sit=sit rest=sleep
  intents forage=6 wander=4 sniff=4 rest=1 hide=1.5 leave=2 groom=1.5 dig=2.5 bedding=2
  digs sett               # digs its own burrows: clips burrow, kick, dive, rise, peek_up, peek, sink
                          # bedding: rake, haul (backwards), haul_rest, back_in
  shelter rain            # goes under big leaves when it rains
  homes sett log brushwood edge
  fear 0.2
  curiosity 0.4
  size medium
  meets fox               # stops nose to nose with a fox and sniffs it
  point head 12 -11
end
end
"""
    emit_textured(out, header, tex, dict(body=(24, ''), hi=(5, ''), grass=(5, '')),
                  dict(pupil=('e', '0a0a0c'), lid=('l', '1a1a1c'), nose=('N', '0c0c0e'),
                       soil=('o', '7a5a3c'), soil2=('O', '5a4229')), clips, profile)


# --------------------------------------------------------------------------
# texture mapping from a painted reference sheet (used by the boar; the deer has its own copy)
# --------------------------------------------------------------------------

def seg_uv(seg, x, y):
    """(u along, v across / radius) of a point relative to a segment ((x0, y0), (x1, y1), r0, r1)."""
    (x0, y0), (x1, y1), r0, r1 = seg
    vx, vy = x1 - x0, y1 - y0
    L = math.hypot(vx, vy) or 1e-6
    u = ((x - x0) * vx + (y - y0) * vy) / (L * L)
    d = ((x - x0) * -vy + (y - y0) * vx) / L
    r = r0 + (r1 - r0) * min(1.0, max(0.0, u))
    return u, d / max(r, 0.3)


def seg_at(seg, u, v):
    (x0, y0), (x1, y1), r0, r1 = seg
    vx, vy = x1 - x0, y1 - y0
    L = math.hypot(vx, vy) or 1e-6
    r = r0 + (r1 - r0) * min(1.0, max(0.0, u))
    return x0 + vx * u - vy / L * v * r, y0 + vy * u + vx / L * v * r


def seg_map(gseg, sseg):
    return lambda x, y: seg_at(sseg, *seg_uv(gseg, x, y))


class RefSheet:
    """A painted reference: cells of frames on a dark background. cells = {name: (x0, y0, px)}: where the cell's
    sprite pixel (0, 0) starts and how many reference pixels one sprite pixel is. Colours are median-sampled
    (keeps crisp pixel-art detail); off the painted silhouette the nearest painted spot is used."""
    def __init__(s, path, cells, bg=(12, 16, 18), thresh=22):
        from PIL import Image
        here = os.path.dirname(os.path.abspath(__file__))
        full = path if os.path.exists(path) else os.path.join(here, '..', path)
        s.im = Image.open(full).convert('RGB')
        s.px, (s.w, s.h) = s.im.load(), s.im.size
        s.cells, s.bg, s.thresh = cells, bg, thresh

    def opaque(s, c):
        return abs(c[0] - s.bg[0]) + abs(c[1] - s.bg[1]) + abs(c[2] - s.bg[2]) > s.thresh

    def sample(s, cell, X, Y, reach=2.8):
        x0, y0, P_ = s.cells[cell]
        rads = [0.0] + [0.7 * k for k in range(1, int(reach / 0.7) + 1)]
        for rad in rads:
            for ang in ((0,) if rad == 0 else range(0, 360, 45)):
                cx = x0 + (X + rad * math.cos(math.radians(ang))) * P_
                cy = y0 + (Y + rad * math.sin(math.radians(ang))) * P_
                got = []
                for ddx in (-1, 0, 1):
                    for ddy in (-1, 0, 1):
                        rx, ry = int(cx + ddx * P_ * 0.2), int(cy + ddy * P_ * 0.2)
                        if 0 <= rx < s.w and 0 <= ry < s.h and s.opaque(s.px[rx, ry]):
                            got.append(s.px[rx, ry])
                if len(got) >= 5:
                    got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
                    return got[len(got) // 2]
        return None


def textured_frame(parts_list, w, h):
    """Render the parts (their order = the depth inside the sprite) and colour every pixel from its owner's
    reference mapping: part.cls (depth class), part.src(x, y) -> (X, Y) in part.cell of part.sheet, or
    part.src None = a special key (eye, glow ...)."""
    owner = [[None] * w for _ in range(h)]
    render(parts_list, w, h, 0.0, (w / 2, h / 2), 1, owner)
    out = [[None] * w for _ in range(h)]
    for y in range(h):
        for x in range(w):
            oi = owner[y][x]
            if oi is None:
                continue
            part = parts_list[oi]
            if part.src is None:
                out[y][x] = (part.cls, None)
                continue
            X, Y = part.src(x + 0.5, y + 0.5)
            out[y][x] = (part.cls, part.sheet.sample(part.cell, X, Y, getattr(part, 'reach', 2.8)))
    return out


def emit_textured(out, header, tex, classes, specials, clips, profile):
    """Quantize every class's colours to its own small palette (median cut), write palette + frames.
    classes = {cls: (colours, ' z+N')}, specials = {cls: (key, 'hex [opts]')}; header has a PALETTE line."""
    from PIL import Image
    taken = {k for k, _ in specials.values()}
    pool = iter(k for k in 'abcdfghijklmoprstuvxyzABCDFGHIJKLMNOPQRSTUVWXYZ0123456789' if k not in taken)
    keymap, lines = {}, []
    for cls, (ncol, z) in classes.items():
        cols = [e[1] for _, f in tex for row in f for e in row if e and e[0] == cls and e[1]]
        if not cols:
            continue
        im = Image.new('RGB', (len(cols), 1))
        im.putdata(cols)
        q = im.quantize(colors=ncol, method=Image.Quantize.MEDIANCUT)
        pal = q.getpalette()[:3 * ncol]
        ncol = min(ncol, len(pal) // 3)           # fewer different colours than asked for
        keymap[cls] = []
        for i in range(ncol):
            c = tuple(pal[3 * i:3 * i + 3])
            k = next(pool)
            keymap[cls].append((c, k))
            lines.append('  %s %02x%02x%02x%s' % (k, c[0], c[1], c[2], z))
    for cls, (k, spec) in specials.items():
        lines.append('  %s %s' % (k, spec))

    def nearest(cls, c):
        if c is None:
            c = keymap[cls][len(keymap[cls]) // 2][0]
        return min(keymap[cls], key=lambda e: (e[0][0] - c[0]) ** 2 + (e[0][1] - c[1]) ** 2 + (e[0][2] - c[2]) ** 2)[1]

    out.append(header.replace('PALETTE', '\n'.join(lines)))
    for name, f in tex:
        out.append('frame %s' % name)
        for row in f:
            out.append('|' + ''.join('.' if e is None else specials[e[0]][0] if e[0] in specials else nearest(e[0], e[1])
                                     for e in row).rstrip('.').ljust(1, '.'))
        out.append('')
    out.append(clips)
    out.append(profile)


def boar(out):
    """Wild boar — one sculpted silhouette (like the deer): a high bristly shoulder hump sloping down to the
    rump, a deep chest, short slim legs, a wedge-shaped head with a flat nose disc, tusks curving up, small
    erect ears. Dark grey-brown, a black bristle mane along the spine, a pale moonlit rim on the back."""
    FW, FH = 56, 36
    G = 35.4
    PIV = (26.0, 16.0)             # the torso pitches around this point
    HP = (41.0, 12.0)              # where the head sits on the body (moves with it)

    def rot(px, py, cx, cy, ang):
        c_, s_ = math.cos(ang), math.sin(ang)
        dx, dy = px - cx, py - cy
        return cx + dx * c_ - dy * s_, cy + dx * s_ + dy * c_

    TORSO = [(9.0, 15.0),   # rump, by the tail
             (11.4, 11.4),  # croup
             (17.0, 10.2),
             (23.0, 8.4),   # the back rises to the hump
             (29.0, 6.4),
             (33.6, 5.4),   # shoulder hump (the mane stands up here)
             (37.8, 6.4),
             (41.0, 9.2),   # nape
             (43.0, 14.0),
             (42.2, 19.6),  # jowl / throat
             (39.6, 23.8),  # chest
             (33.0, 25.4),  # belly
             (24.0, 25.2),
             (17.6, 24.4),  # flank
             (13.6, 25.0),  # thigh
             (9.6, 22.8),   # buttock
             (8.2, 18.6)]
    HEAD = [(-1.5, -3.6),   # behind the ears
            (3.4, -2.8),    # forehead
            (8.8, 0.6),     # bridge of the snout
            (12.8, 4.4),
            (13.9, 6.4),    # nose disc
            (13.6, 8.6),
            (11.4, 8.9),    # chin
            (7.2, 9.8),     # lower jaw
            (3.2, 10.2),    # jowl
            (-0.8, 9.2),    # throat
            (-2.6, 5.0)]
    HIPS = dict(nf=(37.0, 21.0), ff=(38.6, 21.0), nh=(14.6, 21.0), fh=(12.8, 21.0))
    LENS = {True: (7.2, 8.0), False: (7.8, 8.0)}
    EYE = (5.0, 1.4)               # in head coordinates
    GS = {}                        # geometry of the reference pose (stand)
    # the painted reference: 6 x 2 cells of 58 x 38 sprite px (the grid tools/ref/boar_grid.png, painted over);
    # one sprite px = 4 * 1.52 reference px, the stand cell fitted at (8, 6)
    REFS = RefSheet('tools/ref/boar_ref.png', {'stand': (8.0, 126.0 + 6.0, 4 * 1.52)})

    def tf(dy, pitch):
        def f(x, y):
            x, y = rot(x, y, PIV[0], PIV[1], pitch)
            return x, y + dy
        return f

    def hips(dy=0.0, pitch=0.0):
        t = tf(dy, pitch)
        return {k: t(*v) for k, v in HIPS.items()}

    def ik_legs(feet, dy=0.0, pitch=0.0):
        hp = hips(dy, pitch)
        return {k: leg_ik(hp[k], feet[k], *LENS[k[1] == 'f'], 1 if k[1] == 'f' else -1) for k in feet}

    def stand_legs(dy=0.0, pitch=0.0):
        hp = hips(dy, pitch)
        return ik_legs({k: (x + (0.4 if k[1] == 'f' else 0.8), G) for k, (x, y) in hp.items()}, dy, pitch)

    def draw_leg(L, near, front):
        hx, hy, kx, ky, fx, fy = L
        r0, rk, r1 = (2.3, 1.3, 0.9) if front else (3.0, 1.5, 0.9)
        keys, hoof = ('BAD', 'kKK') if near else ('gfF', 'jJJ')
        return [C(hx, hy, kx, ky, r0, rk, keys),
                C(kx, ky, fx, fy, rk * 0.85, r1, keys),
                C(kx + (fx - kx) * 0.55, ky + (fy - ky) * 0.55, fx, fy, r1 * 1.15, r1, hoof)]

    def geom(pose):
        dy, pitch = pose.get('dy', 0.0), pose.get('pitch', 0.0)
        t = tf(dy, pitch)
        ha = pose.get('ha', 0.0)
        hox, hoy = pose.get('hoff', (0.0, 0.0))
        px_, py_ = t(*HP)
        px_, py_ = px_ + hox, py_ + hoy
        hang = ha + pitch
        ca, sa = math.cos(hang), math.sin(hang)

        def hr(x, y):
            return px_ + x * ca - y * sa, py_ + x * sa + y * ca

        def hinv(x, y):                             # back to head-local coordinates
            dx, dy_ = x - px_, y - py_
            return dx * ca + dy_ * sa, -dx * sa + dy_ * ca

        def tinv(x, y):
            return rot(x, y - dy, PIV[0], PIV[1], -pitch)
        g = dict(t=t, tinv=tinv, hr=hr, hinv=hinv, legs=pose['legs'])
        g['torso'] = Poly([t(*q) for q in TORSO])
        g['head'] = Poly([hr(*q) for q in HEAD])
        legs = pose['legs']
        g['thighs'] = {}
        for k in ('nh', 'fh'):
            lhx, lhy, lkx, lky = legs[k][:4]
            g['thighs'][k] = ((lhx + 0.4, lhy - 1.6), (lhx + (lkx - lhx) * 0.5, lhy + (lky - lhy) * 0.5), 3.8, 2.4)
        g['shoulders'] = {}
        for k in ('nf', 'ff'):
            lhx, lhy, lkx, lky = legs[k][:4]
            g['shoulders'][k] = ((lhx - 0.4, lhy - 2.0), (lhx + (lkx - lhx) * 0.4, lhy + (lky - lhy) * 0.4), 3.2, 2.2)
        ex0, ey0 = hr(1.6, -3.0)
        ex1, ey1 = hr(*pose.get('ear', (0.4, -6.2)))
        g['ear_near'] = ((ex0, ey0), (ex1, ey1), 1.4, 0.5)
        g['ear_far'] = ((ex0 + 0.8, ey0 + 0.2), (ex1 + 0.8, ey1 + 0.4), 1.3, 0.5)
        tw = pose.get('tail', 0.0)
        g['tail'] = (t(9.4, 14.4), t(8.0 - tw, 19.6 - abs(tw) * 0.6), 0.7, 0.5)
        return g

    def tagged(part, cls, src, cell='stand', reach=2.8):
        part.cls, part.src, part.cell, part.sheet, part.reach = cls, src, cell, REFS, reach
        return part

    def parts(pose, seed=1):
        g, sg = geom(pose), GS
        torso, head = g['torso'], g['head']
        thighs = {k: C(a[0], a[1], b[0], b[1], r0, r1) for k, (a, b, r0, r1) in g['thighs'].items()}
        shoulders = {k: C(a[0], a[1], b[0], b[1], r0, r1) for k, (a, b, r0, r1) in g['shoulders'].items()}
        smaps = {k: seg_map(g['thighs'][k], sg['thighs'][k]) for k in thighs}
        smaps.update({k: seg_map(g['shoulders'][k], sg['shoulders'][k]) for k in shoulders})
        pieces = dict(thighs, **shoulders)

        def head_src(x, y):
            return sg['hr'](*g['hinv'](x, y))

        def body_src(x, y):
            if head.inside(x, y):
                return head_src(x, y)
            if torso.inside(x, y):
                return g['tinv'](x, y)
            for k, pc in pieces.items():
                if pc.inside(x, y):
                    return smaps[k](x, y)
            return g['tinv'](x, y)

        ps = []
        a, b, r0, r1 = g['ear_far']
        ps.append(tagged(C(a[0], a[1], b[0], b[1], r0, r1, 'gfF'), 'far', seg_map(g['ear_far'], sg['ear_far'])))
        order = [('ff', False), ('fh', False)] + ([] if pose.get('legs_front') else [('nf', True), ('nh', True)])

        def add_leg(k, near):
            L, S_ = g['legs'][k], sg['legs'][k]
            up_g, up_s = ((L[0], L[1]), (L[2], L[3]), 1, 1), ((S_[0], S_[1]), (S_[2], S_[3]), 1, 1)
            lo_g, lo_s = ((L[2], L[3]), (L[4], L[5]), 1, 1), ((S_[2], S_[3]), (S_[4], S_[5]), 1, 1)
            pcs = draw_leg(L, near, k[1] == 'f')
            cls = 'near' if near else 'far'
            ps.append(tagged(pcs[0], cls, seg_map(up_g, up_s), reach=4.2))
            ps.append(tagged(pcs[1], cls, seg_map(lo_g, lo_s), reach=4.2))
            ps.append(tagged(pcs[2], cls, seg_map(lo_g, lo_s), reach=4.2))
        for k, near in order:
            add_leg(k, near)
        a, b, r0, r1 = g['tail']
        ps.append(tagged(C(a[0], a[1], b[0], b[1], r0 + 0.2, r1 + 0.1, 'zzz'), 'body', seg_map(g['tail'], sg['tail']), reach=3.5))
        ps.append(tagged(Merge([torso, head] + list(pieces.values()), 'bad', pose.get('fuzz', 0.18)), 'body', body_src))
        # the bristles poking up from the ridge (coloured from the painted mane)
        rng_ = seed * 7919
        for x in range(14, 42, 2):
            tx, ty = g['t'](float(x), 0.0)
            top = None
            for yy in range(0, FH):
                if torso.inside(tx + 0.5, yy + 0.5):
                    top = yy
                    break
            if top is None:
                continue
            rng_ = (rng_ * 1103515245 + 12345) & 0x7fffffff
            hgt = 1 + (rng_ >> 16) % 2 + (1 if 26 <= x <= 38 else 0)
            for hh in range(1, hgt + 1):
                ps.append(tagged(P(round(tx) + (hh > 1 and (rng_ >> 8) % 2), top - hh, 'z'), 'body', g['tinv'], reach=3.5))
        a, b, r0, r1 = g['ear_near']
        ps.append(tagged(C(a[0], a[1], b[0], b[1], r0, r1, 'BAD'), 'near', seg_map(g['ear_near'], sg['ear_near'])))
        # the snout and the tusk drawn over the painted coat, a little larger than life so they read at this size:
        # a pink nose disc with a dark nostril, an ivory tusk curving up out of the mouth (darker at its root)
        hr = g['hr']
        nd = hr(13.7, 7.3)
        ps.append(tagged(E(nd[0], nd[1], 1.3, 2.0, pose.get('ha', 0.0) + pose.get('pitch', 0.0)), 'snout', None))
        nn = hr(14.3, 7.9)
        ps.append(tagged(P(round(nn[0]), round(nn[1]), 'x'), 'nostril', None))
        t0, t1, t2, t3 = hr(10.4, 8.6), hr(11.2, 6.6), hr(10.8, 4.4), hr(9.4, 3.0)
        ps.append(tagged(C(t0[0], t0[1], t1[0], t1[1], 0.6, 0.55), 'tuskd', None))
        ps.append(tagged(C(t1[0], t1[1], t2[0], t2[1], 0.55, 0.5), 'tusk', None))
        ps.append(tagged(C(t2[0], t2[1], t3[0], t3[1], 0.5, 0.35), 'tusk', None))
        if pose.get('legs_front'):                  # on its side: the near legs point at the viewer, over the belly
            for k in ('nf', 'nh'):
                add_leg(k, True)
        if not pose.get('eye', 1):                  # a closed eye: a dark line over the painted one
            ox, oy = g['hr'](*EYE)
            ps.append(tagged(P(round(ox), round(oy), 'q'), 'shut', None))
        for (mx, my) in pose.get('drops', ()):      # mud flying off when it shakes
            ps.append(tagged(P(round(mx), round(my), 'm'), 'mud', None))
        return ps

    header = """# boar — generated by tools/sketch_rig.py (one sculpted silhouette, jointed legs, coat from tools/ref/boar_ref.png)
sprite boar
tags creature ground large mammal rare noisy
anchor 28 35
palette
PALETTE
end
"""
    SL = stand_legs()
    stand = dict(legs=SL, ha=0.0)
    LR = 0.12
    root_legs = ik_legs({k: (x + (1.6 if k[1] == 'f' else 0.8), G) for k, (x, y) in hips(1.0, LR).items()}, 1.0, LR)
    root = dict(dy=1.0, pitch=LR, legs=root_legs, ha=0.95, hoff=(1.0, 4.0), tail=0.6)
    poses = [
        ('stand', stand),
        ('stand_blink', dict(stand, eye=0)),
        ('alert', dict(stand, ha=-0.28, ear=(0.9, -6.8), tail=-0.8)),
        ('root', root),
        ('root2', dict(root, ha=1.05, hoff=(1.4, 4.4), tail=-0.6)),
    ]
    # walk: a four-beat walk
    NW = 6
    for i in range(NW):
        ph = i * 2 * math.pi / NW
        bob = 0.25 * math.sin(2 * ph)
        feet = {}
        for k, off in (('nh', 0.0), ('nf', math.pi / 2), ('fh', math.pi), ('ff', 3 * math.pi / 2)):
            hx_, hy_ = HIPS[k]
            feet[k] = legs_walk(ph + off, hx_ + (0.4 if k[1] == 'f' else 0.8), hy_ + bob, G, G - hy_, 0.34, 1.6)
        poses.append(('walk%d' % i, dict(dy=bob, legs=ik_legs(feet, bob), ha=0.05 + 0.05 * math.sin(2 * ph),
                                         tail=0.5 * math.sin(ph))))
    # run: a heavy gallop
    NR = 6
    for i in range(NR):
        legs, bob = quad_gallop(dict(hips=HIPS), i / NR, G, lens=LENS,
                                offs=dict(fh=0.0, nh=0.12, ff=0.48, nf=0.60),
                                land={True: 0.40, False: 0.26}, push={True: -0.34, False: -0.42},
                                swing={True: [(0.2, -0.6, 0.96), (0.5, -0.05, 0.6), (0.8, 0.66, 0.97)],
                                       False: [(0.22, -0.8, 0.98), (0.58, -0.1, 0.62), (0.85, 0.36, 0.95)]})
        poses.append(('run%d' % i, dict(dy=bob * 0.8, legs=legs, ha=0.12, tail=-1.2)))
    # lying (belly down), wallowing in the mud (on its side, legs kicking), shaking the mud off
    LD = 9.6
    lie_legs = ik_legs({k: (x + (5.0 if k[1] == 'f' else 6.0), G - 0.4) for k, (x, y) in hips(LD).items()}, LD)
    lie = dict(dy=LD, legs=lie_legs, ha=0.25, tail=0.3)
    # on its side: the legs stick out from the belly (towards the viewer), kicking as it rolls
    w0 = ik_legs({k: (x + (9.0 if k[1] == 'f' else 10.0), y - (2.0 if k[0] == 'n' else 4.0)) for k, (x, y) in hips(LD + 0.6, -0.06).items()},
                 LD + 0.6, -0.06)
    w1 = ik_legs({k: (x + (5.0 if k[1] == 'f' else 7.0), y - (9.0 if k[0] == 'n' else 10.0)) for k, (x, y) in hips(LD + 1.0, 0.04).items()},
                 LD + 1.0, 0.04)
    rnd = [((k * 37) % 53) / 53.0 for k in range(1, 40)]
    drops1 = [(6 + rnd[i] * 40, 2 + rnd[i + 1] * 18) for i in range(0, 16, 2)]
    drops2 = [(4 + rnd[i] * 46, 1 + rnd[i + 1] * 20) for i in range(16, 34, 2)]
    poses += [
        ('lie', lie),
        ('lie_blink', dict(lie, eye=0)),
        ('wallow0', dict(dy=LD + 0.6, pitch=-0.06, legs=w0, ha=-0.2, tail=0.8, eye=0, legs_front=True)),
        ('wallow1', dict(dy=LD + 1.0, pitch=0.04, legs=w1, ha=-0.4, tail=-0.8, legs_front=True)),
        ('shake1', dict(stand, pitch=0.03, ha=0.18, ear=(-0.8, -5.6), tail=1.2, fuzz=0.5, drops=drops1)),
        ('shake2', dict(stand, pitch=-0.03, ha=-0.16, ear=(1.6, -6.0), tail=-1.2, fuzz=0.5, drops=drops2)),
    ]
    clips = """
clip idle loop fps=5 : stand*12 stand_blink stand*6 root root2 root root2 stand*4
clip root loop fps=6 : root root2 root root2 root*3 root2
clip alert loop fps=4 : alert*10
clip walk loop fps=8 speed=11 : walk0 walk1 walk2 walk3 walk4 walk5
clip run loop fps=12 speed=40 : run0 run1 run2 run3 run4 run5
clip lie loop fps=3 : lie*14 lie_blink lie*10
clip lie_in once fps=5 : lie
clip lie_out once fps=5 : lie
clip wallow loop fps=4 : wallow0*3 wallow1*2 wallow0*2 wallow1*3 wallow0 wallow1
clip wallow_in once fps=5 : lie lie
clip wallow_out once fps=5 : lie
clip shake loop fps=12 : stand shake1 shake2 shake1 shake2 shake1 shake2 stand*4
"""
    profile = """creature
  move ground
  lane 0.05
  speed walk=11 run=40
  anim idle=idle move=walk run=run eat=root sniff=root alert=alert look=alert rest=lie play=wallow groom=shake
  intents forage=7 wander=3 look=2 leave=3 rest=1 wallow=1.5
  roots 1           # rooting leaves turned-earth patches along its way
  homes edge
  fear 0.15
  curiosity 0.3
  size large
  rare 1
  scares rabbit mouse squirrel hedgehog frog weasel badger
  point head 17 -21
end
end
"""
    GS.update(geom(dict(poses)['stand']))
    tex = [(name, textured_frame(parts(pose, n_ + 1), FW, FH)) for n_, (name, pose) in enumerate(poses)]

    # small bright accents (the white tusk, the eye glint, the pink snout and inner ear) get their own palette,
    # or the median cut of the whole brown coat would swallow them
    def accent(c):
        return c and (c[0] + c[1] + c[2] > 470 or (c[0] > 140 and c[0] - c[2] > 55 and c[1] < c[0] - 30))
    tex = [(name, [[('hi', e[1]) if e and e[0] in ('body', 'near') and accent(e[1]) else e for e in row] for row in f])
           for name, f in tex]
    emit_textured(out, header, tex, dict(body=(24, ''), hi=(6, ''), near=(9, ' z+1'), far=(7, ' z-2')),
                  dict(shut=('q', '1a1410'), mud=('M', '3c2c1c z+1'), snout=('S', 'c98a7c'), nostril=('x', '3a2220'),
                       tusk=('T', 'f2ead6'), tuskd=('U', 'b8a888')), clips, profile)


def wildcat(out):
    """European wildcat coloured straight from the painted reference tools/ref/wildcat_ref.png (painted over the empty
    pixel grid tools/ref/wildcat_pixgrid.png: 5 x 4 poses), like the badger: every sprite pixel is the median of 4 x 4
    samples of the painting, every pose a painted one, the walk and the run (4 frames each) too. The variants move a
    head or the tail by whole pixels. The painted eye is two pixels wide with an amber corner: it is left out of the
    fur's colours and one dark pixel put in its middle."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'wildcat_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 7.0                                  # reference px per sprite px: standing it is 34 px long with the tail
    FW, FH, OX, OY = 41, 26, 23, 24           # frame size and anchor (the bottom row of the feet)
    MIN = 6
    G = (212.5, 449.5, 682.5, 926.5)          # the feet's bottom in every row of the painting
    ROWS = ((0, 265), (265, 510), (510, 730), (730, RH))
    COLS = ((0, 325), (325, 650), (650, 965), (965, 1290), (1290, RW))
    # cell: (column, row, anchor x (reference px), the painted eyes, the nose)
    CELLS = dict(
        stand=(0, 0, 168, [(261, 105.5)], (276, 112)), look=(1, 0, 493, [(554, 105), (579, 105)], (566, 113)),
        sit=(2, 0, 790, [(865, 85)], (879, 91)), stalk=(3, 0, 1110, [(1223, 157)], (1238, 162)),
        crouch=(4, 0, 1450, [(1544, 168)], (1559, 174)),
        walk0=(0, 1, 177, [(271, 356.5)], (285, 362)), walk1=(1, 1, 496, [(589, 356)], (604, 363)),
        walk2=(2, 1, 812, [(906, 356)], (920, 362)), walk3=(3, 1, 1138, [(1232, 356)], (1246, 362)),
        wash=(4, 1, 1420, [(1488, 347)], (1500, 356)),
        run0=(0, 2, 180, [(260, 603)], (274, 609)), run1=(1, 2, 505, [(587, 592)], (602, 598)),
        run2=(2, 2, 825, [(910, 582)], (923, 589)), run3=(3, 2, 1138, [(1226, 605)], (1240, 613)),
        lie=(4, 2, 1445, [(1532, 602)], (1546, 608)),
        stretch=(0, 3, 169, [(235, 883)], (249, 889)), leap=(1, 3, 505, [(587, 815)], (602, 823)),
        land=(2, 3, 817, [(877, 879)], (891, 884)), yawn=(3, 3, 1104, [(1171, 796)], (1190, 800)),
        sleep=(4, 3, 1440, [(1480, 895), (1504, 895)], (1493, 906)))
    LOW = dict(sit=4, wash=3)                 # the tail lies in front of the paws, a little below the row's ground
    SHUT = ('yawn', 'sleep')
    FUR = (116, 97, 77)

    def origin(cell):
        _, r, ax, _, _ = CELLS[cell]
        return ax, G[r] + LOW.get(cell, 0)

    def opaque(c):
        return abs(c[0] - 11) + abs(c[1] - 16) + abs(c[2] - 19) > 24

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the cat"""
        col, r, _, eyes, _ = CELLS[cell]
        ax, ay = origin(cell)
        (x0, x1), (y0, y1) = COLS[col], ROWS[r]
        got, n = [], 0
        for dx in (-0.3, -0.1, 0.1, 0.3):
            for dy in (-0.3, -0.1, 0.1, 0.3):
                rx, ry = int(ax + (u + dx) * SP), int(ay + (v + dy) * SP)
                if not (x0 <= rx < x1 and y0 <= ry < y1):
                    continue
                c = rpx[rx, ry]
                at_eye = any(abs(rx - ex) < 11 and abs(ry - ey) < 7 for ex, ey in eyes)
                if at_eye and (sum(c) < 130 or c[0] - c[2] > 60):
                    n += 1                                  # the eye itself: not a colour of the fur
                elif opaque(c):
                    n += 1
                    got.append(c)
        if n < MIN:
            return None
        if not got:
            return FUR
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    ident = lambda u, v: (u, v)
    everywhere = lambda u, v: True

    def build(cell, moves=(), eye=True):
        """moves: (region, dx, dy) - parts of the pose moved by whole pixels, over the rest of it"""
        g = [[None] * FW for _ in range(FH)]
        src = {}
        ax, ay = origin(cell)
        layers = [(reg, (lambda u, v, a=dx, b=dy: (u - a, v - b))) for reg, dx, dy in moves] + [(everywhere, ident)]
        for Y in range(FH):
            for X in range(FW):
                u, v = X + 0.5 - OX, Y + 0.5 - (OY + 1)
                for region, inv in layers:
                    if not region(u, v):
                        continue
                    su, sv = inv(u, v)
                    c = sample(cell, su, sv)
                    if c:
                        cls = 'mouth' if cell == 'yawn' and c[0] - c[1] > 45 else 'hi' if sum(c) > 420 else 'body'
                        g[Y][X] = (cls, c)
                        src[X, Y] = (ax + su * SP, ay + sv * SP)
                        break
        for X, Y in list(src):
            if not any((X + i, Y + j) in src for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j):
                g[Y][X] = None
                del src[X, Y]
        _, _, _, eyes, nose = CELLS[cell]
        for k, (ex, ey) in enumerate(eyes + [nose]):
            X, Y = min(src, key=lambda p: (src[p][0] - ex) ** 2 + (src[p][1] - ey) ** 2)
            g[Y][X] = ('nose' if k == len(eyes) else 'pupil' if eye and cell not in SHUT else 'lid', None)
        return g

    # the parts of the poses (sprite px from the anchor)
    tail_up = lambda u, v: u < -9.5 and v < -6.0
    head_low = lambda u, v: u > 9.5 and v < -4.0
    head_wash = lambda u, v: u > 2.5 and v < -11.5
    tex = [
        ('stand', build('stand')), ('stand_blink', build('stand', eye=False)),
        ('look', build('look')), ('look_blink', build('look', eye=False)),
        ('sit', build('sit')), ('sit_blink', build('sit', eye=False)), ('yawn', build('yawn')),
        ('stalk', build('stalk')), ('stalk2', build('stalk', [(head_low, 0, 1)])),
        ('crouch', build('crouch')), ('crouch2', build('crouch', [(tail_up, 0, -1)])),
        ('leap', build('leap')), ('land', build('land')),
        ('wash', build('wash')), ('wash2', build('wash', [(head_wash, 0, 1)], eye=False)),
        ('stretch', build('stretch')), ('stretch2', build('stretch', [(lambda u, v: u < -9.5 and v < -12.0, 0, -1)])),
        ('lie', build('lie')), ('lie_blink', build('lie', eye=False)),
        ('sleep', build('sleep')), ('sleep2', build('sleep', [(lambda u, v: u < 1.0 and v < -9.0, 0, -1)])),
    ]
    for i in range(4):
        tex.append(('walk%d' % i, build('walk%d' % i)))
    for i in range(4):
        tex.append(('run%d' % i, build('run%d' % i)))

    header = """# wildcat — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/wildcat_ref.png)
sprite wildcat
tags creature ground medium mammal predator rare
anchor %d %d
palette
PALETTE
end
""" % (OX, OY)
    clips = """
clip idle loop fps=4 : stand*12 stand_blink stand*6 look*6 look_blink look*2 stand*4
clip look loop fps=4 : look*8 look_blink look*4 stand*4
clip sit loop fps=3 : sit*10 sit_blink sit*8 yawn*4 sit_blink sit*6
clip stalk loop fps=4 : stalk*5 stalk2*3 stalk*4
clip crouch loop fps=6 : crouch*4 crouch2 crouch crouch2 crouch*3 crouch2 crouch
clip pounce loop fps=8 : crouch*2 crouch2 crouch crouch2 leap*3 land*4 stand*4
clip wash loop fps=5 : wash wash2 wash wash2 wash wash2 wash*3 sit*3
clip stretch loop fps=4 : stand stretch*3 stretch2*2 stretch*2 stand*6
clip lie loop fps=3 : lie*12 lie_blink lie*8
clip sleep loop fps=2 : sleep*3 sleep2*3
clip sleep_in once fps=4 : sit*2 lie*3
clip sleep_out once fps=5 : lie*2 stretch*4
clip walk loop fps=6 speed=12 : walk0 walk1 walk2 walk3
clip run loop fps=11 speed=50 : run0 run1 run2 run3
"""
    profile = """creature
  move ground
  lane 0.25
  speed walk=12 run=50
  anim idle=idle move=walk run=run look=look alert=crouch rest=sleep|lie|sit sit=sit sniff=stalk groom=wash|stretch play=pounce
  intents wander=4 look=3 rest=3 sniff=2 groom=2 chase=1.5 leave=3
  chases mouse rabbit squirrel frog       # crouches, sprints after them and pounces (it never catches any)
  shelter rain            # goes under big leaves when it rains
  homes log edge
  fear 0.3
  curiosity 0.6
  size medium
  rare 1
  scares rabbit mouse squirrel frog weasel
  point head 12 -15
end
end
"""
    emit_textured(out, header, tex, dict(body=(26, ''), hi=(5, ''), mouth=(3, '')),
                  dict(pupil=('e', '080708'), lid=('l', '2c231c'), nose=('N', '6e3a34')), clips, profile)


# ==========================================================================
# WEASEL, DORMOUSE, MOLE, SALAMANDER, SLUG, STAG BEETLE, SPIDER
# ==========================================================================

def weasel(out):
    """Least weasel coloured straight from the painted reference tools/ref/weasel_ref.png (painted over the empty pixel
    grid tools/ref/weasel_pixgrid.png: 5 x 3 poses), like the badger: every sprite pixel is the median of 4 x 4 samples
    of the painting, every pose a painted one: the looping bound (4 frames), the walk (2 strides, the stand between
    them), upright like a periscope. The eye is one dark pixel, the nose a dark pixel on the tip of the snout."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'weasel_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 12.0                                 # reference px per sprite px: 21 px long, upright 17 px tall
    FW, FH, OX, OY = 25, 20, 12, 18           # frame size and anchor (the bottom row of the feet)
    MIN = 6
    ROWS = ((0, 320), (320, 640), (640, RH))
    # cell: (row, anchor x, the ground y, the painted eyes, the nose (reference px))
    CELLS = dict(
        stand=(0, 168, 274.5, [(269, 190)], (288, 191)), sniff=(0, 506, 274.5, [(576, 257)], (589, 267)),
        up=(0, 815, 274.5, [(845, 98)], (863, 99)), front=(0, 1138, 274.5, [(1126, 98), (1152, 98)], (1138, 109)),
        wash=(0, 1455, 274.5, [(1491, 139)], (1511, 140)),
        run0=(1, 186, 571.5, [(255, 504)], (273, 505)), run1=(1, 495, 571.5, [(579, 463)], (597, 463)),
        run2=(1, 815, 571.5, [(912, 459)], (930, 460)), run3=(1, 1143, 571.5, [(1224, 504)], (1242, 505)),
        creep=(1, 1443, 565.5, [(1550, 523)], (1567, 523)),
        walk0=(2, 169, 869.5, [(269, 798)], (287, 799)), walk1=(2, 493, 869.5, [(595, 798)], (612, 799)),
        leap=(2, 808, 869.5, [(901, 798)], (912, 814)), twist=(2, 1142, 869.5, [(1177, 751)], (1153, 747)),
        sleep=(2, 1445, 870.5, [(1471, 828)], (1452, 840)))
    SHUT = ('wash', 'twist', 'sleep')
    FUR = (124, 72, 49)

    def opaque(c):
        return abs(c[0] - 9) + abs(c[1] - 14) + abs(c[2] - 19) > 26

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the weasel"""
        r, ax, ay, eyes, _ = CELLS[cell]
        got, n = [], 0
        for dx in (-0.36, -0.12, 0.12, 0.36):
            for dy in (-0.36, -0.12, 0.12, 0.36):
                rx, ry = int(ax + (u + dx) * SP), int(ay + (v + dy) * SP)
                if abs(rx - ax) < 160 and 0 <= rx < RW and ROWS[r][0] <= ry < ROWS[r][1]:
                    c = rpx[rx, ry]
                    if sum(c) < 110 and any(abs(rx - ex) < 10 and abs(ry - ey) < 10 for ex, ey in eyes):
                        n += 1                          # the painted eye: not a colour of the fur
                    elif opaque(c):
                        n += 1
                        got.append(c)
        if n < MIN:
            return None
        if not got:
            return FUR
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    def build(cell, moves=(), eye=True):
        """moves: (region, dx, dy) - parts of the pose moved by whole pixels, over the rest of it"""
        g = [[None] * FW for _ in range(FH)]
        src = {}
        _, ax, ay, eyes, nose = CELLS[cell]
        layers = list(moves) + [(lambda u, v: True, 0, 0)]
        for Y in range(FH):
            for X in range(FW):
                u, v = X + 0.5 - OX, Y + 0.5 - (OY + 1)
                for region, dx, dy in layers:
                    if not region(u, v):
                        continue
                    c = sample(cell, u - dx, v - dy)
                    if c:
                        g[Y][X] = ('hi' if sum(c) > 470 else 'body', c)
                        src[X, Y] = (ax + (u - dx) * SP, ay + (v - dy) * SP)
                        break
        for X, Y in list(src):
            if not any((X + i, Y + j) in src for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j):
                g[Y][X] = None
                del src[X, Y]
        for k, p in enumerate([nose] + eyes):
            X, Y = min(src, key=lambda q: (src[q][0] - p[0]) ** 2 + (src[q][1] - p[1]) ** 2)
            g[Y][X] = ('nose' if k == 0 else 'pupil' if eye and cell not in SHUT else 'lid', None)
        return g

    # the parts of the poses (sprite px from the anchor)
    snout = lambda u, v: u > 2.0 and v > -5.0
    head_up = lambda u, v: v < -12.5
    paws_wash = lambda u, v: u > 1.0 and v > -12.0 and v < -7.0
    tex = [
        ('stand', build('stand')), ('stand_blink', build('stand', eye=False)),
        ('sniff', build('sniff')), ('sniff2', build('sniff', [(snout, 1, 0)])),
        ('up', build('up')), ('up_blink', build('up', eye=False)), ('front', build('front')),
        ('wash', build('wash')), ('wash2', build('wash', [(paws_wash, 0, 1)])),
        ('creep', build('creep')), ('creep2', build('creep', [(lambda u, v: u > 4.0, 1, 0)])),
        ('leap', build('leap')), ('twist', build('twist')),
        ('sleep', build('sleep')), ('sleep2', build('sleep', [(lambda u, v: v < -5.0, 0, -1)])),
    ]
    for i in range(4):
        tex.append(('run%d' % i, build('run%d' % i)))
    for i in range(2):
        tex.append(('walk%d' % i, build('walk%d' % i)))

    header = """# weasel — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/weasel_ref.png)
sprite weasel
tags creature ground small mammal predator
anchor %d %d
palette
PALETTE
end
""" % (OX, OY)
    clips = """
clip idle loop fps=6 : stand*10 stand_blink stand*4 up*6 front*6 up*3 up_blink up*2 stand*4 sniff sniff2 sniff
clip look loop fps=5 : up*6 front*5 up_blink up*4
clip sniff loop fps=7 : sniff sniff2 sniff sniff2 sniff*2 stand*2
clip wash loop fps=8 : wash wash2 wash wash2 wash wash2 wash*2 up*4
clip pounce loop fps=8 : creep*2 creep2 creep creep2 leap*3 sniff*3 sniff2 sniff stand*3
clip dance loop fps=8 : twist*4 run0*2 leap*2 run0 twist*4 stand*2
clip sleep loop fps=2 : sleep*3 sleep2*3
clip walk loop fps=8 speed=20 : walk0 stand walk1 stand
clip run loop fps=13 speed=60 : run0 run1 run2 run3
"""
    profile = """creature
  move ground
  lane 0.4
  speed walk=20 run=60
  anim idle=idle move=walk run=run look=look alert=look sniff=sniff eat=sniff groom=wash rest=sleep play=pounce|dance
  intents wander=5 look=4 forage=2 hide=3 groom=1 rest=1 chase=1.5 leave=2
  chases mouse frog dormouse      # sprints after them and pounces (it never catches any)
  shelter rain            # goes under big leaves when it rains
  homes log brushwood bush
  fear 0.4
  curiosity 0.9
  size small
  scares mouse frog
  point head 8 -7
end
end
"""
    emit_textured(out, header, tex, dict(body=(24, ''), hi=(5, '')),
                  dict(pupil=('e', '080607'), lid=('l', '3c2016'), nose=('N', '1a1214')), clips, profile)


def marten(out):
    """Pine marten coloured straight from the painted reference tools/ref/marten_ref.png (painted over the empty pixel
    grid tools/ref/marten_pixgrid.png: 5 x 4 poses), like the squirrel: every sprite pixel is the median of 4 x 4
    samples of the painting. On the ground it is seen from the side (the anchor on the ground under the body, the
    poses lined up on the hind feet, the gaits on the nose), along a branch the anchor is the top of the branch (the
    belly lies on it, the legs and the tail hang down), on a trunk it is seen from behind (the anchor in the middle of
    the body). The climbing cycle reaches up with the right and the left foreleg in turns: the left one is the painted
    right one mirrored; head first down the trunk is the painted face-down pose with the legs stepping by a pixel.
    The eye is one dark pixel, the nose a dark pixel on the tip of the snout, the tongue of the washing pose pink."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'marten_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 7.5                                  # reference px per sprite px: about 34 px from the nose to the tail tip
    MIN = 6
    SIDE, PERCH, BARK = (42, 28, 21, 27), (42, 21, 21, 6), (18, 34, 9, 17)   # frame w, h, anchor x, y
    G0, G1, G2, YB = 224, 462, 697, 880       # the ground of rows 1-3, the anchor's height on the trunk (row 4)
    R0, R1, R2, R3 = (0, 290), (290, 530), (530, 740), (740, RH)
    C = [(0, 307), (307, 614), (614, 921), (921, 1228), (1228, RW)]
    # cell: (frame, anchor x, y (reference px), the cell's box, the painted eyes, the nose)
    CELLS = dict(
        stand=(SIDE, 152, G0, C[0] + R0, [(260, 133)], (277, 140)),
        look=(SIDE, 469, G0, C[1] + R0, [(530, 131), (549, 131)], (535, 145)),
        up=(SIDE, 822, G0, C[2] + R0, [(811, 55)], (834, 58)),
        sniff=(SIDE, 1077, G0, C[3] + R0, [(1145, 211)], (1156, 228)),
        crouch=(SIDE, 1398, G0, C[4] + R0, [(1494, 189)], (1514, 198)),
        bound0=(SIDE, 139, G1, C[0] + R1, [(247, 386)], (266, 393)),
        bound1=(SIDE, 452, G1, C[1] + R1, [(560, 366)], (579, 372)),
        bound2=(SIDE, 764, G1, C[2] + R1, [(868, 358)], (886, 366)),
        bound3=(SIDE, 1057, G1, C[3] + R1, [(1165, 402)], (1184, 410)),
        pounce=(SIDE, 1373, G1, C[4] + R1, [(1457, 434)], (1476, 445)),
        walk0=(SIDE, 153, G2, C[0] + R2, [(262, 615)], (279, 622)),
        walk1=(SIDE, 466, G2, C[1] + R2, [(574, 615)], (592, 622)),
        wash=(SIDE, 822, G2 + 9, C[2] + R2, [(808, 602)], (822, 620)),
        curl=(SIDE, 1060, G2 + 8, C[3] + R2, [(1102, 668)], (1081, 682)),
        drape=(PERCH, 1387, 619, C[4] + R2, [(1495, 603)], (1513, 611)),
        climb_r=(BARK, 150, YB, C[0] + R3, [], None),
        gather=(BARK, 463, YB, C[1] + R3, [], None),
        stretch=(BARK, 766, YB, C[2] + R3, [], None),
        left=(BARK, 1069, YB, C[3] + R3, [(1029, 790)], (1010, 796)),
        down=(BARK, 1375, YB, C[4] + R3, [(1365, 955), (1385, 955)], (1376, 971)))
    SHUT = ('curl',)

    def opaque(c):
        return abs(c[0] - 10) + abs(c[1] - 15) + abs(c[2] - 17) > 24

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the marten"""
        _, ax, ay, (x0, x1, y0, y1), _, _ = CELLS[cell]
        got = []
        for dx in (-0.36, -0.12, 0.12, 0.36):
            for dy in (-0.36, -0.12, 0.12, 0.36):
                rx, ry = int(ax + (u + dx) * SP), int(ay + (v + dy) * SP)
                if x0 <= rx < x1 and y0 <= ry < y1 and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < MIN:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    def kind(c):
        if c[0] > 150 and c[0] - c[1] > 45 and c[0] - c[2] > 35 and c[2] > c[1] - 10:
            return 'pink'                     # the tongue (the bib is yellow: its blue is far below its green)
        if c[0] - c[2] > 75 and c[1] - c[2] > 35:
            return 'bib'                      # the creamy yellow throat: the brown median cut would swallow it
        return 'hi' if sum(c) > 430 else 'body'

    ident = lambda u, v: (u, v)
    everywhere = lambda u, v: True

    def moved(region, dx, dy, cell=None):
        return region, lambda u, v: (u - dx, v - dy), cell

    def build(cell, layers=None, eye=True, mirror=False, fill=True):
        """layers: (region, inverse transform, cell or None = this one) from the top down; where one is empty the next
        shows through, the cell itself last (fill=False: not). The eyes and the nose go to the pixels that sampled
        them."""
        FW, FH, OX, OY = CELLS[cell][0]
        g = [[None] * FW for _ in range(FH)]
        src = {}
        for Y in range(FH):
            for X in range(FW):
                u, v = X + 0.5 - OX, Y + 0.5 - (OY + 1)
                for region, inv, other in (layers or []) + ([(everywhere, ident, None)] if fill else []):
                    if not region(u, v):
                        continue
                    su, sv = inv(u, v)
                    c = sample(other or cell, su, sv)
                    if c:
                        g[Y][X] = (kind(c), c)
                        o = other or cell
                        src[X, Y] = (o, CELLS[o][1] + su * SP, CELLS[o][2] + sv * SP)
                        break
        for X, Y in list(src):
            if not any((X + i, Y + j) in src for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j):
                g[Y][X] = None
                del src[X, Y]
        for name in {s[0] for s in src.values()}:
            _, _, _, _, eyes, nose = CELLS[name]
            for k, (ex, ey) in enumerate(eyes + ([nose] if nose else [])):
                near = [((s[1] - ex) ** 2 + (s[2] - ey) ** 2, p) for p, s in src.items() if s[0] == name]
                d, (X, Y) = min(near)
                if d < (1.3 * SP) ** 2:
                    g[Y][X] = (('pupil' if eye and name not in SHUT else 'lid') if k < len(eyes) else 'nose', None)
        if mirror:
            g = [[row[2 * OX - X] if 0 <= 2 * OX - X < FW else None for X in range(FW)] for row in g]
        return g

    # the parts of the poses (sprite px from the anchor)
    snout = lambda u, v: u > 8.0 and v > -6.0                      # sniffing: the head bobs down
    paws = lambda u, v: u > 3.5 and -11.5 < v < -6.0               # washing: the forepaws at the mouth
    head_crouch = lambda u, v: u > 9.0                             # stalking: the head creeps forward
    breath = lambda u, v: v < -9.5                                 # asleep: the back rises
    tail_drape = lambda u, v: u < -10.0 and v > 2.0                # along a branch: the hanging tail sways
    # on the trunk: the head (seen from behind / the face turned left), the tail below the hips
    head_back = lambda u, v: v < -7.0 and abs(u - 1.0) < 3.8
    head_left = lambda u, v: v < -7.0 and u < 3.5
    tail_low = lambda u, v: v > 8.0 and abs(u) < 4.5
    # head first down: the forelegs at the bottom, the hind legs at the top, left and right
    fore_l = lambda u, v: v > 5.0 and u < -2.5
    fore_r = lambda u, v: v > 5.0 and u > 2.5
    hind_l = lambda u, v: v < -2.0 and u < -3.0
    hind_r = lambda u, v: v < -2.0 and u > 3.0

    def cling(head_layer, tail=0):
        layers = [head_layer]
        if tail:
            layers.append((tail_low, lambda u, v: (u - tail, v), 'left'))
        layers.append((lambda u, v: not head_left(u, v) and not (tail and tail_low(u, v)), ident, 'left'))
        return build('left', layers, fill=False)

    rest = lambda region: (lambda u, v: not region(u, v), ident, None)
    tex = [
        ('stand', build('stand')), ('stand_blink', build('stand', eye=False)),
        ('look', build('look')), ('look_blink', build('look', eye=False)),
        ('alert', build('up')), ('alert_blink', build('up', eye=False)),
        ('sniff', build('sniff')), ('sniff2', build('sniff', [moved(snout, 0, 1), rest(snout)])),
        ('crouch', build('crouch')), ('crouch2', build('crouch', [moved(head_crouch, 1, 0)])),
        ('pounce', build('pounce')),
        ('wash', build('wash')), ('wash2', build('wash', [moved(paws, 0, 1), rest(paws)])),
        ('curl', build('curl')), ('curl2', build('curl', [moved(breath, 0, -1)])),
        ('walk0', build('walk0')), ('walk1', build('walk1')),
    ]
    for i in range(4):
        tex.append(('bound%d' % i, build('bound%d' % i)))
    perch = ' at %d %d' % PERCH[2:]
    for n, f in (('drape', build('drape')), ('drape_blink', build('drape', eye=False)),
                 ('drape_tail', build('drape', [moved(tail_drape, 1, 0), rest(tail_drape)])),
                 ('drape_sleep', build('drape', eye=False)),
                 ('drape_sleep_tail', build('drape', [moved(tail_drape, 1, 0), rest(tail_drape)], eye=False))):
        tex.append((n + perch, f))
    bark = ' at %d %d' % BARK[2:]
    for i, (c, m) in enumerate((('gather', False), ('climb_r', False), ('stretch', False), ('climb_r', True))):
        tex.append(('climb%d%s' % (i, bark), build(c, mirror=m)))
    steps = ((), (moved(fore_l, 0, 1), moved(hind_r, 0, 1)), (), (moved(fore_r, 0, 1), moved(hind_l, 0, 1)))
    for i, st in enumerate(steps):
        tex.append(('down%d%s' % (i, bark), build('down', list(st))))
    behind = (head_back, lambda u, v: (u - 1.0, v - 1.0), 'gather')   # the head seen from behind, on the clinging body
    for n, f in (('cling', cling(behind)), ('cling_l', build('left')), ('cling_r', build('left', mirror=True)),
                 ('cling_t1', cling(behind, -1)), ('cling_t2', cling(behind, 1))):
        tex.append((n + bark, f))

    header = """# marten — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/marten_ref.png)
sprite marten
tags creature ground small mammal predator climber
anchor %d %d
palette
PALETTE
end
""" % SIDE[2:]
    clips = """
clip idle loop fps=5 : stand*14 stand_blink stand*6 look*5 look_blink look*2 stand*4 alert*8 alert_blink alert*3 stand*3
clip look loop fps=4 : look*8 stand*2 look*4 look_blink
clip alert loop fps=4 : alert*8 alert_blink alert*6
clip sniff loop fps=6 : sniff sniff2 sniff sniff2 sniff*2 stand
clip walk loop fps=7 speed=16 : walk0 stand walk1 stand
clip run loop fps=12 speed=46 : bound0 bound1 bound2 bound3
clip pounce loop fps=8 : crouch*3 crouch2 crouch crouch2 crouch*2 pounce*3 sniff*3 sniff2 sniff stand*2
clip wash loop fps=8 : wash wash2 wash wash2 wash wash2 wash*2 alert*4
clip lie loop fps=2 : curl*3 curl2*3
clip lie_perch loop fps=3 : drape*10 drape_blink drape*4 drape_tail*3 drape*3 drape_sleep*24 drape_sleep_tail*2 drape_sleep*8
clip climb loop fps=11 speed=34 : climb0 climb1 climb2 climb3
clip climb_down loop fps=9 speed=26 : down0 down1 down2 down3
clip cling loop fps=5 : cling*4 cling_r*5 cling*2 cling_t1 cling_t2 cling_t1 cling*3 cling_l*5 cling*2
"""
    profile = """creature
  move ground climb
  lane 0.2
  speed walk=16 run=46 climb=34
  anim idle=idle move=walk run=run look=look alert=alert eat=sniff sniff=sniff rest=lie climb=climb climb_down=climb_down cling=cling play=pounce groom=wash
  intents wander=3 sniff=3 look=2 climb=7 rest=2 hide=1 leave=2 chase=1.5 groom=1
  rest_time 8 20
  homes hollow branch
  fear 0.25
  curiosity 0.7
  size small
  chases squirrel mouse dormouse rabbit
  scares squirrel mouse dormouse rabbit frog
  point head 14 -12
end
end
"""
    emit_textured(out, header, tex, dict(body=(24, ''), bib=(4, ''), hi=(5, ''), pink=(2, '')),
                  dict(pupil=('e', '0a0605'), lid=('l', '3a2414'), nose=('N', '140c0a')), clips, profile)


def dormouse(out):
    """Edible dormouse coloured straight from the painted reference tools/ref/dormouse_ref.png (painted over the empty
    pixel grid tools/ref/dormouse_pixgrid.png: 5 x 4 poses), like the squirrel and the marten: every sprite pixel is
    the median of 4 x 4 samples of the painting. On the ground it is seen from the side (the anchor on the ground under
    the body, the sitting poses lined up on the hind feet, the gaits on the nose), along a branch the anchor is the top
    of the branch (the belly lies on it, the legs and the tail hang down), on a trunk it is seen from behind (the anchor
    in the middle of the body). The climbing cycle reaches up with the right and the left foreleg in turns: the left
    one is the painted right one mirrored; head first down the trunk is the painted face-down pose with the legs
    stepping by a pixel. The eye is one dark pixel, the nose a pink pixel on the tip of the snout."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'dormouse_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 11.0                                 # reference px per sprite px: sitting it is 15 px tall
    MIN = 6
    DARK, FACE = 170, 4.0               # the face: dark samples within 4 px of an eye or the nose are dropped
    SIDE, PERCH, BARK = (30, 22, 15, 21), (30, 16, 15, 6), (14, 26, 7, 10)   # frame w, h, anchor x, y
    G0, G1, G2, YB = 237, 450, 678, 850       # the ground of rows 1-3, the anchor's height on the trunk (row 4)
    R0, R1, R2, R3 = (0, 290), (290, 500), (500, 735), (735, RH)
    C = [(0, 307), (307, 614), (614, 921), (921, 1228), (1228, RW)]
    # cell: (frame, anchor x, y (reference px), the cell's box, the painted eyes, the nose)
    CELLS = dict(
        sit=(SIDE, 150, G0, C[0] + R0, [(224, 98)], (250, 109)),
        eat=(SIDE, 457, G0, C[1] + R0, [(532, 116)], (552, 126)),
        look=(SIDE, 760, G0, C[2] + R0, [(812, 112), (841, 115)], (826, 132)),
        up=(SIDE, 1058, G0, C[3] + R0, [(1123, 48)], (1148, 52)),
        groom=(SIDE, 1369, G0, C[4] + R0, [(1424, 122)], None),
        run0=(SIDE, 125, G1, C[0] + R1, [(235, 389)], (255, 400)),
        run1=(SIDE, 450, G1, C[1] + R1, [(561, 371)], (580, 379)),
        run2=(SIDE, 765, G1, C[2] + R1, [(875, 354)], (895, 361)),
        run3=(SIDE, 1062, G1, C[3] + R1, [(1174, 399)], (1192, 411)),
        sniff=(SIDE, 1345, G1, C[4] + R1, [(1462, 425)], (1475, 443)),
        walk0=(SIDE, 144, G2, C[0] + R2, [(256, 616)], (274, 625)),
        walk1=(SIDE, 451, G2, C[1] + R2, [(562, 616)], (581, 625)),
        curl=(SIDE, 767, 692, C[2] + R2, [(796, 635)], (785, 647)),
        drape=(PERCH, 1080, 628, C[3] + R2, [(1168, 605)], (1188, 620)),
        scratch=(SIDE, 1376, 691, C[4] + R2, [(1434, 575)], (1462, 569)),
        climb_r=(BARK, 149, YB, C[0] + R3, [], None),
        gather=(BARK, 464, YB, C[1] + R3, [], None),
        stretch=(BARK, 762, YB, C[2] + R3, [], None),
        left=(BARK, 1072, YB, C[3] + R3, [(1037, 788)], (1017, 792)),
        down=(BARK, 1378, YB, C[4] + R3, [(1367, 956), (1394, 957)], (1380, 972)))
    SHUT = ('groom', 'curl')

    def opaque(c, dark=0):
        return abs(c[0] - 10) + abs(c[1] - 14) + abs(c[2] - 17) > 24 and sum(c) > dark

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the dormouse. Round the face the
        near-black whiskers, mouth line and the black of the big eyes do not count: shrunk, they turn into black pixels
        next to the eye pixel."""
        _, ax, ay, (x0, x1, y0, y1), eyes, nose = CELLS[cell]
        face = eyes + ([nose] if nose else [])
        got = []
        for dx in (-0.36, -0.12, 0.12, 0.36):
            for dy in (-0.36, -0.12, 0.12, 0.36):
                rx, ry = int(ax + (u + dx) * SP), int(ay + (v + dy) * SP)
                if not (x0 <= rx < x1 and y0 <= ry < y1):
                    continue
                near = any((rx - fx) ** 2 + (ry - fy) ** 2 < (FACE * SP) ** 2 for fx, fy in face)
                if opaque(rpx[rx, ry], DARK if near else 0):
                    got.append(rpx[rx, ry])
        if len(got) < MIN:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    def kind(c):
        if c[0] - c[2] > 55 and c[1] - c[2] > 20:
            return 'nut'                      # the hazelnut: brown, its blue far below its red and green
        if c[0] - c[1] > 20 and c[0] - c[2] > 20:
            return 'pink'                     # the ears, the paws, the nose: the grey median cut would swallow them
        return 'hi' if sum(c) > 450 else 'body'

    ident = lambda u, v: (u, v)
    everywhere = lambda u, v: True

    def moved(region, dx, dy, cell=None):
        return region, lambda u, v: (u - dx, v - dy), cell

    def build(cell, layers=None, eye=True, mirror=False, fill=True):
        """layers: (region, inverse transform, cell or None = this one) from the top down; where one is empty the next
        shows through, the cell itself last (fill=False: not). The eyes and the nose go to the pixels that sampled
        them."""
        FW, FH, OX, OY = CELLS[cell][0]
        g = [[None] * FW for _ in range(FH)]
        src = {}
        for Y in range(FH):
            for X in range(FW):
                u, v = X + 0.5 - OX, Y + 0.5 - (OY + 1)
                for region, inv, other in (layers or []) + ([(everywhere, ident, None)] if fill else []):
                    if not region(u, v):
                        continue
                    su, sv = inv(u, v)
                    c = sample(other or cell, su, sv)
                    if c:
                        g[Y][X] = (kind(c), c)
                        o = other or cell
                        src[X, Y] = (o, CELLS[o][1] + su * SP, CELLS[o][2] + sv * SP)
                        break
        for X, Y in list(src):
            if not any((X + i, Y + j) in src for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j):
                g[Y][X] = None
                del src[X, Y]
        # whiskers: in profile nothing sticks out beyond the tip of the nose (away from the eye)
        for p, s in list(src.items()):
            _, _, _, _, eyes, nose = CELLS[s[0]]
            if not (eyes and nose):
                continue
            ex, ey = sum(e[0] for e in eyes) / len(eyes), sum(e[1] for e in eyes) / len(eyes)
            n = math.hypot(nose[0] - ex, nose[1] - ey)
            fx, fy = (nose[0] - ex) / n, (nose[1] - ey) / n
            if abs(fx) < 0.8:
                continue                      # the face seen from the front or from above, or tucked in
            ahead = (s[1] - nose[0]) * fx + (s[2] - nose[1]) * fy
            aside = abs((s[1] - nose[0]) * fy - (s[2] - nose[1]) * fx)
            if ahead > 0.7 * SP and aside < 2.0 * SP:
                g[p[1]][p[0]] = None
                del src[p]
        # holes inside the body (the black of the big painted eyes and the mouth line is not sampled) get the colour
        # of their neighbours, so the eye pixel lands where the painted eye is
        for Y in range(1, FH - 1):
            for X in range(1, FW - 1):
                if (X, Y) in src:
                    continue
                for a, b in (((X - 1, Y), (X + 1, Y)), ((X, Y - 1), (X, Y + 1))):
                    if a in src and b in src and src[a][0] == src[b][0]:
                        cs = sorted((g[p[1]][p[0]][1] for p in (a, b)), key=sum)
                        g[Y][X] = (kind(cs[0]), cs[0])
                        src[X, Y] = (src[a][0], (src[a][1] + src[b][1]) / 2, (src[a][2] + src[b][2]) / 2)
                        break
        for name in {s[0] for s in src.values()}:
            _, _, _, _, eyes, nose = CELLS[name]
            for k, (ex, ey) in enumerate(eyes + ([nose] if nose else [])):
                near = [((s[1] - ex) ** 2 + (s[2] - ey) ** 2, p) for p, s in src.items() if s[0] == name]
                d, (X, Y) = min(near)
                if d < (1.3 * SP) ** 2:
                    g[Y][X] = (('pupil' if eye and name not in SHUT else 'lid') if k < len(eyes) else 'nose', None)
        if mirror:
            g = [[row[2 * OX - X] if 0 <= 2 * OX - X < FW else None for X in range(FW)] for row in g]
        return g

    # the parts of the poses (sprite px from the anchor)
    tail_sit = lambda u, v: u < -5.0 and v > -6.0                  # sitting: the tail on the ground twitches up
    nut = lambda u, v: u > 5.0 and -10.0 < v < -5.0                 # eating: the paws and the nut at the mouth
    paws = lambda u, v: u > 2.5 and -10.5 < v < -5.5               # washing: the forepaws rub over the muzzle
    snout = lambda u, v: u > 8.0                                   # sniffing: the head bobs down
    breath = lambda u, v: v < -9.0                                 # asleep: the back rises
    tail_drape = lambda u, v: u < -6.0 and v > 1.0                 # along a branch: the hanging tail sways
    # on the trunk: the head (seen from behind / the face turned left), the tail below the hips
    head_back = lambda u, v: v < -3.5 and abs(u) < 3.5
    head_left = lambda u, v: v < -4.0 and u < 2.5
    tail_low = lambda u, v: v > 6.0 and abs(u) < 4.0
    # head first down: the forelegs at the bottom, the hind legs at the top, left and right
    fore_l = lambda u, v: v > 6.0 and u < -2.5
    fore_r = lambda u, v: v > 6.0 and u > 2.5
    hind_l = lambda u, v: -2.0 < v < 4.0 and u < -2.8
    hind_r = lambda u, v: -2.0 < v < 4.0 and u > 2.8

    def cling(head_layer, tail=0):
        layers = [head_layer]
        if tail:
            layers.append((tail_low, lambda u, v: (u - tail, v), 'left'))
        layers.append((lambda u, v: not head_left(u, v) and not (tail and tail_low(u, v)), ident, 'left'))
        return build('left', layers, fill=False)

    rest = lambda region: (lambda u, v: not region(u, v), ident, None)
    tex = [
        ('sit', build('sit')), ('sit_blink', build('sit', eye=False)),
        ('sit_tail', build('sit', [moved(tail_sit, 0, -1), rest(tail_sit)])),
        ('eat', build('eat')), ('eat2', build('eat', [moved(nut, 0, 1), rest(nut)])),
        ('look', build('look')), ('look_blink', build('look', eye=False)),
        ('alert', build('up')), ('alert_blink', build('up', eye=False)),
        ('groom', build('groom')), ('groom2', build('groom', [moved(paws, 0, 1), rest(paws)])),
        ('scratch', build('scratch')), ('scratch_blink', build('scratch', eye=False)),
        ('sniff', build('sniff')), ('sniff2', build('sniff', [moved(snout, 0, 1), rest(snout)])),
        ('curl', build('curl')), ('curl2', build('curl', [moved(breath, 0, -1)])),
        ('walk0', build('walk0')), ('walk1', build('walk1')),
    ]
    for i in range(4):
        tex.append(('run%d' % i, build('run%d' % i)))
    perch = ' at %d %d' % PERCH[2:]
    for n, f in (('drape', build('drape')), ('drape_blink', build('drape', eye=False)),
                 ('drape_tail', build('drape', [moved(tail_drape, 1, 0), rest(tail_drape)])),
                 ('drape_sleep', build('drape', eye=False)),
                 ('drape_sleep_tail', build('drape', [moved(tail_drape, 1, 0), rest(tail_drape)], eye=False))):
        tex.append((n + perch, f))
    bark = ' at %d %d' % BARK[2:]
    for i, (c, m) in enumerate((('gather', False), ('climb_r', False), ('stretch', False), ('climb_r', True))):
        tex.append(('climb%d%s' % (i, bark), build(c, mirror=m)))
    steps = ((), (moved(fore_l, 0, 1), moved(hind_r, 0, 1)), (), (moved(fore_r, 0, 1), moved(hind_l, 0, 1)))
    for i, st in enumerate(steps):
        tex.append(('down%d%s' % (i, bark), build('down', list(st))))
    behind = (head_back, lambda u, v: (u, v), 'gather')            # the head seen from behind, on the clinging body
    for n, f in (('cling', cling(behind)), ('cling_l', build('left')), ('cling_r', build('left', mirror=True)),
                 ('cling_t1', cling(behind, -1)), ('cling_t2', cling(behind, 1))):
        tex.append((n + bark, f))

    header = """# dormouse — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/dormouse_ref.png)
sprite dormouse
tags creature ground climber small mammal
anchor %d %d
palette
PALETTE
end
""" % SIDE[2:]
    clips = """
clip idle loop fps=5 : sit*20 sit_blink sit*12 sit_tail sit sit_tail sit*8 look*6 look_blink look*2 sit*6
clip eat loop fps=8 : eat eat2 eat eat2 eat eat eat2 eat
clip look loop fps=4 : look*8 look_blink sit*2
clip alert loop fps=4 : alert*10 alert_blink alert*4
clip flick loop fps=8 : groom groom2 groom groom2 groom groom2 groom sit*4 scratch*6 scratch_blink scratch*3 sit*3
clip sniff loop fps=6 : sniff sniff2 sniff sniff2 sniff*3
clip run loop fps=14 speed=55 : run0 run1 run2 run3
clip move loop fps=6 speed=16 : walk0 walk1
clip lie loop fps=2 : curl*3 curl2*3
clip lie_perch loop fps=3 : drape*10 drape_blink drape*4 drape_tail*3 drape*3 drape_sleep*24 drape_sleep_tail*2 drape_sleep*8
clip climb loop fps=10 speed=30 : climb0 climb1 climb2 climb3
clip climb_down loop fps=8 speed=22 : down0 down1 down2 down3
clip cling loop fps=5 : cling*4 cling_r*5 cling*2 cling_t1 cling_t2 cling_t1 cling*3 cling_l*5 cling*2
"""
    profile = """creature
  move ground climb
  lane 0.2
  speed walk=16 run=40 climb=24
  anim idle=idle move=move run=run look=look eat=eat sniff=sniff alert=alert groom=flick rest=lie climb=climb climb_down=climb_down cling=cling
  intents forage=4 wander=2 sniff=2 climb=6 look=3 groom=1 rest=2 hide=3 leave=2
  rest_time 10 30
  homes hollow bush
  fear 0.6
  curiosity 0.6
  size small
  point head 7 -12
end
end
"""
    emit_textured(out, header, tex, dict(body=(16, ''), hi=(6, ''), pink=(3, ''), nut=(2, '')),
                  dict(pupil=('e', '060606'), lid=('l', '4a4644'), nose=('N', 'b87c78')), clips, profile)


def mole(out):
    out.append("""# mole — pokes out of the ground, sniffs, vanishes
sprite mole
tags creature ground tiny mammal burrow
anchor 8 10
palette
  m 3a2c22 ~6
  l 2a2018 ~4
  L 1c1610 ~3
  b 3a3a40 ~4 z+1
  a 26262c ~3 z+1
  d 16161a ~2 z+1
  p b07a74 z+2
  q 8a5a56 z+2
  P c08e86 z+2
end
""")
    def parts(stage, sniff=0.0, paw=0.0):
        ps = [E(8.0, 9.6, 6.4, 2.6 + min(stage, 2) * 0.4, 0, 'mlL', 0.3)]
        if stage >= 1:
            hy = 8.6 - stage * 1.4
            if stage >= 2:
                ps.append(E(8.0, hy + 1.4, 3.6, 2.4, 0, 'bad', 0.2))
                ps.append(E(4.6 - paw, hy + 2.2, 1.4, 1.0, 0.3, 'PPq'))
                ps.append(E(11.4 + paw, hy + 2.2, 1.4, 1.0, -0.3, 'PPq'))
            ps.append(C(8.0, hy, 8.6 + sniff, hy - 1.6 - sniff * 0.5, 1.0, 0.6, 'ppq'))
            ps.append(E(8.0, hy + 0.6, 2.4, 1.6, 0, 'bad'))
            ps.append(E(8.0, 10.0, 6.4, 1.2, 0, 'mlL', 0.4))
        return ps
    for name, kw in (('mound', dict(stage=0)), ('emerge1', dict(stage=1)), ('emerge2', dict(stage=2)),
                     ('sniff', dict(stage=2, sniff=0.8)), ('dig', dict(stage=2, paw=1.0)),
                     ('dig2', dict(stage=2, paw=-0.4))):
        emit_frame(out, name, parts(**kw), 17, 11)
    out.append("""
clip idle loop fps=5 : emerge2*6 sniff emerge2 sniff emerge2*4 dig dig2 dig dig2 emerge2*3
clip appear once fps=5 : mound mound emerge1 emerge2
clip vanish once fps=5 : emerge2 emerge1 mound mound
clip sniff loop fps=7 : sniff emerge2 sniff sniff emerge2
clip dig loop fps=9 : dig dig2
creature
  move ground
  lane 0.95
  burrow 1
  speed walk=0.1 run=0.1
  anim idle=idle appear=appear vanish=vanish look=sniff sniff=sniff eat=dig move=dig
  intents sniff=4 look=3 vanish=3
  fear 0.7
  size tiny
  point head 0 -4
end
end
""")


def salamander(out):
    out.append("""# fire salamander — black with yellow spots, slow
sprite salamander
tags creature ground tiny amphibian slow
anchor 10 7
palette
  b 3a3634 ~3
  a 22201e ~2
  d 121010
  B 3a3634 z+1
  A 22201e z+1
  D 121010 z+1
  g 1a1816 z-2
  f 121010 z-2
  F 0a0808 z-2
  y d0a020 ~8
  Y a07818 ~5
  e 040404
  w b0b8c0 glow
end
""")
    def parts(phase, head_up=0.0):
        ps = []
        pts = []
        for i in range(7):
            x = 1.0 + i * 2.4
            y = 5.0 + math.sin(phase + i * 0.9) * 0.8 * (1.0 - i / 8.0)
            pts.append((x, y))
        radii = [0.5, 0.8, 1.1, 1.5, 1.7, 1.6, 1.4]
        legs = []
        for (lx, ly), off in ((pts[3], 0.0), (pts[5], math.pi)):
            s_ = math.sin(phase + off) * 1.4
            legs.append((lx, ly, lx + s_, 7.0))
            legs.append((lx, ly, lx - s_ + 0.6, 7.0))
        ps += [C(x0, y0, x1, y1, 0.6, 0.5, 'gfF') for (x0, y0, x1, y1) in legs[1::2]]
        ps += chain(pts, radii, 'bad')
        hx, hy = pts[-1][0] + 2.4, pts[-1][1] - head_up
        ps.append(E(hx, hy, 2.2, 1.5, -head_up * 0.3, 'bad'))
        ps += [C(x0, y0, x1, y1, 0.6, 0.5, 'BAD') for (x0, y0, x1, y1) in legs[0::2]]
        for i in (1, 3, 4, 5):
            ps.append(P(round(pts[i][0]), round(pts[i][1] - 0.6), 'y'))
        ps += [P(round(pts[2][0]) + 1, round(pts[2][1]), 'Y'), P(round(hx - 1), round(hy - 1), 'y'),
               P(round(hx + 0.6), round(hy - 0.6), 'e')]
        return ps
    for i in range(4):
        emit_frame(out, 'walk%d' % i, parts(i * math.pi / 2), 22, 8)
    emit_frame(out, 'look', parts(0.0, 1.0), 22, 8)
    out.append("""
clip idle loop fps=2 : walk0*8 look*4
clip walk loop fps=4 speed=3 : walk0 walk1 walk2 walk3
clip look loop fps=2 : look*6 walk0*2
creature
  move ground
  lane 0.7
  speed walk=3 run=5
  anim idle=idle move=walk run=walk look=look
  intents wander=6 look=2 rest=2 leave=2 hide=1
  homes log brushwood
  fear 0.1
  curiosity 0.2
  size tiny
  point head 6 -2
end
end
""")


def slug(out):
    out.append("""# slug (no shell)
sprite slug
tags creature ground tiny slow
anchor 7 4
palette
  m a05a2a ~6
  M 7a4020 ~4
  K 4a2614 ~2
  s c88a52
  o 1a100a
end
""")
    def parts(st):
        return [C(1.0 - st, 3.0, 11.0 + st, 3.0, 0.8, 1.3, 'mMK'),
                E(8.0 + st * 0.5, 2.2, 2.8, 1.4, 0, 'mMK'),
                C(11.6 + st, 2.4, 12.6 + st, 0.4, 0.35, 0.3, 'MKK'),
                P(round(12.8 + st), 0, 'o'), P(round(7 + st * 0.5), 2, 's')]
    emit_frame(out, 'crawl0', parts(0.0), 15, 5)
    emit_frame(out, 'crawl1', parts(1.0), 15, 5)
    out.append("""
clip idle loop fps=1 : crawl0
clip crawl loop fps=2 speed=1.2 : crawl0 crawl1
creature
  move ground
  lane 0.8
  speed walk=1.2 run=1.2
  anim idle=idle move=crawl run=crawl
  intents wander=6 rest=2 leave=1
  fear 0.1
  size tiny
end
end
""")


def stag_beetle(out):
    out.append("""# stag beetle
sprite stag_beetle
tags creature ground tiny insect
anchor 7 7
palette
  b 6a3a26 ~5 z+1
  a 4a2618 ~4 z+1
  d 2a140c ~2 z+1
  h 2a2220 z+1
  l 1a1412
  m 8a4a2a z+2
  M 5a2e1a z+2
  w d0a080 glow
end
""")
    def parts(step, threat=0.0):
        ps = []
        for i, x in enumerate((4, 6, 8)):
            dx = step if i % 2 == 0 else -step
            ps += [P(x + dx, 7, 'l'), P(x + dx - 1, 6, 'l')]
        ps += [E(5.6, 4.6, 3.6, 2.2, 0, 'bad'), E(10.0, 4.4 - threat * 0.6, 1.6, 1.4, 0, 'hhh'),
               C(10.8, 3.8 - threat, 13.4, 2.0 - threat * 2.0, 0.6, 0.4, 'mMM'),
               C(10.8, 4.6 - threat, 13.6, 4.0 - threat * 2.4, 0.5, 0.4, 'MMM'),
               P(4, 3, 'w')]
        return ps
    emit_frame(out, 'crawl0', parts(0), 15, 8)
    emit_frame(out, 'crawl1', parts(1), 15, 8)
    emit_frame(out, 'threat', parts(0, 1.0), 15, 8)
    out.append("""
clip idle loop fps=1 : crawl0*6 threat*3
clip crawl loop fps=7 speed=4 : crawl0 crawl1
clip threat loop fps=2 : threat*4 crawl0
creature
  move ground
  lane 0.7
  speed walk=4 run=7
  anim idle=idle move=crawl run=crawl alert=threat look=threat
  intents wander=7 look=2 leave=1
  fear 0.05
  size tiny
end
end
""")


def spider(out):
    """Spider on a thread — decoration: descends, hangs, pulls itself back up (an object under a branch)."""
    out.append("""# spider on a thread (an object, not a creature with intents)
sprite spider
tags detail hanging
anchor 4 0
palette
  t 9aaab0 a=90 glow
  b 3a3430 z+1
  a 241e1a z+1
  d 141010 z+1
  l 1a1614 z+1
  e c08040 glow
end
""")
    def parts(length, twitch=0):
        ps = [C(4.0, 0.0, 4.0, length - 1.0, 0.3, 0.3, 'ttt')]
        by = length + 1.2
        for side in (-1, 1):
            for k in range(4):
                y0 = by - 0.6 + k * 0.5
                ex = 4 + side * (2.6 + (k % 2) * 0.6 + (twitch if k == 1 else 0))
                ey = y0 + (k - 1.5) * 1.1
                ps.append(C(4 + side * 0.8, y0, ex, ey, 0.3, 0.3, 'lll'))
        ps += [E(4.0, by + 1.4, 1.6, 1.8, 0, 'bad'), E(4.0, by - 0.6, 1.1, 0.9, 0, 'bad'), P(4, round(by - 1), 'e')]
        return ps
    lens = [2, 5, 8, 11, 14, 17]
    for i, L in enumerate(lens):
        emit_frame(out, 'drop%d' % i, parts(L), 9, 24)
    emit_frame(out, 'twitch', parts(17, 1), 9, 24)
    out.append("""
clip idle loop fps=3 : drop0*12 drop1 drop2 drop3 drop4 drop5*10 twitch drop5*8 twitch drop5*4 drop4 drop3 drop2 drop1
clip drop once fps=4 : drop0 drop1 drop2 drop3 drop4 drop5
clip hang loop fps=2 : drop5*6 twitch
end
""")


# ==========================================================================
# DEER — a full animal with the shared quadruped skeleton
# ==========================================================================

def spirit_stag(out):
    """The spirit stag (thunderstorm): the deer made of electric blue energy. Built from the deer's own frames
    (their per-pixel classes): a bright glowing outline, a translucent deep-blue body lit from within by the
    deer's shading, veins of light drifting through it, antlers of white-blue fire with a crackle at the tips,
    sparks lifting off the back. Every pose comes in three shimmer variants (the veins and sparks move), so it is
    never still. Appear / vanish frames for the lightning that brings it and the one that takes it away.
    Everything glows (no fog) and is translucent (it does not hide what is behind it)."""
    cap = {}
    deer([], cap)
    tex = dict(cap['tex'])
    FW, FH = 64, 74

    def h2_(x, y, s_):
        return h2(x, y, s_)

    def vnoise(x, y, s_):
        x0, y0 = math.floor(x), math.floor(y)
        fx, fy = x - x0, y - y0
        fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
        a = h2_(x0, y0, s_) * (1 - fx) + h2_(x0 + 1, y0, s_) * fx
        b = h2_(x0, y0 + 1, s_) * (1 - fx) + h2_(x0 + 1, y0 + 1, s_) * fx
        return a * (1 - fy) + b * fy

    def energize(f, var, mode=None, k=1.0):
        """f = the deer frame (class, colour) per pixel -> spirit keys. mode: None / 'appear' / 'vanish',
        k = 0..1 how far it is in."""
        g = [['.'] * FW for _ in range(FH)]
        solid = [[f[y][x] is not None for x in range(FW)] for y in range(FH)]
        # distance to the edge (inside): the energy glows brightest at the rim, a dim translucent core
        INF = 99
        dist = [[0 if not solid[y][x] else INF for x in range(FW)] for y in range(FH)]
        for _ in range(2):
            for y in range(FH):
                for x in range(FW):
                    if dist[y][x]:
                        for dx, dy in ((-1, 0), (0, -1), (-1, -1), (1, -1)):
                            xx, yy = x + dx, y + dy
                            d = dist[yy][xx] + 1 if 0 <= xx < FW and 0 <= yy < FH else 1
                            dist[y][x] = min(dist[y][x], d)
            for y in range(FH - 1, -1, -1):
                for x in range(FW - 1, -1, -1):
                    if dist[y][x]:
                        for dx, dy in ((1, 0), (0, 1), (1, 1), (-1, 1)):
                            xx, yy = x + dx, y + dy
                            d = dist[yy][xx] + 1 if 0 <= xx < FW and 0 <= yy < FH else 1
                            dist[y][x] = min(dist[y][x], d)
        lums = [sum(e[1]) for row in f for e in row if e and e[1] and e[0] in ('body', 'near', 'far')]
        lo, hi = (min(lums), max(lums)) if lums else (0, 1)
        ph = var * 2.1
        for y in range(FH):
            for x in range(FW):
                e = f[y][x]
                if e is None:
                    continue
                cls, col = e[0], e[1]
                edge = dist[y][x] <= 1
                top = not (y > 0 and solid[y - 1][x])
                if cls in ('glow', 'eye'):
                    g[y][x] = 'E'
                    continue
                if cls == 'nose':
                    g[y][x] = 'O'
                    continue
                if cls in ('ant_far', 'ant_near'):
                    crack = h2_(x, y, 77 + var) > (0.80 if y > 8 else 0.55)
                    g[y][x] = 'A' if crack else 'a'
                    continue
                if edge:
                    g[y][x] = 'W' if top else 'o'
                    continue
                # inner light: strong just inside the rim, fading to a dim core; a hint of the deer's own
                # shading for the form; veins of light drifting through (two crossing currents)
                L = (sum(col) - lo) / max(1, hi - lo) if col else 0.5
                rim = max(0.0, 1.0 - (dist[y][x] - 2) / 4.0)
                n1 = vnoise(x * 0.2 + ph, y * 0.24 - ph * 0.6, 5)
                n2 = vnoise(x * 0.31 - ph * 0.7, y * 0.17 + ph * 0.4, 9)
                if abs(n1 - 0.5) < 0.03 or abs(n2 - 0.5) < 0.022:
                    g[y][x] = 'v'
                    continue
                if h2_(x, y, 313 + var) > 0.992:                 # a star-like point of light
                    g[y][x] = 'S'
                    continue
                v = rim * 0.75 + L * 0.25 + (n1 - 0.5) * 0.5
                lvl = min(5, max(0, int(v * 5.5)))
                if cls == 'far':
                    lvl = max(0, lvl - 2)
                g[y][x] = '012345'[lvl]
        # sparks lifting off the back and from the antler tips
        rnd = (var + 1) * 2654435761 & 0xffffffff
        tops = [(x, y) for y in range(FH) for x in range(FW) if solid[y][x] and not (y > 0 and solid[y - 1][x])]
        for i in range(7):
            rnd = (rnd * 1103515245 + 12345) & 0x7fffffff
            if not tops:
                break
            x, y = tops[rnd % len(tops)]
            up = 2 + (rnd >> 8) % 5
            sx, sy = x + ((rnd >> 12) % 3) - 1, y - up
            if 0 <= sx < FW and 0 <= sy < FH and g[sy][sx] == '.':
                g[sy][sx] = 'S' if (rnd >> 16) % 3 else 's'
        if mode:
            # appear: sparks gather, the outline draws itself, the body fills in; vanish: the reverse, brighter
            for y in range(FH):
                for x in range(FW):
                    c = g[y][x]
                    if c == '.':
                        continue
                    r = h2_(x, y, 991)
                    if mode == 'appear':
                        keep = r < k * 1.25 - (0.0 if c in 'WoAaE' else 0.35)
                    else:
                        keep = r > k * 1.1 - (0.25 if c in 'WoAaE' else 0.0)
                        if keep and mode == 'vanish' and k < 0.3 and c in '012345v':
                            c = 'W'                          # the strike: it flares up first
                    g[y][x] = c if keep else ('s' if r > 0.985 else '.')
            # loose sparks around the figure
            for i in range(int(18 * (1 - abs(k - 0.5) * 1.4))):
                rnd = (rnd * 1103515245 + 12345) & 0x7fffffff
                x, y = tops[rnd % len(tops)] if tops else (32, 40)
                sx, sy = x + ((rnd >> 8) % 11) - 5, y + ((rnd >> 12) % 13) - 8
                if 0 <= sx < FW and 0 <= sy < FH and g[sy][sx] == '.':
                    g[sy][sx] = 'S'
        return g

    header = """# spirit stag (thunderstorm) — generated by tools/sketch_rig.py from the deer's frames,
# coloured from the painted reference tools/ref/spirit_stag_ref.png (colour -> glow + translucency)
sprite spirit_stag
tags creature ground large glow
anchor 31 73
palette
PALETTE
end
"""
    # the painted reference: light on a near-black background; the stand cell fitted at scale 1.16, offset (-5, 1)
    BG = (5, 12, 17)
    REFS = RefSheet('tools/ref/spirit_stag_ref.png', {'stand': (-5.0, 1.0, 4 * 1.16)}, bg=BG, thresh=26)

    def paint(f, g, flare=False):
        """deer frame f (class, colour, cell, X, Y per pixel) + the energy mask g -> per pixel ('c', rgb) for a
        colour from the reference, or a special key: E eye, S / s sparks"""
        rows = []
        for y in range(FH):
            row = []
            for x in range(FW):
                ch, e = g[y][x], f[y][x]
                if ch == '.':
                    row.append(None)
                elif ch == 'E':
                    row.append(('E', None))
                elif e is None or len(e) < 5 or e[2] is None:
                    row.append(('S' if ch == 'S' else 's', None))      # a spark outside the body
                else:
                    c = REFS.sample('stand', e[3], e[4], 3.5) or (40, 110, 210)
                    if flare and ch == 'W':                            # the strike: it blazes up
                        c = tuple(int(c[j] + (236 - c[j]) * 0.75) for j in range(3))
                    elif ch == 'v':                                    # the light currents drifting through it
                        c = tuple(int(c[j] + ((150, 215, 255)[j] - c[j]) * 0.3) for j in range(3))
                    elif ch == 'S':                                    # a star point inside
                        c = tuple(int(c[j] + ((230, 246, 255)[j] - c[j]) * 0.65) for j in range(3))
                    if e[0] == 'far':
                        c = tuple(int(v * 0.8) for v in c)
                    row.append(('c', c))
            rows.append(row)
        return rows

    frames = []
    poses = ['stand', 'look', 'alert', 'alert_earl', 'alert_earr', 'graze', 'graze_up',
             'walk0', 'walk1', 'walk2', 'walk3', 'walk4', 'walk5', 'lie', 'lie_look', 'kneel', 'lie_prop']
    for name in poses:
        for v in range(3):
            frames.append(('%s_%d' % (name, v), paint(tex[name], energize(tex[name], v))))
    for i, k in enumerate((0.15, 0.4, 0.7, 1.0)):
        frames.append(('appear%d' % i, paint(tex['stand'], energize(tex['stand'], i, 'appear', k))))
    for i, k in enumerate((0.1, 0.35, 0.6, 0.85)):
        frames.append(('vanish%d' % i, paint(tex['stand'], energize(tex['stand'], i, 'vanish', k), flare=k < 0.3)))

    # the colours -> 30 palette entries; each one un-mixed from the dark background into a glow colour and a
    # translucency, so it looks like the painting on a dark night and lets the forest show through elsewhere
    from PIL import Image
    cols = [e[1] for _, fr in frames for row in fr for e in row if e and e[0] == 'c']
    im = Image.new('RGB', (len(cols), 1))
    im.putdata(cols)
    NC = 30
    pal = im.quantize(colors=NC, method=Image.Quantize.MEDIANCUT).getpalette()[:3 * NC]
    pool = iter(k for k in 'abcdfghijklmnopqrtuvwxyzABCDFGHIJKLMNOPQRTUVWXYZ0123456789')
    entries, lines = [], []
    mb = max(BG)
    for i in range(NC):
        c = tuple(pal[3 * i:3 * i + 3])
        a = min(1.0, max(0.42, (max(c) - mb) / (235.0 - mb)))      # the core: a dark blue veil, never clear glass
        em = tuple(max(0, min(255, int(BG[j] + (c[j] - BG[j]) / a))) for j in range(3))
        k = next(pool)
        entries.append((c, k))
        al = int(round(a * 255))
        lines.append('  %s %02x%02x%02x glow%s' % (k, em[0], em[1], em[2], '' if al >= 250 else ' a=%d' % al))
    lines += ['  E ffffff glow', '  S e0f6ff glow', '  s 6aa8ff glow a=160']

    def key_of(e):
        if e is None:
            return '.'
        if e[0] != 'c':
            return e[0]
        c = e[1]
        return min(entries, key=lambda q: (q[0][0] - c[0]) ** 2 + (q[0][1] - c[1]) ** 2 + (q[0][2] - c[2]) ** 2)[1]

    out.append(header.replace('PALETTE', chr(10).join(lines)))
    for name, fr in frames:
        emit_rows(out, name, [[key_of(e) for e in row] for row in fr])
    out.append("""
clip idle loop fps=5 : stand_0*3 stand_1*3 stand_2*3 stand_1*2 stand_0*3 look_0*3 look_1*3 look_2*3 look_1*2 stand_2*3
clip look loop fps=5 : look_0*3 look_1*3 look_2*3 look_1*3
clip alert loop fps=5 : alert_0*2 alert_earl_1*3 alert_2*2 alert_earr_0*3 alert_1*2
clip graze loop fps=4 : graze_0*3 graze_1*3 graze_2*3 graze_up_1*2 graze_0*2
clip walk loop fps=5 speed=6 : walk0_0 walk1_1 walk2_2 walk3_0 walk4_1 walk5_2
clip lie loop fps=3 : lie_0*4 lie_1*4 lie_2*4 lie_look_0*4 lie_look_1*4 lie_look_2*3 lie_1*3
clip lie_in once fps=4 : kneel_0 kneel_1 lie_prop_0 lie_prop_1
clip lie_out once fps=4 : lie_prop_1 lie_prop_0 kneel_1 kneel_0
clip appear once fps=6 : appear0 appear1 appear2 appear3 appear3
clip vanish once fps=8 : vanish0 vanish0 vanish1 vanish2 vanish3
""")
    out.append("""creature
  move ground
  lane 0.1
  speed walk=6 run=6
  anim idle=idle move=walk run=walk look=look|alert alert=alert eat=graze sniff=graze rest=lie appear=appear vanish=vanish
  intents look=3 wander=3 forage=1.2 rest=1
  rest_time 5 12
  fear 0
  curiosity 0.7
  scares rabbit squirrel mouse dormouse hedgehog mole frog salamander weasel fox badger wildcat boar deer dhole
  aura 150          # the forest falls still: the creatures hide while it is there
  size large
  rare 1
  point head 20 -65
end
end
""")


def emit_rows(out, name, grid):
    out.append('frame %s' % name)
    for row in grid:
        out.append('|' + ''.join(row).rstrip('.').ljust(1, '.'))
    out.append('')


def deer(out, capture=None):
    """Deer — one sculpted silhouette instead of ellipses: the torso is a smooth outline through anatomical
    points (croup, back, withers, brisket, deep girth, tucked belly, haunch), the neck and the head join it in the
    same piece (no seams). Volume comes from shading clipped to the body: a light band along the back and the
    neck, a lighter haunch and shoulder, a dark underside, a cream belly. White patches belong to what moves:
    the throat patch to the head, the tail flags up white when it runs."""
    DY = 16.0                      # room above the head for the antlers
    G = 57.4 + DY
    PIV = (29.0, 42.0)             # the torso pitches around this point

    def rot(px, py, cx, cy, ang):
        c_, s_ = math.cos(ang), math.sin(ang)
        dx, dy = px - cx, py - cy
        return cx + dx * c_ - dy * s_, cy + dx * s_ + dy * c_

    def antlers(hx, hy, ha):
        ps = []
        da = ha - 0.35              # the antlers rotate together with the head
        for keys, dx in (('xXX', 1.6), ('yYY', -0.8)):
            bx, by = hx - 1.0 + dx, hy - 2.8
            segs = [((bx, by), (bx - 4.0, by - 9.0), 1.1, 0.8),          # main beam
                    ((bx - 4.0, by - 9.0), (bx - 1.6, by - 19.0), 0.8, 0.5),
                    ((bx - 1.0, by - 3.0), (bx + 3.4, by - 6.6), 0.7, 0.4),   # brow tine
                    ((bx - 3.6, by - 9.8), (bx + 1.0, by - 13.4), 0.6, 0.4),  # bez tine
                    ((bx - 2.4, by - 15.4), (bx + 2.0, by - 19.4), 0.55, 0.35),  # crown
                    ((bx - 1.6, by - 19.0), (bx - 4.4, by - 21.4), 0.5, 0.3)]
            for (p0, p1, r0, r1) in segs:
                x0, y0 = rot(p0[0], p0[1], hx, hy, da)
                x1, y1 = rot(p1[0], p1[1], hx, hy, da)
                ps.append(C(x0, y0, x1, y1, r0, r1, keys))
        return ps

    # torso outline, facing right (absolute frame coordinates)
    TORSO = [(12.2, 35.6),  # tail base
             (16.4, 32.8),  # croup (a little higher than the back)
             (22.4, 33.8),  # loin
             (29.0, 34.6),  # back (the slight dip behind the withers)
             (35.6, 33.2),
             (40.0, 30.8),  # withers
             (44.8, 34.6),
             (48.0, 40.8),  # point of the chest
             (46.8, 47.4),
             (42.0, 51.6),  # deep girth behind the front legs
             (34.6, 51.2),
             (27.6, 48.6),  # belly tucks up towards the flank
             (22.8, 47.4),
             (19.6, 49.0),  # (the thighs are separate pieces that follow the hind legs, see parts())
             (13.6, 48.4),
             (10.2, 45.0),  # buttock
             (9.8, 39.4)]
    HIPS = dict(nf=(40.5, 46.5), ff=(42.5, 46.5), nh=(19.5, 45.5), fh=(17.0, 45.5))
    GS, GG = {}, {}                # geometry of the reference poses (stand; gal3 for the raised tail)
    LENS = {True: (13.0, 14.2), False: (14.0, 14.8)}          # front: upper, lower; hind: thigh+gaskin, cannon

    def tf(dy, pitch):
        def f(x, y):
            x, y = rot(x, y, PIV[0], PIV[1], pitch)
            return x, y + dy
        return f

    def hips(dy=0.0, pitch=0.0):
        t = tf(dy, pitch)
        return {k: t(*v) for k, v in HIPS.items()}

    def ik_legs(feet, dy=0.0, pitch=0.0):
        hp = hips(dy, pitch)
        return {k: leg_ik(hp[k], feet[k], *LENS[k[1] == 'f'], 1 if k[1] == 'f' else -1) for k in feet}

    def stand_legs(dy=0.0, pitch=0.0):
        hp = hips(dy, pitch)
        return ik_legs({k: (x + (0.5 if k[1] == 'f' else 1.2), G) for k, (x, y) in hp.items()}, dy, pitch)

    def draw_leg(L, near, front):
        hx, hy, kx, ky, fx, fy = L
        r0 = 2.5 if front else 3.3
        r1 = 1.0
        rk = 1.6 if front else 1.8
        keys, hoof = ('BAD', 'kKK') if near else ('gfF', 'jJJ')
        return [C(hx, hy, kx, ky, r0, rk, keys),
                C(kx, ky, fx, fy, rk * 0.8, r1, keys),
                C(kx + (fx - kx) * 0.6, ky + (fy - ky) * 0.6, fx, fy, r1 * 1.1, r1, hoof)]

    # ---------------------------------------------------------------------------------------------
    # geometry of one pose (everything the shapes and the texture mapping need)
    def geom(pose):
        dy, pitch = pose.get('dy', 0.0), pose.get('pitch', 0.0)
        t = tf(dy, pitch)

        def tinv(x, y):
            return rot(x, y - dy, PIV[0], PIV[1], -pitch)
        hx, hy, ha = pose['head']
        ca, sa = math.cos(ha), math.sin(ha)

        def hr(x, y):                               # a point relative to the head (rotated with it)
            return hx + x * ca - y * sa, hy + x * sa + y * ca
        g = dict(pose=pose, t=t, tinv=tinv, head=(hx, hy, ha), hr=hr)
        g['torso'] = Poly([t(*q) for q in TORSO])
        # the neck: a swept tube from its base in the chest to the back of the head (never twists into a hole),
        # thick all the way up, arched a little when it leans forward
        base = t(41.6, 38.6)
        top = hr(-2.6, 0.6)
        mx, my = (base[0] + top[0]) / 2, (base[1] + top[1]) / 2
        ddx, ddy = top[0] - base[0], top[1] - base[1]
        dl = math.hypot(ddx, ddy) or 1.0
        nx, ny = ddy / dl, -ddx / dl
        if ny > 0:
            nx, ny = -nx, -ny
        arch = 1.4 * abs(ddx) / dl
        g['neckpts'] = [base, (mx + nx * arch, my + ny * arch), top]
        g['neckr'] = [6.6, 5.3, 3.9]
        g['skull'] = (hx, hy, 5.0, 3.6, ha)
        g['muzzle'] = (hr(1.0, 0.8), hr(9.0, 1.8), 2.8, 1.5)
        legs = pose['legs']
        g['legs'] = legs
        g['thighs'] = {}
        for k in ('nh', 'fh'):
            lhx, lhy, lkx, lky = legs[k][:4]
            g['thighs'][k] = ((lhx + 0.6, lhy - 2.0), (lhx + (lkx - lhx) * 0.5, lhy + (lky - lhy) * 0.5), 5.4, 3.4)
        ex, ey, el, er = pose.get('ear', (-2.4, -2.6, 4.6, 1.9))
        lean = pose.get('earlean', -0.4)
        g['ear_far'] = ((hx + ex + 1.2, hy + ey), (hx + ex + 1.6, hy + ey - el), er, 0.4)
        g['ear_near'] = ((hx + ex, hy + ey), (hx + ex + lean, hy + ey - el), er, 0.4)
        b0 = t(12.6, 36.0)
        g['tail_up'] = pose.get('tail') == 'up'
        g['tail'] = (b0, t(10.2, 31.4), 2.3, 1.8) if g['tail_up'] else (b0, t(11.0, 40.4), 1.7, 1.3)
        g['eye'] = hr(1.6, -0.8)
        g['nose'] = hr(9.4, 1.8)
        return g

    # ---------------------------------------------------------------------------------------------
    # texture mapping: every part knows where its pixels are on the same part of a reference pose, and the
    # colours come from the painted reference (tools/ref/deer_ref.png: the frames stand ... lie_look, painted
    # over); so all frames share one coat, whatever the pose
    def seg_uv(seg, x, y):
        (x0, y0), (x1, y1), r0, r1 = seg
        vx, vy = x1 - x0, y1 - y0
        L = math.hypot(vx, vy) or 1e-6
        u = ((x - x0) * vx + (y - y0) * vy) / (L * L)
        d = ((x - x0) * -vy + (y - y0) * vx) / L
        r = r0 + (r1 - r0) * min(1.0, max(0.0, u))
        return u, d / max(r, 0.3)

    def seg_at(seg, u, v):
        (x0, y0), (x1, y1), r0, r1 = seg
        vx, vy = x1 - x0, y1 - y0
        L = math.hypot(vx, vy) or 1e-6
        r = r0 + (r1 - r0) * min(1.0, max(0.0, u))
        return x0 + vx * u - vy / L * v * r, y0 + vy * u + vx / L * v * r

    def seg_map(gseg, sseg):
        return lambda x, y: seg_at(sseg, *seg_uv(gseg, x, y))

    def neck_segs(g):
        p, r = g['neckpts'], g['neckr']
        return [(p[0], p[1], r[0], r[1]), (p[1], p[2], r[1], r[2])]

    def neck_map(g, sg):
        gs, ss = neck_segs(g), neck_segs(sg)

        def f(x, y):
            best = None
            for i in (0, 1):
                u, v = seg_uv(gs[i], x, y)
                uc = min(1.0, max(0.0, u))
                q = seg_at(gs[i], uc, 0.0)
                d = math.hypot(x - q[0], y - q[1])
                if best is None or d < best[0]:
                    best = (d, i, u, v)
            _, i, u, v = best
            return seg_at(ss[i], u, v)
        return f

    def head_map(g, sg):
        hx, hy, ha = g['head']
        sx, sy, sa = sg['head']
        return lambda x, y: rot(x - hx + sx, y - hy + sy, sx, sy, sa - ha)

    def leg_segs(L):
        hx, hy, kx, ky, fx, fy = L
        return L

    def tagged(part, cls, src, cell='stand'):
        part.cls, part.src, part.cell = cls, src, cell
        return part

    def parts(pose):
        g = geom(pose)
        sg = GS                                     # the reference pose (stand)
        hx, hy, ha = g['head']
        torso = g['torso']
        neck = chain(g['neckpts'], g['neckr'], 'bad')[0]
        skull = E(*g['skull'])
        m0, m1, mr0, mr1 = g['muzzle']
        muzzle = C(m0[0], m0[1], m1[0], m1[1], mr0, mr1)
        thighs = {k: C(a[0], a[1], b[0], b[1], r0, r1) for k, (a, b, r0, r1) in g['thighs'].items()}
        hmap, nmap = head_map(g, sg), neck_map(g, sg)
        tmaps = {k: seg_map(g['thighs'][k], sg['thighs'][k]) for k in thighs}

        def body_src(x, y):
            if skull.inside(x, y) or muzzle.inside(x, y):
                return hmap(x, y)
            if torso.inside(x, y):
                return g['tinv'](x, y)
            if neck.inside(x, y):
                return nmap(x, y)
            for k, th in thighs.items():
                if th.inside(x, y):
                    return tmaps[k](x, y)
            return g['tinv'](x, y)

        ps = []
        a, b, r0, r1 = g['ear_far']
        ps.append(tagged(C(a[0], a[1], b[0], b[1], r0, r1, 'gfF'), 'far', seg_map(g['ear_far'], sg['ear_far'])))
        for k, near in (('ff', False), ('fh', False), ('nf', True), ('nh', True)):
            L, S = g['legs'][k], sg['legs'][k]
            up_g, up_s = ((L[0], L[1]), (L[2], L[3]), 1, 1), ((S[0], S[1]), (S[2], S[3]), 1, 1)
            lo_g, lo_s = ((L[2], L[3]), (L[4], L[5]), 1, 1), ((S[2], S[3]), (S[4], S[5]), 1, 1)
            front = k[1] == 'f'
            pieces = draw_leg(L, near, front)
            cls = 'near' if near else 'far'
            ps.append(tagged(pieces[0], cls, seg_map(up_g, up_s)))
            ps.append(tagged(pieces[1], cls, seg_map(lo_g, lo_s)))
            ps.append(tagged(pieces[2], cls, seg_map(lo_g, lo_s)))
        ps.append(tagged(Merge([torso, neck, skull, muzzle] + list(thighs.values()), 'bad', 0.06), 'body', body_src))
        a, b, r0, r1 = g['tail']
        if g['tail_up']:
            ps.append(tagged(C(a[0], a[1], b[0], b[1], r0, r1, 'bad'), 'body', seg_map(g['tail'], GG['tail']), 'gal3'))
        else:
            ps.append(tagged(C(a[0], a[1], b[0], b[1], r0, r1, 'bad'), 'body', g['tinv']))
        a, b, r0, r1 = g['ear_near']
        ps.append(tagged(C(a[0], a[1], b[0], b[1], r0, r1, 'BAD'), 'near', seg_map(g['ear_near'], sg['ear_near'])))
        for piece in antlers(hx, hy, ha):
            ps.append(tagged(piece, 'ant_far' if piece.keys[0] == 'x' else 'ant_near', hmap))
        ox, oy = g['eye']
        if pose.get('eye', 1):
            ps += [tagged(P(round(ox), round(oy), 'E'), 'glow', None), tagged(P(round(ox) + 1, round(oy), 'e'), 'eye', None)]
        else:
            ps.append(tagged(P(round(ox), round(oy), 'q'), 'shut', None))
        nx_, ny_ = g['nose']
        ps.append(tagged(P(round(nx_), round(ny_), 'n'), 'nose', None))
        return ps

    # the reference: where each painted frame sits in the image (column, row, scale, offset — fitted)
    REF = 'tools/ref/deer_ref.png'
    CELLS = {'stand': (0, 0, 1.170, 2, 0), 'gal3': (0, 1, 1.170, 0, 0)}
    _ref = {}

    def ref_px():
        if 'px' not in _ref:
            from PIL import Image
            here = os.path.dirname(os.path.abspath(__file__))
            im = Image.open(os.path.join(here, '..', REF) if not os.path.exists(REF) else REF).convert('RGB')
            _ref['im'], _ref['px'] = im, im.load()
        return _ref['px'], _ref['im'].size

    def ref_opaque(c):
        return abs(c[0] - 12) + abs(c[1] - 16) + abs(c[2] - 19) > 40

    def sample(cell, X, Y):
        px, (iw, ih) = ref_px()
        col, row, sc, ox, oy = CELLS[cell]
        P_ = 4 * sc
        bx, by = 39 + col * 264 * sc + ox, 57 + row * 304 * sc + oy
        for rad in (0.0, 0.7, 1.4, 2.1, 2.8):           # off the painted silhouette: the nearest painted spot
            for ang in ((0,) if rad == 0 else range(0, 360, 45)):
                qx = X + rad * math.cos(math.radians(ang))
                qy = Y + rad * math.sin(math.radians(ang))
                cx, cy = bx + qx * P_, by + qy * P_
                got = []
                for ddx in (-1, 0, 1):
                    for ddy in (-1, 0, 1):
                        rx, ry = int(cx + ddx), int(cy + ddy)
                        if 0 <= rx < iw and 0 <= ry < ih and ref_opaque(px[rx, ry]):
                            got.append(px[rx, ry])
                if len(got) >= 5:                          # the median keeps the crisp pixel-art detail
                    got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
                    return got[len(got) // 2]
        return None

    def textured(pose):
        """(class, colour) per pixel, or None."""
        ps = parts(pose)
        owner = [[None] * 64 for _ in range(74)]
        render(ps, 64, 74, 0.0, (32, 37), 1, owner)
        out = [[None] * 64 for _ in range(74)]
        for y in range(74):
            for x in range(64):
                oi = owner[y][x]
                if oi is None:
                    continue
                part = ps[oi]
                if part.src is None:
                    out[y][x] = (part.cls, None)
                    continue
                X, Y = part.src(x + 0.5, y + 0.5)
                out[y][x] = (part.cls, sample(part.cell, X, Y), part.cell, X, Y)   # (+ where: the spirit stag maps onto it)
        return out

    header = """# deer (full animal) — generated by tools/sketch_rig.py (one sculpted silhouette, jointed legs, coat from tools/ref/deer_ref.png)
sprite deer
tags creature ground large mammal rare
anchor 31 73
palette
PALETTE
end
"""
    SL = stand_legs()
    stand = dict(head=(50.4, 24.0, 0.35), legs=SL)
    look = dict(stand, head=(48.6, 21.4, 0.05))
    alert = dict(stand, head=(47.6, 19.6, -0.1), ear=(-1.8, -2.8, 4.4, 1.6))
    graze = dict(stand, head=(49.4, 62.8, 1.2))
    poses = [
        ('stand', stand),
        ('stand_blink', dict(stand, eye=0)),
        ('ears', dict(stand, ear=(-2.6, -1.8, 4.0, 1.6))),
        ('look', look),
        ('look_blink', dict(look, eye=0)),
        ('alert', alert),
        ('graze', graze),
        ('graze2', dict(graze, head=(49.8, 63.8, 1.3))),
        ('graze_blink', dict(graze, eye=0)),
        ('graze_up', dict(stand, head=(50.6, 49.0, 0.8))),
        ('alert_earl', dict(alert, ear=(-2.8, -2.0, 4.0, 1.9), earlean=-1.4)),
        ('alert_earr', dict(alert, ear=(-1.2, -3.0, 4.6, 1.4), earlean=0.8)),
    ]

    def running(dy, legs, pitch=0.0, **kw):
        d = dict(dy=dy, pitch=pitch, legs=legs, head=(53.0, 30.0 - dy * 0.5, 0.45), ear=(-2.6, -1.6, 4.0, 1.6),
                 earlean=-1.4, tail='up')
        d.update(kw)
        return d

    # gallop (8 frames): a rotary gallop, far hind -> near hind -> far fore -> near fore; legs leave the ground
    # straight, fold under the body as they swing forward, reach out straight to land
    NG = 8
    cg = dict(hips=HIPS)
    for i in range(NG):
        legs, bob = quad_gallop(cg, i / NG, G, lens=LENS,
                                offs=dict(fh=0.0, nh=0.14, ff=0.46, nf=0.60),
                                land={True: 0.34, False: 0.22}, push={True: -0.30, False: -0.36},
                                swing={
                                    True: [(0.18, -0.55, 0.97), (0.45, -0.05, 0.55), (0.78, 0.62, 0.98)],
                                    False: [(0.22, -0.78, 0.99), (0.58, -0.10, 0.62), (0.85, 0.32, 0.95)],
                                })
        poses.append(('gal%d' % i, running(bob, legs)))

    # bound (a long leap, driven frame by frame by ST_BOUND, which also lifts the whole deer along the arc):
    # gather -> launch (hind legs push off straight, nose up) -> stretched flight -> landing on the front legs
    H = 46.5
    def leap(dy, pitch, feet, head):
        return running(dy, ik_legs({k: (x, y + dy) for k, (x, y) in feet.items()}, dy, pitch), pitch, head=head)
    poses += [
        ('bound0', leap(3.0, 0.04, dict(nf=(38.0, G - 3.0), ff=(40.0, G - 3.5), nh=(27.0, G - 3.0), fh=(25.0, G - 3.5)),
                        (52.6, 32.0, 0.6))),
        ('bound1', leap(-2.0, -0.12, dict(nf=(45.0, H + 13.0), ff=(48.0, H + 11.0), nh=(7.0, G - 1.0), fh=(5.0, G - 3.0)),
                        (52.6, 24.0, 0.3))),
        ('bound2', leap(-1.0, 0.0, dict(nf=(58.0, H + 17.0), ff=(60.0, H + 14.0), nh=(5.0, H + 15.0), fh=(3.0, H + 12.0)),
                        (53.4, 27.0, 0.35))),
        ('bound3', leap(0.0, 0.1, dict(nf=(48.0, G), ff=(51.0, G - 2.0), nh=(26.0, H + 16.0), fh=(24.0, H + 14.0)),
                        (53.0, 32.0, 0.55))),
    ]

    # lying down: the body on the ground, the legs folded under it (the forelegs tucked forward), the head up
    LD = 21.0
    lie_legs = ik_legs({k: (x + (11.0 if k[1] == 'f' else 10.0), G - 0.6) for k, (x, y) in hips(LD).items()}, LD)
    # one step before lying (and after, getting up): the body down, the chest still propped on the forelegs
    lie_prop = dict(dy=LD, legs=dict(lie_legs), head=(49.0, 42.0, 0.3))
    # the forelegs folded right under the chest: the knee on the ground at the front of the chest, the cannon
    # and the hoof tucked back beneath the body (only the knee shows) — not propped up as when it gets up
    for k, kdx, fdx in (('nf', 4.6, -4.0), ('ff', 4.0, -3.0)):
        hx_, hy_ = hips(LD)[k]
        lie_legs[k] = (hx_, hy_, hx_ + kdx, G - 1.2, hx_ + fdx, G - 0.8)
    lie = dict(dy=LD, legs=lie_legs, head=(49.0, 42.0, 0.3))
    # half way down (and up): kneeling on the front legs, the hind still standing
    KD, KP = 9.0, 0.22
    kh = hips(KD, KP)
    kneel_legs = ik_legs(dict(nf=(kh['nf'][0] + 10.0, G - 0.6), ff=(kh['ff'][0] + 10.0, G - 0.6),
                              nh=(kh['nh'][0] + 1.0, G), fh=(kh['fh'][0] + 1.0, G)), KD, KP)
    poses += [
        ('lie', lie),
        ('lie_blink', dict(lie, eye=0)),
        ('lie_ears', dict(lie, ear=(-2.8, -2.0, 4.0, 1.9), earlean=-1.4)),
        ('lie_look', dict(lie, head=(47.4, 39.0, 0.0))),
        ('kneel', dict(dy=KD, pitch=KP, legs=kneel_legs, head=(51.0, 40.0, 0.45))),
        ('lie_prop', lie_prop),
    ]

    # walk: a four-beat walk (near hind, near fore, far hind, far fore), a gentle nod of the head
    NW = 6
    for i in range(NW):
        ph = i * 2 * math.pi / NW
        bob = 0.3 * math.sin(2 * ph)
        feet = {}
        for k, off in (('nh', 0.0), ('nf', math.pi / 2), ('fh', math.pi), ('ff', 3 * math.pi / 2)):
            hx_, hy_ = HIPS[k]
            feet[k] = legs_walk(ph + off, hx_ + (0.5 if k[1] == 'f' else 1.2), hy_ + bob, G, G - hy_, 0.3, 2.2)
        poses.append(('walk%d' % i, dict(dy=bob, legs=ik_legs(feet, bob),
                                         head=(50.4, 24.0 + 0.8 * math.sin(2 * ph + 1.0), 0.38))))

    clips = """
clip idle loop fps=4 : stand*14 stand_blink stand*8 ears ears stand*6 look*6 look_blink look*4 stand*4
clip look loop fps=4 : look*8 look_blink look*6 stand*2
clip alert loop fps=4 : alert*6 alert_earl*4 alert*3 alert_earr*4 alert*2 look_blink alert*3
clip lie loop fps=3 : lie*12 lie_blink lie*8 lie_ears lie_ears lie*6 lie_look*8 lie_blink lie_look*3 lie*6
clip lie_in once fps=4 : kneel kneel lie_prop lie_prop
clip lie_out once fps=4 : lie_prop lie_prop kneel kneel
clip bound once fps=4 : bound0 bound1 bound2 bound3
clip graze loop fps=5 : graze graze2 graze graze2 graze graze2 graze_blink graze graze2 graze graze2 graze*4 graze_up graze_up graze*2
clip walk loop fps=7 speed=13 : walk0 walk1 walk2 walk3 walk4 walk5
clip run loop fps=10 speed=48 : gal0 gal1 gal2 gal3 gal4 gal5 gal6 gal7
"""
    profile = """creature
  move ground
  lane -0.1
  speed walk=13 run=48
  anim idle=idle move=walk run=run look=look alert=alert eat=graze sniff=graze rest=lie
  intents forage=7 look=3 wander=2 leave=3 rest=2
  rest_time 15 45
  wary 1            # while grazing it lifts its head now and then, listens, and sometimes bolts
  bound 50 9        # it bolts in leaps: length and height (px), frames bound0..bound3
  homes edge
  fear 0.5
  curiosity 0.3
  size large
  rare 1
  point head 20 -65
end
end
"""
    pd = dict(poses)
    GS.update(geom(pd['stand']))
    GG.update(geom(pd['gal3']))
    tex = [(name, textured(pose)) for name, pose in poses]
    if capture is not None:                       # the spirit stag is made from these frames
        capture['tex'] = tex

    # per class: the colours -> a small palette (median cut), each class its own depth
    CLS = dict(body=(28, ''), near=(10, ' z+1'), far=(8, ' z-2'), ant_far=(5, ' z-1'), ant_near=(6, ''))   # antlers at the body's depth: a deer behind must not poke them through one in front
    from PIL import Image
    pool = iter('abcdfghijklmoprstuvxyzABCDFGHIJKLMNOPQRSTUVWXYZ0123456789')
    keymap, lines = {}, []
    for cls, (ncol, z) in CLS.items():
        cols = [c for _, f in tex for row in f for e in row if e and e[0] == cls and e[1] for c in [e[1]]]
        if not cols:
            continue
        im = Image.new('RGB', (len(cols), 1))
        im.putdata(cols)
        q = im.quantize(colors=ncol, method=Image.Quantize.MEDIANCUT)
        pal = q.getpalette()[:3 * ncol]
        entries = []
        for i in range(ncol):
            c = tuple(pal[3 * i:3 * i + 3])
            k = next(pool)
            entries.append((c, k))
            lines.append('  %s %02x%02x%02x%s' % (k, c[0], c[1], c[2], z))
        keymap[cls] = entries
    lines += ['  E b8e070 glow', '  e 060604', '  n 1a1210', '  q 2a1a10']
    special = dict(glow='E', eye='e', nose='n', shut='q')

    def nearest(cls, c):
        if c is None:
            c = keymap[cls][len(keymap[cls]) // 2][0]
        return min(keymap[cls], key=lambda e: (e[0][0] - c[0]) ** 2 + (e[0][1] - c[1]) ** 2 + (e[0][2] - c[2]) ** 2)[1]

    out.append(header.replace('PALETTE', '\n'.join(lines)))
    for name, f in tex:
        out.append('frame %s' % name)
        for row in f:
            out.append('|' + ''.join('.' if e is None else special[e[0]] if e[0] in special else nearest(e[0], e[1])
                                     for e in row).rstrip('.').ljust(1, '.'))
        out.append('')
    out.append(clips)
    out.append(profile)


# ==========================================================================
# DHOLE (Asiatic wild dog) — a wild dog from the shared skeleton, lives in a pack
# ==========================================================================

def dhole(out):
    """Dhole (Asiatic wild dog) coloured straight from the painted reference tools/ref/dhole_ref_all.png (painted
    over tools/ref/dhole_grid_all.png: 5 x 4 poses), like the fox: every sprite pixel is the median of 4 x 4 samples
    of the painting. The painted poses are used as they are; walking and galloping swing the painted stand's legs
    round their hips; the other variants only move a head, a tail or a foot by whole pixels. The eye is one dark
    pixel on the painted eye (the pixel that sampled it, so it moves with the head), the nose a dark pixel on the
    tip of the snout."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'dhole_ref_all.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 6.8                                  # reference px per sprite px (a little bigger than the fox)
    FW, FH, OX, OY = 41, 30, 20, 28           # frame size and anchor (the bottom row of the feet)
    # the geometry below is in "cell units" (u, v): 1 unit = 7.25 reference px, the anchor at (19, 26.5)
    U0, V0, US = 19.0, 26.5, 7.25
    PX = SP / US                              # one sprite pixel in cell units
    CELLS = ['stand', 'look', 'alert', 'sniff', 'sit',
             'howl', 'lie', 'sleep', 'bow', 'pcrouch',
             'walk', 'run', 'whistle', 'greet', 'tug',
             'curl', 'roll', 'side', 'drink', 'carry']
    # the painted eyes (reference px, found by find_figures.py --eyes): only hints, find_eye measures them
    EYEHINT = dict(stand=(242, 85), look=(562, 78), alert=(884, 73), sniff=(1208, 166), sit=(1483, 78),
                   howl=(194, 315), lie=(559, 374), bow=(1206, 374), pcrouch=(1530, 374),
                   run=(566, 587), whistle=(874, 547), greet=(1206, 599), tug=(1533, 639), curl=(214, 915),
                   roll=(556, 884), side=(884, 910), drink=(1209, 914), carry=(1521, 813))

    def cell_xy(cell):
        i = CELLS.index(cell)
        return 159.5 + 319.0 * (i % 5), (207.0, 451.0, 698.0, 943.0)[i // 5]

    def opaque(c):
        return abs(c[0] - 11) + abs(c[1] - 15) + abs(c[2] - 18) > 24

    def sample(cell, u, v):
        """the painted colour at cell point (u, v), or None off the dhole: 4 x 4 samples over one sprite pixel,
        at least 6 of them on the dhole, their median colour"""
        ax, gy = cell_xy(cell)
        cx, cy = ax + (u - U0) * US, gy + (v - V0) * US
        got = []
        for dx in (-0.3, -0.1, 0.1, 0.3):
            for dy in (-0.3, -0.1, 0.1, 0.3):
                rx, ry = int(cx + dx * SP), int(cy + dy * SP)
                if 0 <= rx < RW and 0 <= ry < RH and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < 6:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    def find_eye(cell):
        """The painted eye: the centre of the dark spot nearest to the hint, in cell units."""
        ax, gy = cell_xy(cell)
        hx, hy = EYEHINT[cell]
        R = 9
        dark = {(x, y) for x in range(int(hx) - R, int(hx) + R) for y in range(int(hy) - R, int(hy) + R)
                if sum(rpx[x, y]) < 110}
        best, bd = (hx, hy), 1e9
        while dark:
            st, comp = [dark.pop()], []
            while st:
                q = st.pop()
                comp.append(q)
                for ddx in (-1, 0, 1):
                    for ddy in (-1, 0, 1):
                        n_ = (q[0] + ddx, q[1] + ddy)
                        if n_ in dark:
                            dark.remove(n_)
                            st.append(n_)
            if len(comp) < 6:
                continue
            cx = sum(q[0] for q in comp) / len(comp)
            cy = sum(q[1] for q in comp) / len(comp)
            d = (cx - hx) ** 2 + (cy - hy) ** 2
            if d < bd:
                best, bd = (cx, cy), d
        return U0 + (best[0] - ax) / US, V0 + (best[1] - gy) / US

    EYES = {c: find_eye(c) for c in EYEHINT}

    def turn(pivot, ang, stretch=1.0):
        """the inverse of turning a region by ang round pivot (+ = counter-clockwise on the screen: a hanging leg's
        foot goes forward), shortening it along a leg by `stretch`"""
        px_, py_ = pivot
        c_, s_ = math.cos(ang), math.sin(ang)

        def inv(u, v):
            x, y = u - px_, v - py_
            x, y = x * c_ - y * s_, x * s_ + y * c_
            return px_ + x, py_ + y / stretch
        return inv

    def shift(dx, dy):
        """the inverse of moving a region by whole sprite pixels (dy < 0 = up)"""
        return lambda u, v: (u - dx * PX, v - dy * PX)

    ident = lambda u, v: (u, v)

    def build(cell, layers=(), dx=0, dy=0, eye=True, mouth=0):
        """layers: (cls, region, inverse transform[, 'out']) from the top down; the region is tested where the
        pixel takes its colour from, or with 'out' where it is drawn (a moved head leaves no gap behind). The rest
        of the cell is 'body'. dx/dy move the whole pose by whole pixels. eye: the painted eye open (False =
        closed); mouth: 1 = open, 2 = with the tongue out."""
        g = [[None] * FW for _ in range(FH)]
        src = [[None] * FW for _ in range(FH)]      # where in the cell each pixel took its colour from
        regions = [l[1] for l in layers]
        rest = ('body', lambda a, b: not any(r(a, b) for r in regions), ident)
        for Y in range(FH):
            for X in range(FW):
                u = U0 + (X - dx + 0.5 - OX) * PX
                v = V0 + (Y - dy + 0.5 - (OY + 0.5)) * PX
                for l in list(layers) + [rest]:
                    cls, region, inv = l[:3]
                    su, sv = inv(u, v)
                    if not (region(u, v) if len(l) > 3 else region(su, sv)):
                        continue
                    c = sample(cell, su, sv)
                    if c:
                        g[Y][X] = (cls, c)
                        src[Y][X] = (su, sv)
                    break
        # stray bits (fewer than 3 pixels together, e.g. a paw tip cut off by a turned leg) go
        seen = set()
        for Y in range(FH):
            for X in range(FW):
                if g[Y][X] and (X, Y) not in seen:
                    st, comp = [(X, Y)], []
                    seen.add((X, Y))
                    while st:
                        q = st.pop()
                        comp.append(q)
                        for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                            n_ = (q[0] + i, q[1] + j)
                            if 0 <= n_[0] < FW and 0 <= n_[1] < FH and g[n_[1]][n_[0]] and n_ not in seen:
                                seen.add(n_)
                                st.append(n_)
                    if len(comp) < 3:
                        for q in comp:
                            g[q[1]][q[0]] = None
                            src[q[1]][q[0]] = None
        if cell in EYES:
            # the eye: ONE dark pixel, the one that sampled the painted eye's centre (so it moves with the head's
            # pixels; no glowing glint - a light pixel in front of a dark one reads as looking backwards);
            # closed = the fur colour from just above it
            ex_, ey_ = EYES[cell]
            best, bd = None, (0.7 * PX) ** 2
            for Y in range(FH):
                for X in range(FW):
                    if src[Y][X]:
                        d = (src[Y][X][0] - ex_) ** 2 + (src[Y][X][1] - ey_) ** 2
                        if d < bd:
                            best, bd = (X, Y), d
            if best:
                X, Y = best
                if eye:
                    g[Y][X] = ('pupil', None)
                elif Y > 0 and g[Y - 1][X] and g[Y - 1][X][0] == 'body':
                    g[Y][X] = g[Y - 1][X]
                # the black nose (under half a pixel in the painting): the tip of the snout, the frontmost pixel of
                # the head near the eye
                if cell != 'roll':
                    tip = max(((x, y) for y in range(max(0, Y - 3), min(FH, Y + 6)) for x in range(X + 1, FW)
                               if g[y][x]), key=lambda p: (p[0], -p[1]), default=None)
                    if tip:
                        g[tip[1]][tip[0]] = ('nose', None)
        if mouth:
            # the open mouth just behind and below the nose
            nx, ny = max(((X, Y) for Y in range(int(FH * 0.6)) for X in range(FW) if g[Y][X]),
                         key=lambda p: (p[0], -p[1]))
            for X in (nx - 1, nx - 2):
                g[ny + 1][X] = ('mouth', None)
            if mouth == 2:
                g[ny + 2][nx - 2] = ('tongue', None)
        return g

    # the painted stand (cell units): legs (columns below the belly) and their hips, the tail
    LEGS = dict(nh=((11.6, 14.8), (13.0, 19.2)), fh=((9.8, 11.6), (11.0, 19.2)),
                nf=((22.4, 24.8), (23.6, 19.2)), ff=((24.8, 26.8), (25.6, 19.2)))
    BELLY = 19.6
    TAIL = (lambda u, v: u < 9.6 and v < 25.0, (9.6, 13.4))

    def leg_region(k):
        (x0, x1), _ = LEGS[k]
        return lambda u, v: x0 <= u < x1 and v > BELLY

    def gait(angles, lifts, tail=0.0, dy=0, eye=True):
        layers = []
        for k in ('nh', 'nf'):                                   # near legs over the body
            layers.append(('near', leg_region(k), turn(LEGS[k][1], angles[k], 1.0 - lifts[k])))
        layers.append(('body', TAIL[0], turn(TAIL[1], tail)))
        layers.append(('body', lambda u, v: not any(leg_region(k)(u, v) for k in LEGS) and not TAIL[0](u, v), ident))
        for k in ('fh', 'ff'):                                   # far legs behind it
            layers.append(('far', leg_region(k), turn(LEGS[k][1], angles[k], 1.0 - lifts[k])))
        return build('stand', layers, dy=dy, eye=eye)

    def moved(region, dx, dy, cls='body'):
        """a head (or a tail) moved by whole pixels; the region is where it is drawn"""
        return (cls, region, shift(dx, dy), 'out')

    still = {k: 0.0 for k in LEGS}
    head_stand = lambda u, v: u > 23.0 and v < 15.0
    head_look = lambda u, v: u > 23.0 and v < 14.5
    head_low = lambda u, v: u > 26.5 and v > 12.5            # the lowered head (sniff, drink)
    head_lie = lambda u, v: u > 24.0 and v < 21.0
    head_sit = lambda u, v: u > 17.5 and v < 13.5
    SIT_DX = 2                                                # sitting: the forepaws stay where they stood
    tex = []
    tex.append(('stand', build('stand')))
    tex.append(('stand_blink', build('stand', eye=False)))
    tex.append(('tilt', build('stand', [moved(head_stand, 0, 1)])))          # a little nod
    tex.append(('tilt_blink', build('stand', [moved(head_stand, 0, 1)], eye=False)))
    tex.append(('look', build('look')))
    tex.append(('alert', build('alert')))
    tex.append(('sniff', build('sniff')))
    tex.append(('sniff2', build('sniff', [moved(head_low, 0, 1)])))
    tex.append(('sit', build('sit', dx=SIT_DX)))
    tex.append(('sit_blink', build('sit', dx=SIT_DX, eye=False)))
    tex.append(('sit_tilt', build('sit', [moved(head_sit, 0, 1)], dx=SIT_DX)))
    tex.append(('bow', build('bow')))
    tex.append(('bow2', build('bow', [moved(lambda u, v: u < 10.5 and v < 11.5, 1, 0)])))   # the tail sways
    tex.append(('wag1', gait(still, still, tail=-0.18)))
    tex.append(('wag2', gait(still, still, tail=-0.36)))
    tex.append(('wag_blink', gait(still, still, tail=-0.18, eye=False)))
    tex.append(('pant', build('stand', mouth=2)))
    tex.append(('lie', build('lie')))
    tex.append(('lie_blink', build('lie', eye=False)))
    tex.append(('lie_look', build('lie', [moved(head_lie, 0, -1)])))
    tex.append(('sleep', build('sleep', eye=False)))
    # breathing: the back rises a pixel
    tex.append(('sleep2', build('sleep', [moved(lambda u, v: 11.0 < u < 23.0 and v < 19.0, 0, -1)], eye=False)))
    tex.append(('yawn', build('lie', [moved(head_lie, 0, -1)], eye=False, mouth=2)))
    # scratching: sitting, head down a pixel, the hind foot raised by whole pixels
    sit_foot = lambda u, v: 8.0 < u < 15.5 and v > 21.0
    for n_, d_ in (('scratch', -3), ('scratch2', -2)):
        tex.append((n_, build('sit', [moved(head_sit, 0, 1), ('near', sit_foot, shift(1, d_))], dx=SIT_DX, eye=False)))
    tex.append(('howl', build('howl', dx=SIT_DX)))
    tex.append(('shake1', build('stand', [moved(head_stand, 0, -1)], eye=False)))
    tex.append(('shake2', build('stand', [moved(head_stand, 0, 1)], eye=False)))
    tex.append(('eat0', build('drink')))
    tex.append(('eat1', build('drink', [moved(head_low, 0, -1)])))
    # gallop: the hind pair and the fore pair swing together, the body bobs, the tail streams out
    for i in range(4):
        ph = i * math.pi / 2
        off = dict(nh=0.0, fh=0.35, nf=math.pi, ff=math.pi + 0.35)
        ang = {k: 0.7 * math.sin(ph + o) for k, o in off.items()}
        lft = {k: 0.2 * max(0.0, math.cos(ph + o)) for k, o in off.items()}
        tex.append(('gal%d' % i, gait(ang, lft, tail=-0.3, dy=(-1, 0, -1, 0)[i])))
    # lying down / getting up: the greeting crouch (front low) is the half-way pose
    tex.append(('crouch', build('greet')))
    tex.append(('sitdown', build('sit', dx=SIT_DX)))
    tex.append(('sniffair1', build('look')))
    tex.append(('sniffair2', build('look', [moved(head_look, 0, -1)])))
    # looking round: no painted pose looks back; the alert head held high instead
    tex.append(('lookback', build('alert')))
    tex.append(('lookback_blink', build('alert', eye=False)))
    tex.append(('stretchf', build('bow', eye=False)))
    tex.append(('stretchb', build('tug', eye=False)))
    tex.append(('pcrouch', build('pcrouch')))
    tex.append(('pcrouch2', build('pcrouch', [moved(lambda u, v: u < 10.0 and v < 11.5, 1, 0)])))
    # the leap: the painted running stride, off the ground
    tex.append(('pleap', build('run', dy=-3)))
    tex.append(('pland', build('drink')))
    tex.append(('pland2', build('drink', [moved(head_low, 0, -1)])))
    # walk: a four-beat walk, the swinging foot lifts
    for i in range(6):
        ph = i * 2 * math.pi / 6
        off = dict(nh=0.0, nf=math.pi / 2, fh=math.pi, ff=3 * math.pi / 2)
        ang = {k: 0.3 * math.sin(ph + o) for k, o in off.items()}
        lft = {k: 0.12 * max(0.0, math.cos(ph + o)) for k, o in off.items()}
        tex.append(('walk%d' % i, gait(ang, lft, tail=0.05 * math.sin(ph))))
    # the poses for the coming pack life (whistling, greeting, tug-of-war, heap sleep, rolling, drinking, carrying)
    tex.append(('whistle', build('whistle')))
    tex.append(('whistle2', build('whistle', mouth=1)))        # the muzzle twitches with each whistle
    tex.append(('greet', build('greet')))
    tex.append(('greet_lick', build('greet', mouth=2)))
    tex.append(('tug', build('tug')))
    # asleep in the pack's heap: curled up (the tail over the paws) or on its side; breathing (the flank rises a pixel),
    # now and then the head comes up a pixel with an eye open, and goes down again
    tex.append(('curl', build('curl', eye=False)))
    tex.append(('curl2', build('curl', [moved(lambda u, v: 10.0 < u < 22.0 and v < 21.0, 0, -1)], eye=False)))
    tex.append(('curl_look', build('curl', [moved(lambda u, v: u > 22.5, 0, -1)])))
    tex.append(('roll', build('roll')))
    # wriggling on its back: the raised legs paddle by whole pixels, the body squirms a pixel
    roll_hind = lambda u, v: 7.5 < u < 15.0 and v < 16.5
    roll_fore = lambda u, v: 21.5 < u < 28.5 and v < 16.0
    tex.append(('roll2', build('roll', [moved(roll_hind, 1, 0), moved(roll_fore, -1, -1)])))
    tex.append(('roll3', build('roll', [moved(roll_hind, -1, -1), moved(roll_fore, 1, 0)], dx=1)))
    tex.append(('side', build('side', eye=False)))
    tex.append(('side2', build('side', [moved(lambda u, v: 8.0 < u < 20.5 and v < 21.0, 0, -1)], eye=False)))
    tex.append(('side_look', build('side', [moved(lambda u, v: u > 25.0, 0, -1)])))
    tex.append(('drink', build('drink')))
    tex.append(('drink2', build('drink', [moved(head_low, 0, -1)])))
    tex.append(('carry', build('carry')))

    # small bright accents (the cream throat and chest) get their own palette entries
    def accent(c):
        return c and c[0] + c[1] + c[2] > 470
    tex = [(name, [[('hi', e[1]) if e and e[0] == 'body' and accent(e[1]) else e for e in row] for row in f])
           for name, f in tex]

    header = """# dhole (Asiatic wild dog) — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/dhole_ref_all.png)
sprite dhole
tags creature ground medium mammal predator pack
anchor %d %d
palette
PALETTE
end
""" % (OX, OY)
    clips = """
clip idle loop fps=5 : stand*16 stand_blink stand*12 tilt*6 tilt_blink tilt*2 stand*10 stand_blink stand*8
clip wag loop fps=8 : wag1 wag2 wag1 wag2 wag1 wag2 stand*8 wag_blink wag2 wag1 wag2 stand*10 pant*12 stand*6
clip pant loop fps=6 : pant*4 stand pant*4 stand_blink pant*6 stand*4
clip sniffair loop fps=6 : stand*3 sniffair1 sniffair2 sniffair1 sniffair2 sniffair1*3 sniffair2 sniffair1 stand*6 stand_blink stand*4
clip lookback loop fps=4 : stand*3 lookback*8 lookback_blink lookback*4 stand*6
clip look loop fps=4 : look*8 stand*3 stand_blink look*6 stand*3
clip howl loop fps=3 : sit*3 howl*8 sit_blink sit*3 howl*6 sit*4
clip alert loop fps=4 : alert*10 stand_blink alert*4
clip sniff loop fps=7 : sniff sniff2 sniff sniff2 sniff*3 sniff2 stand
clip eat loop fps=6 : eat0 eat1 eat0 eat1 eat0*2 eat1 eat0 eat1 stand*2 look*3
clip sit loop fps=3 : sit*12 sit_blink sit*8 sit_tilt*5 sit*6 sit_blink sit*6
clip sit_in once fps=8 : sitdown sitdown
clip sit_out once fps=8 : sitdown sitdown
clip howl_in once fps=8 : sitdown sitdown
clip howl_out once fps=8 : sitdown sitdown
clip lie loop fps=3 : lie*12 lie_blink lie*8 lie_look*6 lie*6 yawn*3 lie*8
clip lie_in once fps=6 : crouch crouch crouch
clip lie_out once fps=6 : crouch crouch
clip sleep loop fps=2 : sleep*3 sleep2*3 sleep*3 sleep2*3 sleep*3 sleep2*3 sleep*3 sleep2*3 sleep*3 sleep2*3 sleep*3 sleep2*3 lie_blink sleep*3 sleep2*3 sleep*3 sleep2*3
clip sleep_in once fps=5 : crouch crouch lie lie_blink lie*2 yawn*3 lie lie_blink
clip sleep_out once fps=5 : lie_blink lie yawn*2 crouch crouch
clip scratch loop fps=10 : sit*3 scratch scratch2 scratch scratch2 scratch scratch2 scratch scratch2 scratch scratch2 sit*6 sit_blink sit*5
clip scratch_in once fps=8 : sitdown sitdown
clip scratch_out once fps=8 : sitdown sitdown
clip shake loop fps=12 : stand*4 shake1 shake2 shake1 shake2 shake1 shake2 stand*20 stand_blink stand*12
clip stretch loop fps=4 : stretchf*8 bow stand*3 stretchb*7 stand*3 stand_blink stand*4
clip play loop fps=6 : bow bow2 bow bow2 bow*3 stand wag1 wag2 wag1 wag2 bow bow2 bow*2 stand*3
clip pounce loop fps=8 : pcrouch*5 pcrouch2 pcrouch pcrouch2 pcrouch*3 pleap pleap pland*4 pland2 pland*3 stand*3 wag1 wag2 wag1 wag2 stand*4
clip walk loop fps=9 speed=15 : walk0 walk1 walk2 walk3 walk4 walk5
clip run loop fps=12 speed=60 : gal0 gal1 gal2 gal3
clip curl loop fps=2 : curl*3 curl2*3 curl*3 curl2*3 curl*3 curl2*3 curl*3 curl2*3 curl*2 curl_look*4 curl*2 curl2*3 curl*3 curl2*3 curl*3 curl2*3
clip curl_in once fps=5 : crouch crouch lie_blink
clip curl_out once fps=5 : lie_blink crouch
clip side loop fps=2 : side*3 side2*3 side*3 side2*3 side*3 side2*3 side*3 side2*3 side*3 side2*3 side_look*3 side*3 side2*3 side*3 side2*3
clip side_in once fps=5 : crouch crouch lie_blink
clip side_out once fps=5 : lie_blink crouch
clip roll loop fps=6 : roll roll2 roll roll3 roll2 roll roll3 roll*3 roll2 roll3 roll2 roll*2 roll3 roll roll2 roll*4
clip roll_in once fps=5 : crouch lie_blink side
clip roll_out once fps=7 : side lie_blink crouch stand shake1 shake2 shake1 shake2 shake1 shake2 stand
clip drink loop fps=5 : drink drink2 drink drink drink2 drink drink2 drink*2 drink2 drink drink drink2
clip call loop fps=6 : stand whistle*2 whistle2 whistle whistle2 whistle*3 whistle2 whistle*2 whistle2 whistle*2 stand
"""
    profile = """creature
  move ground
  lane 0.3
  speed walk=15 run=60
  anim idle=idle|wag|sniffair|lookback|idle|pant move=walk run=run look=look|howl|lookback|look alert=alert sniff=sniff eat=eat rest=sleep|lie|sleep|sit|curl heap=curl|side|curl|sleep sit=sit groom=scratch|stretch|scratch|stretch|shake play=play|pounce|play call=call roll=roll drink=drink carry=carry
  intents wander=3 forage=2 sniff=3 look=3 rest=4 groom=2 chase=2.2 frolic=2 follow=2 leave=1 call=2 drink=1.5
  shelter rain            # goes under big leaves when it rains
  rest_time 10 35
  chases rabbit squirrel mouse mole frog hedgehog dormouse
  homes edge
  fear 0.25
  curiosity 0.7
  size medium
  pack 4
  scares rabbit squirrel mouse mole hedgehog frog deer weasel dormouse
  point head 12 -18
end
end
"""
    # where the mouth is in the drinking pose (the nose pixel of `drink`): the rings on the water spread from there
    # (and where carried meat hangs: the nose when it walks / stands, and in the `carry` pose)
    def nose_of(name):
        nose = [(X, Y) for Y, row in enumerate(dict(tex)[name]) for X, e in enumerate(row) if e and e[0] == 'nose']
        assert nose, 'no nose in ' + name
        return nose[0][0] - OX, nose[0][1] - OY
    profile = profile.replace('  point head 12 -18\n', '  point head 12 -18\n  point mouth %d %d\n  point carry %d %d\n  point hold %d %d\n'
                              % (nose_of('drink') + nose_of('stand') + nose_of('carry')))
    emit_textured(out, header, tex, dict(body=(24, ''), hi=(5, ''), near=(7, ' z+1'), far=(6, ' z-2')),
                  dict(pupil=('e', '140a06'), nose=('N', '120c0a'), mouth=('n', '1a100c'), tongue=('r', 'c8605a')),
                  clips, profile)


def bear(out):
    """Brown bear coloured straight from the painted reference tools/ref/bear_ref.png (painted over the empty pixel
    grid tools/ref/bear_pixgrid.png: 5 x 4 poses, 56 x 44 px cells), like the dhole: every sprite pixel is the
    median of 4 x 4 samples of the painting. All poses are painted ones - the walk (4 frames) and the gallop (5) too;
    the variants only move a head or the whole bear by whole pixels. The eye is one dark pixel on the painted eye
    (the pixel that sampled it), the nose a dark pixel on the tip of the snout. It is drawn at the size it has
    far back, behind all the rows of trees (the event that sends it across), not in front."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'bear_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 7.6                                  # reference px per sprite px: the painted stand is 32 px long
    FW, FH, OX, OY = 40, 31, 21, 29           # frame size and anchor (the bottom row of the feet)
    CELLS = ['stand', 'look', 'sniffair', 'sniff', 'up',
             'walk0', 'walk1', 'walk2', 'walk3', 'sit',
             'gal0', 'gal1', 'gal2', 'gal3', 'gal4',
             'brake', 'shake', 'rub', 'roar', 'lie']
    GROUND = (233.5, 470.5, 700.5, 957.5)     # the feet's bottom in every row of the painting
    # the painted eyes (reference px): only hints, find_eye measures them. 'look' faces the viewer (both eyes
    # painted, left as they are); 'shake' and 'rub' have them shut
    EYEHINT = dict(stand=(270, 140), sniffair=(887, 80), sniff=(1190, 208), up=(1442, 40),
                   walk0=(268, 391), walk1=(580, 385), walk2=(892, 385), walk3=(1207, 392), sit=(1468, 332),
                   gal0=(252, 621), gal1=(574, 613), gal2=(889, 592), gal3=(1208, 624), gal4=(1526, 621),
                   brake=(254, 882), roar=(1183, 818), lie=(1508, 924))
    # whole-pixel nudges so the body does not jump between the frames of a cycle
    NUDGE = dict(walk2=1, walk3=1, gal2=1)
    K = 5.0 / SP                              # the head regions below were measured at 5 ref px per sprite px

    def cell_xy(cell):
        i = CELLS.index(cell)
        return 166.0 + 316.4 * (i % 5), GROUND[i // 5]

    def opaque(c):
        return abs(c[0] - 11) + abs(c[1] - 15) + abs(c[2] - 18) > 24

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the bear: 4 x 4 samples over
        one sprite pixel, at least 6 of them on the bear, their median colour"""
        ax, gy = cell_xy(cell)
        cx, cy = ax + u * SP, gy + v * SP
        got = []
        for dx in (-0.3, -0.1, 0.1, 0.3):
            for dy in (-0.3, -0.1, 0.1, 0.3):
                rx, ry = int(cx + dx * SP), int(cy + dy * SP)
                if 0 <= rx < RW and 0 <= ry < RH and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < 6:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    def find_eye(cell):
        """The painted eye: the centre of the dark spot nearest to the hint, in sprite px from the anchor."""
        ax, gy = cell_xy(cell)
        hx, hy = EYEHINT[cell]
        R = 7
        dark = {(x, y) for x in range(int(hx) - R, int(hx) + R) for y in range(int(hy) - R, int(hy) + R)
                if sum(rpx[x, y]) < 110}
        best, bd = (hx, hy), 1e9
        while dark:
            st, comp = [dark.pop()], []
            while st:
                q = st.pop()
                comp.append(q)
                for ddx in (-1, 0, 1):
                    for ddy in (-1, 0, 1):
                        n_ = (q[0] + ddx, q[1] + ddy)
                        if n_ in dark:
                            dark.remove(n_)
                            st.append(n_)
            if len(comp) < 6:
                continue
            cx = sum(q[0] for q in comp) / len(comp)
            cy = sum(q[1] for q in comp) / len(comp)
            d = (cx - hx) ** 2 + (cy - hy) ** 2
            if d < bd:
                best, bd = (cx, cy), d
        return (best[0] - ax) / SP, (best[1] - gy) / SP

    EYES = {c: find_eye(c) for c in EYEHINT}

    def shift(dx, dy):
        """the inverse of moving a region by whole sprite pixels (dy < 0 = up)"""
        return lambda u, v: (u - dx, v - dy)

    ident = lambda u, v: (u, v)

    def build(cell, layers=(), dx=0, dy=0, eye=True):
        """layers: (cls, region, inverse transform) from the top down; the region is tested where the pixel is
        drawn (a moved head leaves no gap behind). The rest of the cell is 'body'. dx/dy move the whole pose by
        whole pixels. eye: the painted eye open (False = closed)."""
        dx += NUDGE.get(cell, 0)
        g = [[None] * FW for _ in range(FH)]
        src = [[None] * FW for _ in range(FH)]      # where in the cell each pixel took its colour from
        for Y in range(FH):
            for X in range(FW):
                u = X - dx + 0.5 - OX
                v = Y - dy + 0.5 - (OY + 1)
                for cls, region, inv in list(layers) + [('body', lambda a, b: True, ident)]:
                    if not region(u, v):
                        continue
                    su, sv = inv(u, v)
                    c = sample(cell, su, sv)
                    if c:
                        g[Y][X] = (cls, c)
                        src[Y][X] = (su, sv)
                    break
        # stray bits (fewer than 3 pixels together: flying fur, a stray hair) go
        seen = set()
        for Y in range(FH):
            for X in range(FW):
                if g[Y][X] and (X, Y) not in seen:
                    st, comp = [(X, Y)], []
                    seen.add((X, Y))
                    while st:
                        q = st.pop()
                        comp.append(q)
                        for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                            n_ = (q[0] + i, q[1] + j)
                            if 0 <= n_[0] < FW and 0 <= n_[1] < FH and g[n_[1]][n_[0]] and n_ not in seen:
                                seen.add(n_)
                                st.append(n_)
                    if len(comp) < 3:
                        for q in comp:
                            g[q[1]][q[0]] = None
                            src[q[1]][q[0]] = None
        if cell in EYES:
            # the eye: ONE dark pixel, the one that sampled the painted eye's centre (it moves with the head's
            # pixels; no glint); closed = the fur colour from just above it
            ex_, ey_ = EYES[cell]
            best, bd = None, 0.7 ** 2
            for Y in range(FH):
                for X in range(FW):
                    if src[Y][X]:
                        d = (src[Y][X][0] - ex_) ** 2 + (src[Y][X][1] - ey_) ** 2
                        if d < bd:
                            best, bd = (X, Y), d
            if best:
                X, Y = best
                if eye:
                    g[Y][X] = ('pupil', None)
                elif Y > 0 and g[Y - 1][X] and g[Y - 1][X][0] == 'body':
                    g[Y][X] = g[Y - 1][X]
                # the black nose: the tip of the snout, the frontmost pixel of the head near the eye
                tip = max(((x, y) for y in range(max(0, Y - 4), min(FH, Y + 6)) for x in range(X + 1, FW)
                           if g[y][x]), key=lambda p: (p[0], -p[1]), default=None)
                if tip:
                    g[tip[1]][tip[0]] = ('nose', None)
        return g

    def moved(region, dx, dy, cls='body'):
        """a head (or the back) moved by whole pixels; the region is where it is drawn"""
        return (cls, region, shift(dx, dy))

    # the heads of the painted poses (sprite px from the anchor), for nods and sniffing
    head_stand = lambda u, v: u > 13.0 * K and v < -10.0 * K
    head_air = lambda u, v: u > 10.0 * K and v < -22.0 * K
    head_low = lambda u, v: u > 9.0 * K and -15.0 * K < v < -1.0 * K
    head_up = lambda u, v: v < -32.0 * K
    back_lie = lambda u, v: u < 12.0 * K and v < -12.0 * K
    tex = []
    tex.append(('stand', build('stand')))
    tex.append(('stand_blink', build('stand', eye=False)))
    tex.append(('nod', build('stand', [moved(head_stand, 0, 1)])))
    tex.append(('nod_blink', build('stand', [moved(head_stand, 0, 1)], eye=False)))
    tex.append(('look', build('look')))
    tex.append(('sniffair', build('sniffair')))
    tex.append(('sniffair2', build('sniffair', [moved(head_air, 0, -1)])))
    tex.append(('sniffair_blink', build('sniffair', eye=False)))
    tex.append(('sniff', build('sniff')))
    tex.append(('sniff2', build('sniff', [moved(head_low, 0, 1)])))
    tex.append(('up', build('up')))
    tex.append(('up2', build('up', [moved(head_up, 0, -1)])))
    tex.append(('up_blink', build('up', eye=False)))
    for i in range(4):
        tex.append(('walk%d' % i, build('walk%d' % i)))
    tex.append(('sit', build('sit')))
    tex.append(('sit_blink', build('sit', eye=False)))
    for i in range(5):
        tex.append(('gal%d' % i, build('gal%d' % i)))
    tex.append(('brake', build('brake')))
    # shaking: the painted shake (fur flying) between the stand with the head jerked up and down, eyes shut
    tex.append(('shake', build('shake', eye=False)))
    tex.append(('shake1', build('stand', [moved(head_stand, 0, -1)], eye=False)))
    tex.append(('shake2', build('stand', [moved(head_stand, 0, 1)], eye=False)))
    # rubbing its back on a trunk: upright, the whole bear goes up and down a pixel
    tex.append(('rub', build('rub', eye=False)))
    tex.append(('rub2', build('rub', dy=-1, eye=False)))
    tex.append(('roar', build('roar')))
    tex.append(('lie', build('lie')))
    tex.append(('lie_blink', build('lie', eye=False)))
    tex.append(('lie2', build('lie', [moved(back_lie, 0, -1)], eye=False)))

    header = """# brown bear — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/bear_ref.png)
sprite bear
tags creature ground large mammal rare
anchor %d %d
palette
PALETTE
end
""" % (OX, OY)
    clips = """
clip idle loop fps=4 : stand*10 stand_blink stand*6 nod*4 nod_blink nod*2 stand*8
clip sniffair loop fps=5 : stand*2 sniffair*3 sniffair2 sniffair sniffair2 sniffair*4 sniffair_blink sniffair*2 sniffair2 sniffair*3 stand*2
clip look loop fps=3 : stand*3 look*12 stand*4 stand_blink stand*3
clip sniff loop fps=5 : sniff sniff2 sniff sniff2 sniff*3 sniff2 sniff*2 stand*3
clip rear loop fps=4 : up*6 up2 up up2 up*4 up_blink up*3 up2 up*3
clip sit loop fps=3 : sit*12 sit_blink sit*8
clip lie loop fps=2 : lie*3 lie2*3 lie*3 lie2*3 lie_blink lie*2 lie2*3
clip lie_in once fps=4 : sit sit
clip lie_out once fps=4 : sit sit
clip shake loop fps=10 : stand*3 shake1 shake shake2 shake shake1 shake shake2 stand*12 stand_blink stand*6
clip rub loop fps=4 : rub rub2 rub rub2 rub rub2 rub*3 rub2 rub rub2 rub*2
clip roar loop fps=3 : stand*2 roar*6 stand*6 stand_blink stand*3
clip walk loop fps=5 speed=8 : walk0 walk1 walk2 walk3
clip run loop fps=12 speed=55 : gal0 gal1 gal2 gal3 gal4
clip run_out once fps=4 : brake brake
"""
    profile = """creature
  move ground
  lane -0.15
  speed walk=8 run=55
  anim idle=idle|sniffair move=walk run=run look=look|sniffair alert=rear sniff=sniff eat=sniff rest=lie|sit sit=sit groom=shake|rub play=roar call=roar
  intents wander=3 sniff=2 look=2 leave=2
  homes edge
  fear 0.05
  curiosity 0.3
  size large
  rare 1
  scares rabbit mouse squirrel hedgehog frog weasel badger deer boar fox wildcat dhole dormouse marten mole
  point head 14 -12
end
end
"""
    emit_textured(out, header, tex, dict(body=(28, '')),
                  dict(pupil=('e', '140a06'), nose=('N', '120c0a')), clips, profile)


def roe(out, buck=False):
    """Roe deer (a doe; buck=True: the roebuck, the same deer with short antlers) coloured straight from the painted
    reference tools/ref/roe_ref.png (painted over the empty pixel grid tools/ref/roe_pixgrid.png: 5 x 4 poses), like
    the bear: every sprite pixel is the median of 4 x 4 samples of the painting, every pose a painted one - the
    walk (4 frames) and the bounding run (5) too; the variants only move a head by whole pixels. The eye is one
    dark pixel on the painted eye, the nose a dark pixel on the tip of the muzzle. Small: the size it has far
    back, behind the rows of trees (the herd that goes by there)."""
    from PIL import Image
    here = os.path.dirname(os.path.abspath(__file__))
    im = Image.open(os.path.join(here, 'ref', 'roe_ref.png')).convert('RGB')
    rpx, (RW, RH) = im.load(), im.size
    SP = 9.0                                  # reference px per sprite px: the painted stand is 21 px long
    FW, FH, OX, OY = 32, 27, 17, 25           # frame size and anchor (the bottom row of the hooves)
    MIN = 4                                   # samples of 16 on the deer for a pixel (the slim legs need few)
    CELLS = ['stand', 'graze', 'alert', 'look', 'lick',
             'walk0', 'walk1', 'walk2', 'walk3', 'lie',
             'b0', 'b1', 'b2', 'b3', 'b4',
             'gstep', 'browse', 'leap', 'land', 'bark']
    GROUND = (237.5, 476.5, 718.5, 977.5)     # the hooves' bottom in every row of the painting
    # the painted eyes (reference px): only hints, find_eye measures them; 'look' faces the viewer (both eyes and
    # the nose painted, left as they are)
    EYEHINT = dict(stand=(236, 87), graze=(538, 214), alert=(840, 66), lick=(1405, 91),
                   walk0=(238, 333), walk1=(550, 333), walk2=(860, 335), walk3=(1168, 336), lie=(1453, 373),
                   b0=(230, 588), b1=(549, 576), b2=(858, 567), b3=(1164, 593), b4=(1472, 587),
                   gstep=(237, 943), browse=(521, 797), leap=(839, 814), land=(1163, 848), bark=(1459, 807))

    def cell_xy(cell):
        i = CELLS.index(cell)
        return 162.3 + 308.1 * (i % 5), GROUND[i // 5]

    def opaque(c):
        return abs(c[0] - 11) + abs(c[1] - 15) + abs(c[2] - 18) > 24

    def sample(cell, u, v):
        """the painted colour at (u, v) sprite px from the cell's anchor, or None off the deer: 4 x 4 samples
        over one sprite pixel, at least MIN of them on the deer, their median colour"""
        ax, gy = cell_xy(cell)
        cx, cy = ax + u * SP, gy + v * SP
        got = []
        for dx in (-0.3, -0.1, 0.1, 0.3):
            for dy in (-0.3, -0.1, 0.1, 0.3):
                rx, ry = int(cx + dx * SP), int(cy + dy * SP)
                if 0 <= rx < RW and 0 <= ry < RH and opaque(rpx[rx, ry]):
                    got.append(rpx[rx, ry])
        if len(got) < MIN:
            return None
        got.sort(key=lambda c: c[0] * 3 + c[1] * 6 + c[2])
        return got[len(got) // 2]

    def find_eye(cell):
        """The painted eye: the centre of the dark spot nearest to the hint, in sprite px from the anchor."""
        ax, gy = cell_xy(cell)
        hx, hy = EYEHINT[cell]
        R = 6
        dark = {(x, y) for x in range(int(hx) - R, int(hx) + R) for y in range(int(hy) - R, int(hy) + R)
                if sum(rpx[x, y]) < 100}
        best, bd = (hx, hy), 1e9
        while dark:
            st, comp = [dark.pop()], []
            while st:
                q = st.pop()
                comp.append(q)
                for ddx in (-1, 0, 1):
                    for ddy in (-1, 0, 1):
                        n_ = (q[0] + ddx, q[1] + ddy)
                        if n_ in dark:
                            dark.remove(n_)
                            st.append(n_)
            if len(comp) < 4:
                continue
            cx = sum(q[0] for q in comp) / len(comp)
            cy = sum(q[1] for q in comp) / len(comp)
            d = (cx - hx) ** 2 + (cy - hy) ** 2
            if d < bd:
                best, bd = (cx, cy), d
        return (best[0] - ax) / SP, (best[1] - gy) / SP

    EYES = {c: find_eye(c) for c in EYEHINT}

    def shift(dx, dy):
        """the inverse of moving a region by whole sprite pixels (dy < 0 = up)"""
        return lambda u, v: (u - dx, v - dy)

    ident = lambda u, v: (u, v)

    def build(cell, layers=(), eye=True):
        """layers: (cls, region, inverse transform) from the top down; the region is tested where the pixel is
        drawn (a moved head leaves no gap behind). The rest of the cell is 'body'. eye: open (False = closed)."""
        g = [[None] * FW for _ in range(FH)]
        src = [[None] * FW for _ in range(FH)]      # where in the cell each pixel took its colour from
        for Y in range(FH):
            for X in range(FW):
                u = X + 0.5 - OX
                v = Y + 0.5 - (OY + 1)
                for cls, region, inv in list(layers) + [('body', lambda a, b: True, ident)]:
                    if not region(u, v):
                        continue
                    su, sv = inv(u, v)
                    c = sample(cell, su, sv)
                    if c:
                        g[Y][X] = (cls, c)
                        src[Y][X] = (su, sv)
                    break
        # lone pixels (a stray hair) go; two together stay (a hoof)
        for Y in range(FH):
            for X in range(FW):
                if g[Y][X] and not any(0 <= X + i < FW and 0 <= Y + j < FH and g[Y + j][X + i]
                                       for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                    g[Y][X] = None
                    src[Y][X] = None
        if cell in EYES:
            # the eye: ONE dark pixel, the one that sampled the painted eye's centre; closed = the fur above it
            ex_, ey_ = EYES[cell]
            best, bd = None, 0.7 ** 2
            for Y in range(FH):
                for X in range(FW):
                    if src[Y][X]:
                        d = (src[Y][X][0] - ex_) ** 2 + (src[Y][X][1] - ey_) ** 2
                        if d < bd:
                            best, bd = (X, Y), d
            if best:
                X, Y = best
                if eye:
                    g[Y][X] = ('pupil', None)
                elif Y > 0 and g[Y - 1][X] and g[Y - 1][X][0] == 'body':
                    g[Y][X] = g[Y - 1][X]
                # the black nose: the tip of the muzzle, the frontmost pixel near the eye (the lick: the head looks
                # back, the muzzle is the leftmost one)
                rows = range(max(0, Y - 2), min(FH, Y + 4))
                if cell == 'lick':
                    tip = min(((x, y) for y in rows for x in range(0, X) if g[y][x]),
                              key=lambda p: (p[0], -p[1]), default=None)
                else:
                    tip = max(((x, y) for y in rows for x in range(X + 1, FW) if g[y][x]),
                              key=lambda p: (p[0], -p[1]), default=None)
                if tip:
                    g[tip[1]][tip[0]] = ('nose', None)
                if buck:
                    # short upright antlers growing from the crown right above the eye (in front of the ears): three
                    # pixels up from the top of the head in that column, a little tine forward, the tip pale
                    d = -1 if cell == 'lick' else 1
                    top = Y
                    while top > 0 and top > Y - 4 and g[top - 1][X]:
                        top -= 1
                    for (ax_, ay_, k) in ((0, -1, 'antler'), (0, -2, 'antler'), (d, -2, 'antler'), (0, -3, 'tip')):
                        x_, y_ = X + ax_ * d, top + ay_
                        if 0 <= x_ < FW and 0 <= y_ < FH:
                            g[y_][x_] = (k, None)
        return g

    def moved(region, dx, dy):
        """a head moved by whole pixels; the region is where it is drawn"""
        return ('body', region, shift(dx, dy))

    head_stand = lambda u, v: u > 5.0 and v < -13.0
    head_graze = lambda u, v: u > 4.5 and v > -8.0
    head_lick = lambda u, v: -4.0 < u < 6.0 and v < -12.5
    head_browse = lambda u, v: u > 2.0 and v < -17.0
    tex = []
    tex.append(('stand', build('stand')))
    tex.append(('stand_blink', build('stand', eye=False)))
    tex.append(('nod', build('stand', [moved(head_stand, 0, 1)])))
    tex.append(('graze', build('graze')))
    tex.append(('graze2', build('graze', [moved(head_graze, 0, -1)])))
    tex.append(('gstep', build('gstep')))
    tex.append(('alert', build('alert')))
    tex.append(('alert_blink', build('alert', eye=False)))
    if not buck:
        tex.append(('look', build('look')))
    tex.append(('lick', build('lick')))
    tex.append(('lick2', build('lick', [moved(head_lick, 0, 1)], eye=False)))
    for i in range(4):
        tex.append(('walk%d' % i, build('walk%d' % i)))
    tex.append(('lie', build('lie')))
    tex.append(('lie_blink', build('lie', eye=False)))
    for i in range(5):
        tex.append(('b%d' % i, build('b%d' % i)))
    tex.append(('browse', build('browse')))
    tex.append(('browse2', build('browse', [moved(head_browse, 0, -1)])))
    tex.append(('leap', build('leap')))
    tex.append(('land', build('land')))
    tex.append(('bark', build('bark')))

    name = 'roebuck' if buck else 'roe'
    header = """# %s — generated by tools/sketch_rig.py (coloured from the painted reference tools/ref/roe_ref.png)
sprite %s
tags creature ground medium mammal rare
anchor %d %d
palette
PALETTE
end
""" % ('roe deer, the buck (short antlers)' if buck else 'roe deer (a doe)', name, OX, OY)
    clips = """
clip idle loop fps=4 : stand*10 stand_blink stand*6 nod*3 stand*4 stand_blink stand*3
clip graze loop fps=4 : graze*3 graze2 graze*2 graze2 graze*3 gstep*2 graze*2 graze2 graze*3
clip browse loop fps=4 : browse*2 browse2 browse*2 browse2 browse browse2 browse*3
clip alert loop fps=3 : alert*8 alert_blink alert*5
clip look loop fps=3 : LOOK*8 stand*3 stand_blink stand*2
clip lick loop fps=5 : lick lick2 lick lick2 lick lick2 lick*3 stand*3
clip lie loop fps=2 : lie*10 lie_blink lie*8
clip bark loop fps=4 : alert*2 bark alert bark*2 alert*3 bark alert*2
clip walk loop fps=5 speed=7 : walk0 walk1 walk2 walk3
clip run loop fps=12 speed=50 : b0 b1 b2 b3 b4
clip run_in once fps=8 : leap
clip run_out once fps=8 : land
""".replace('LOOK', 'alert' if buck else 'look')
    profile = """creature
  move ground
  lane -0.15
  speed walk=7 run=50
  anim idle=idle move=walk run=run look=look alert=alert eat=graze sniff=browse groom=lick rest=lie call=bark
  intents wander=3 forage=4 look=2 leave=2
  homes edge
  fear 0.8
  curiosity 0.3
  size medium
  rare 1
  point head 9 -16
end
end
"""
    emit_textured(out, header, tex, dict(body=(24, '')),
                  dict(pupil=('e', '140a06'), nose=('N', '120c0a'), antler=('A', '4a3424'), tip=('T', 'b8a888')),
                  clips, profile)


def roebuck(out):
    roe(out, buck=True)


CREATURES = {
    'rabbit': rabbit, 'squirrel': squirrel, 'fox': fox, 'owl': owl, 'hedgehog': hedgehog,
    'mouse': mouse, 'frog': frog, 'snail': snail, 'beetle': beetle, 'moth': moth, 'bat': bat,
    'eyes': eyes, 'spirit': spirit, 'deer': deer, 'spirit_stag': spirit_stag,
    'badger': badger, 'boar': boar, 'wildcat': wildcat, 'weasel': weasel, 'dormouse': dormouse,
    'dhole': dhole, 'bear': bear, 'roe': roe, 'roebuck': roebuck, 'marten': marten, 'mole': mole, 'salamander': salamander, 'slug': slug, 'stag_beetle': stag_beetle, 'spider': spider,
}


def main():
    if len(sys.argv) < 2 or sys.argv[1] == '--list':
        print('\n'.join(sorted(CREATURES)))
        return
    if sys.argv[1] == '--all':
        d = sys.argv[2] if len(sys.argv) > 2 else 'assets/creatures'
        for name, fn in CREATURES.items():
            out = []
            fn(out)
            with open(os.path.join(d, name + '.spr'), 'w') as fp:
                fp.write('\n'.join(out) + '\n')
            print('written:', name)
        return
    out = []
    CREATURES[sys.argv[1]](out)
    print('\n'.join(out))


if __name__ == '__main__':
    main()
