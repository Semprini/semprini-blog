"""A mouth for the avatar: a slit cut through the muzzle, with a jaw and lip shapes.

At rest he has a small dark mouth, slanting and a little to one side, that makes him look
faintly unimpressed. That look is the character and was painted on the source model. Here
it is rebuilt as a real opening of the same outline (the shape "Mouth.Rest"), in a slit
along the same slant, and speech stretches out of it into large cartoon shapes.

Everything that moves the skin is a function of position: how far a point is from the lip
line and which side it is on. Both lips share their rest positions, and a lip shape moves
the two of them alike unless it means to part them, so a shut mouth stays shut whatever
else it is doing.

  Jaw bone    drops the lower lip and the chin
  Tongue bone lifts the tongue to the teeth
  SHAPES      lip shapes, exported as morph targets; avatar.js mixes them into speech

Used by build_avatar.py. Blender axes: Z up, facing -Y; points are (n, 3).
"""
import math

import bmesh
import numpy as np
from mathutils import Vector

from teddy_paint import smoothstep

X, Z = -0.200, -0.5415          # middle of the mark he has at rest, measured off its paint
SLOPE = -0.34                   # ... and its slant
REST = (0.039, 0.0180)          # ... and half its length and height
HALF = 0.066                    # the slit runs on past the mark, shut, so it has less to stretch
MUZZLE_X = -0.150               # middle of the muzzle, where the jaw hangs
CHIN_X = -0.090                 # ... and of the chin, which is fuller on his left
FINE = 0.0068                   # edge length wanted at the lips
REACH = 0.10                    # the skin is refined this far from the slit
DIMPLE_R = 0.066                # the pit the mark was painted in
UNDER = -0.618                  # below this the muzzle turns under into the chin

HINGE = Vector((MUZZLE_X, -0.30, -0.42))
CHIN = Vector((MUZZLE_X, -0.64, -0.60))
TONGUE = (Vector((MUZZLE_X, -0.49, -0.572)), Vector((MUZZLE_X, -0.64, -0.566)))
SHAPES = ("Mouth.Rest", "Mouth.Wide", "Mouth.Round", "Mouth.Upper", "Mouth.Tuck")


# ---------------------------------------------------------------- the lip line
def across(p):
    """0 in the middle of the slit, -1 and 1 at its corners."""
    return (p[..., 0] - X) / HALF

def line(x):
    """Height of the lip line. It levels off past the corners, towards the cheeks."""
    u = (np.asarray(x, dtype=float) - X) / HALF
    past = np.maximum(np.abs(u) - 1, 0)
    return Z + SLOPE * HALF * np.sign(u) * (np.minimum(np.abs(u), 1) + 0.4 * (1 - np.exp(-past / 0.4)))

def above(p):
    return p[..., 2] - line(p[..., 0])

def distance(p):
    """Distance to the slit, seen from the front."""
    q = np.asarray(p, dtype=float)[..., (0, 2)] - (X, Z)
    d = np.array([HALF, SLOPE * HALF])
    t = np.clip((q @ d) / (d @ d), -1, 1)
    return np.linalg.norm(q - t[..., None] * d, axis=-1)

def gape(u):
    """How far the lips part along the mouth, for one part in the middle."""
    return np.clip(1 - np.abs(u) ** 2.4, 0, 1) ** 0.58

def front(p):
    """1 on the front of the muzzle, 0 by the throat and on the nose."""
    return (1 - smoothstep((p[..., 1] + 0.57) / 0.19)) * (1 - smoothstep((p[..., 2] + 0.44) / 0.07))

def jaw_weight(p, lower):
    """Share of the jaw's swing a point takes. `lower`: is it below the lip line?"""
    p = np.asarray(p, dtype=float)
    chin = 1 - smoothstep((np.abs(p[..., 0] - CHIN_X) - 0.16) / 0.28)
    m = smoothstep(-above(p) / 0.080)
    return np.where(lower, (gape(across(p)) * (1 - m) + chin * m) * front(p), 0.0)


# ---------------------------------------------------------------- lip shapes
class Surface:
    """The curve of the muzzle, so that a lip sliding sideways follows it."""

    def __init__(self, p):
        w = 1 / (0.05 + np.hypot(p[:, 0] - X, p[:, 2] - Z))         # the skin nearest the mouth counts most
        self.k = np.linalg.lstsq(self._terms(p[:, 0], p[:, 2]) * w[:, None], p[:, 1] * w, rcond=None)[0]

    @staticmethod
    def _terms(x, z):
        x, z = x - X, z - Z
        return np.stack([np.ones_like(x), x, z, x * x, x * z, z * z, x ** 3, x * x * z, x * z * z, z ** 3], -1)

    def __call__(self, x, z):
        return self._terms(np.asarray(x, dtype=float), np.asarray(z, dtype=float)) @ self.k

def wide_line(u):
    """Where the lip line goes when the mouth is stretched wide: larger, further towards the
    middle of the face, and still not quite level."""
    return (-0.178 + 0.158 * u, -0.522 - 0.020 * u + 0.012 * np.abs(u) ** 2)

def shape(name, p, lower, surface):
    """Where a lip shape moves each point of the skin, as offsets."""
    p = np.asarray(p, dtype=float)
    u, d = np.clip(across(p), -1, 1), distance(p)
    sign = np.where(lower, -1.0, 1.0)
    at = lambda reach: (1 - smoothstep(d / reach)) * front(p)
    out = np.zeros_like(p)
    ellipse = np.sqrt(np.clip(1 - u ** 2, 0, 1))
    if name == "Mouth.Rest":            # the look he has when he is not talking
        up = REST[1] * np.sqrt(np.clip(1 - (u * HALF / REST[0]) ** 2, 0, 1)) * at(0.045)
        lean = np.array([-SLOPE, 1.0]) / math.hypot(SLOPE, 1)
        out[:, 0], out[:, 2] = sign * up * lean[0], sign * up * lean[1]
        return out
    if name == "Mouth.Wide":            # "ee", and the width for every open sound
        x, z = wide_line(u)
        out[:, 0] = (x - (X + HALF * u)) * at(0.21)
        out[:, 2] = (z - (Z + SLOPE * HALF * u)) * at(0.15)
    elif name == "Mouth.Round":         # "oo": lips pushed out into a ring
        out[:, 0] = (0.010 - 0.016 * u) * at(0.16)
        out[:, 2] = (0.012 - 0.6 * SLOPE * HALF * u) * at(0.14) + sign * 0.030 * ellipse * at(0.085)
        out[:, 1] = -0.052 * at(0.12)
    elif name == "Mouth.Upper":         # the top lip lifts off the teeth
        out[:, 2] = np.where(lower, 0, 0.044 * gape(u) * at(0.11))
    elif name == "Mouth.Tuck":          # "f": the bottom lip folds in under the teeth
        out[:, 1] = np.where(lower, 0.024 * gape(u) * at(0.05), 0)
        out[:, 2] = np.where(lower, 0.016 * gape(u) * at(0.05), 0)
    # Slide over the muzzle rather than through it.
    out[:, 1] += surface(p[:, 0] + out[:, 0], p[:, 2] + out[:, 2]) - surface(p[:, 0], p[:, 2])
    return out


# ---------------------------------------------------------------- cutting the skin
def _co(verts):
    return np.array([v.co[:] for v in verts]).reshape(-1, 3)

def _near(bm, reach):
    vs = [v for v in bm.verts if v.co.y < -0.50 and -0.66 < v.co.z < -0.38]
    return [v for v, d in zip(vs, distance(_co(vs))) if d < reach]

def smooth_skin(bm):
    """Fill in the pit and refine the skin round the slit. Returns the curve of the muzzle."""
    near = _near(bm, 0.24)
    p = _co(near)
    r = np.hypot(p[:, 0] - X, p[:, 2] - Z)
    flat = p[:, 2] > UNDER          # the underside of the chin is not part of the curve
    surface = Surface(p[(r > DIMPLE_R) & flat])
    k = 1 - smoothstep((r - 0.80 * DIMPLE_R) / (0.45 * DIMPLE_R))
    off = np.abs(surface(p[:, 0], p[:, 2]) - p[:, 1])
    print(f"mouth: the pit was {off[k > 0.9].max():.3f} deep, skin around it fitted within "
          + ", ".join(f"{off[(k == 0) & flat & (r < far)].max():.4f} to {far}" for far in (0.10, 0.12, 0.15)))
    for v, y, w in zip(near, surface(p[:, 0], p[:, 2]), k):
        v.co.y += float(w * (y - v.co.y))

    pool = set(_near(bm, REACH + 0.06))
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3 and any(v in pool for v in f.verts)])
    for _ in range(8):
        pool = set(_near(bm, REACH + 0.04))
        edges = [e for e in bm.edges if e.verts[0] in pool and e.verts[1] in pool]
        a, b = _co([e.verts[0] for e in edges]), _co([e.verts[1] for e in edges])
        want = FINE + 0.36 * np.maximum(distance((a + b) / 2) - 0.02, 0)
        size = np.linalg.norm(a - b, axis=1)
        long = np.nonzero(size > 1.4 * want)[0]
        if not len(long):
            break
        for e in [edges[i] for i in long[np.argsort(-size[long], kind="stable")]]:
            facing = [(f, next(v for v in f.verts if v not in e.verts)) for f in e.link_faces]
            _e, mid = bmesh.utils.edge_split(e, min(e.verts, key=lambda v: v.co[:]), 0.5)
            for f, v in facing:
                bmesh.utils.face_split(f, mid, v)
    # The new points lie on the flat faces they were cut from: ease them on to the curve.
    vs = _near(bm, REACH)
    p = _co(vs)
    k = (1 - smoothstep((distance(p) - 0.045) / (REACH - 0.045))) * smoothstep((p[:, 2] - UNDER) / 0.025)
    for v, y, w in zip(vs, surface(p[:, 0], p[:, 2]), k):
        v.co.y += float(w * (y - v.co.y))
    return surface

def shape_lips(bm):
    """Turn the edges of the slit in a little, between two soft lips."""
    vs = _near(bm, REACH)
    p = _co(vs)
    u, d = across(p), distance(p)
    end = 1 - smoothstep((np.abs(u) - 0.35) / 0.35)
    y = end * (0.009 * np.exp(-(d / 0.010) ** 2) - 0.004 * np.exp(-((d - 0.026) / 0.013) ** 2))
    for v, dy in zip(vs, y):
        v.co.y += float(dy)

def cut(bm):
    """Slit the skin along the lip line. Returns {BMVert: is it on the lower side?} and the
    points of the slit from one corner to the other."""
    pool = _near(bm, REACH)
    s = dict(zip(pool, above(_co(pool))))
    on = set()
    for v, h in s.items():
        if abs(h) < 0.0012:                 # close enough: take it to the line rather than leave a sliver
            v.co.z -= h
            on.add(v)
    for e in [e for e in bm.edges if e.verts[0] in s and e.verts[1] in s]:
        a, b = sorted(e.verts, key=lambda v: v.co[:])       # the same order on both sides of a UV seam
        if a in on or b in on or s[a] * s[b] >= 0:
            continue
        _e, v = bmesh.utils.edge_split(e, a, s[a] / (s[a] - s[b]))
        v.co.z = float(line(v.co.x))
        on.add(v)
    for f in [f for f in bm.faces if sum(v in on for v in f.verts) == 2]:
        a, b = [v for v in f.verts if v in on]
        if not any(e.other_vert(a) is b for e in a.link_edges if e in f.edges):
            bmesh.utils.face_split(f, a, b)
    for u in (-1, 1):       # the corners fall exactly where the lips are said to meet
        x = X + u * HALF
        end = min((v.co.copy() for v in on), key=lambda q: abs(q.x - x))
        for v in on:
            if (v.co - end).length < 1e-5:
                v.co.x, v.co.z = x, float(line(x))

    def height(f):
        return above(np.array(f.calc_center_median()[:]))
    slit = [e for e in bm.edges if e.verts[0] in on and e.verts[1] in on
            and all(abs(across(np.array(v.co[:]))) < 1 + 1e-4 for v in e.verts)]
    ends = {tuple(round(c, 5) for c in v.co): v.co.copy() for e in slit for v in e.verts}
    bmesh.ops.split_edges(bm, edges=[e for e in slit if len(e.link_faces) == 2
                                     and height(e.link_faces[0]) * height(e.link_faces[1]) < 0])
    bmesh.ops.triangulate(bm, faces=list({f for v in on if v.is_valid for f in v.link_faces if len(f.verts) > 3}))

    lower = {}
    for v in bm.verts:
        q = np.array(v.co[:])
        h = above(q)
        if abs(h) < 1e-4:
            h = np.mean([height(f) for f in v.link_faces])
        lower[v] = bool(h < 0)
    points = np.array([ends[k][:] for k in sorted(ends)])
    return lower, points


# ---------------------------------------------------------------- inside
class Part:
    """A piece of the inside of the mouth, all in rest positions."""

    def __init__(self, points, faces, uv, jaw, bone="Jaw"):
        self.points, self.faces, self.uv, self.jaw, self.bone = np.asarray(points), faces, np.asarray(uv), np.asarray(jaw), bone
        self.shapes = {name: np.zeros_like(self.points) for name in SHAPES}

def _strip(rows, cols):
    return [(r * cols + c, r * cols + c + 1, (r + 1) * cols + c + 1, (r + 1) * cols + c)
            for r in range(rows - 1) for c in range(cols - 1)]

# The lining runs in from the lip and opens at once into a room as wide as the mouth ever gets:
# (depth behind the skin, half width, height of the roof, of the floor, share of the lip shapes, texture v)
# It starts a hair behind the skin: at the same depth it would show through a shut seam.
LIPS = ((0.0008, 0.0, 1.0, 0.0), (0.007, 0.002, 1.0, 0.10), (0.015, 0.006, 0.95, 0.22))
ROOM = ((0.055, 0.138, 0.066, -0.046, 0.15, 0.45), (0.100, 0.142, 0.080, -0.056, 0.0, 0.70),
        (0.165, 0.125, 0.060, -0.055, 0.0, 0.88), (0.225, 0.090, -0.004, -0.004, 0.0, 1.0))

def lining(slit, surface):
    """Roof and floor of the mouth, starting from the slit's own points so the lips never gap."""
    u = np.clip(across(slit), -1, 1)
    round_ = np.clip(1 - np.abs(u) ** 2.6, 0, 1) ** 0.5
    cx, cz = wide_line(0.0)
    parts = []
    for low in (False, True):
        sign = -1 if low else 1
        pts, uv, jaw, follow = [], [], [], []
        def row(q, share, v, swing=1.0):
            pts.append(q); follow.append(np.full(len(u), share)); jaw.append(swing * gape(u) if low or swing < 1 else 0 * u)
            uv.append(np.stack([(u + 1) / 2, np.full_like(u, v)], 1))
        for back, up, share, v in LIPS:
            row(slit + np.stack([0 * u, back + 0 * u, sign * up * round_], 1), share, v)
        for back, half, roof, floor, share, v in ROOM:
            x, z = cx + half * u, cz + (floor if low else roof) * round_
            row(np.stack([x, surface(x, np.maximum(z, -0.60)) + back, z], 1), share, v, 0.5 if v == 1 else 1.0)
        part = Part(np.vstack(pts), _strip(len(pts), len(u)), np.vstack(uv), np.concatenate(jaw))
        lip = {name: shape(name, slit, np.full(len(u), low), surface) for name in SHAPES}
        for name in SHAPES:
            part.shapes[name] = np.tile(lip[name], (len(pts), 1)) * np.concatenate(follow)[:, None]
        parts.append(part)
    return parts

def teeth(surface, cols=29, reach=0.80):
    """One soft row behind the top lip, where that is when the mouth is wide."""
    u = np.linspace(-reach, reach, cols)
    x, z = wide_line(u)
    y = surface(x, z)
    drop = 0.034 * (1 - 0.5 * (np.abs(u) / reach) ** 4)
    # over the gum, down the front, round the edge and up the back
    ring = ((0.030, 0.050, 0.0), (0.024, 0.024, 0.0), (0.024, 0.024, -0.85), (0.028, 0.024, -1.0), (0.036, 0.024, -0.95), (0.040, 0.050, 0.0))
    pts = np.vstack([np.stack([x, y + b, z + up + k * drop], 1) for b, up, k in ring])
    uv = np.vstack([np.stack([(u / reach + 1) / 2, np.full_like(u, v)], 1) for v in (0, 0.2, 0.8, 1, 1, 1)])
    part = Part(pts, _strip(len(ring), cols), uv, np.zeros(len(pts)))
    # Nothing white may show through the small mouth he has at rest, or a pursed one.
    part.shapes["Mouth.Rest"][:, 2] = 0.055
    part.shapes["Mouth.Round"][:, 2] = 0.060
    part.shapes["Mouth.Upper"][:, 2] = 0.012
    return part

def tongue(surface, nu=18, nv=10):
    """A rounded tongue lying on the floor of the mouth, with a groove down it."""
    r = np.array([0.088, 0.074, 0.022])
    cx, cz = wide_line(0.0)[0], -0.566
    c = np.array([cx, float(surface(cx, cz)) + 0.040 + r[1], cz])
    phi = np.linspace(0, math.pi, nv)[:, None]
    th = np.linspace(0, 2 * math.pi, nu + 1)[None]
    d = np.stack([np.sin(phi) * np.cos(th), -np.cos(phi) * np.ones_like(th), np.sin(phi) * np.sin(th)], -1).reshape(-1, 3)
    p = c + d * r
    p[:, 2] -= 0.007 * np.exp(-(d[:, 0] / 0.22) ** 2) * (d[:, 2] > 0)
    uv = np.stack([(d[:, 0] + 1) / 2, (d[:, 1] + 1) / 2], 1)
    part = Part(p, _strip(nv, nu + 1), uv, np.ones(len(p)), bone="Tongue")
    part.shapes["Mouth.Rest"][:] = (0, 0.060, -0.020)           # drawn back, out of sight
    return part


# ---------------------------------------------------------------- colour
LIP = np.array([0.022, 0.006, 0.003])           # the line between shut lips
LINING = np.array([[0.045, 0.010, 0.006], [0.070, 0.010, 0.009], [0.060, 0.007, 0.007], [0.014, 0.002, 0.003]])
TOOTH = np.array([[0.62, 0.52, 0.40], [0.86, 0.82, 0.70]])
TONGUE_RGB = np.array([[0.66, 0.13, 0.13], [0.30, 0.045, 0.050]])

def _ramp(stops, t):
    at = np.linspace(0, 1, len(stops))
    return np.stack([np.interp(t, at, stops[:, k]) for k in range(3)], -1)

def swatch(kind, u, v):
    """Colour of the inside, over the unit square its texture cell stands for."""
    if kind == "lining":
        return _ramp(LINING, v) * (1 - 0.45 * np.abs(2 * u - 1) ** 3)[..., None]
    if kind == "teeth":
        gap = np.abs(((u * 6) % 1) - 0.5) * 2           # a hint of separate teeth
        return _ramp(TOOTH, np.minimum(v * 1.6, 1)) * (1 - 0.22 * smoothstep((gap - 0.80) / 0.2))[..., None]
    groove = np.exp(-((u - 0.5) / 0.05) ** 2)
    return _ramp(TONGUE_RGB, v) * (1 - 0.25 * groove)[..., None]

def paint_skin(colours, p, n):
    """Take the painted mark off the muzzle and shade the edge of the real mouth instead."""
    near = np.nonzero((n[:, 1] < 0.35) & (p[:, 1] < -0.5) & (np.abs(p[:, 0] - X) < 0.20) & (np.abs(p[:, 2] - Z) < 0.13))[0]
    q = p[near]
    d = distance(q)
    ring = np.nonzero((d > 0.040) & (d < 0.075))[0]
    ring = near[ring[::max(1, len(ring) // 500)]]
    under = d < 0.060
    into, k = near[under], 1 - smoothstep((d[under] - 0.036) / 0.022)
    skin = np.concatenate([(lambda w: (w @ colours[ring]) / w.sum(1, keepdims=True))(
        1.0 / (((part[:, None] - p[ring][None]) ** 2).sum(-1) + 2e-4)) for part in np.array_split(p[into], max(1, len(into) // 3000))])
    colours[into] += k[:, None] * (skin - colours[into])
    along = np.maximum(np.abs(across(q)) * HALF - REST[0], 0)       # past the ends of the mark
    edge = np.hypot(np.maximum(np.abs(above(q)) * 0.947, 0), along)
    dark = np.clip(np.exp(-(edge / 0.0055) ** 2) + 0.45 * np.exp(-(edge / 0.017) ** 2), 0, 1)
    colours[near] += dark[:, None] * (LIP - colours[near])

def bare(p):
    """1 where the skin at the lips is too tight for fur."""
    return smoothstep((0.020 - distance(p)) / 0.014) * (p[:, 1] < -0.5)
