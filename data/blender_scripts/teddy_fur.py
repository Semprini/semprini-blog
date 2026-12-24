"""Short plush fur for the avatar, as colour and relief baked into its textures.

Every strand is a function of position in space and of the way the fur lies there, never
of where a texel happens to sit in the texture. UV seams, and the join between the head
and the body, therefore do not exist as far as the fur is concerned.

Used by build_avatar.py. Points are (n, 3); Blender axes, Z up, facing -Y.
"""
import math
from concurrent.futures import ThreadPoolExecutor

import numpy as np

# (strand spacing, strand length, share of the relief): tufts, then the hairs in them.
# The avatar is shown about 300 px tall, so the tufts are what reads there; the hairs
# are for looking closely.
LAYERS = ((0.024, 0.180, 0.25), (0.0085, 0.140, 0.75))
STEPS = 14
RELIEF = 0.0014         # height of the fur from root to tip
CONTRAST = np.array([0.065, 0.090, 0.125])     # how much darker, and more amber, the roots are
CRISP = 0.70            # how distinct the hairs are: lower lets them melt into each other
WOBBLE = 0.18           # how far strands stray from the lie of the fur
NOSE = np.array([-0.15, -0.74, -0.24])      # the fur on the head runs back from here

_GRID = 64
_table = np.random.default_rng(11).random((_GRID,) * 3).astype(np.float32).ravel()


def smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _noise(q):
    """Smoothly interpolated random values on an integer lattice, one per point."""
    f = np.floor(q)
    i = f.astype(np.int32)
    t = q - f
    t = t * t * (3 - 2 * t)
    m = _GRID - 1
    x0, y0, z0 = (i[:, 0] & m) * _GRID * _GRID, (i[:, 1] & m) * _GRID, i[:, 2] & m
    x1, y1, z1 = ((i[:, 0] + 1) & m) * _GRID * _GRID, ((i[:, 1] + 1) & m) * _GRID, (i[:, 2] + 1) & m
    tx, ty, tz = t[:, 0], t[:, 1], t[:, 2]
    def edge(x, y):
        a = _table[x + y + z0]
        return a + tz * (_table[x + y + z1] - a)
    a = edge(x0, y0); a += ty * (edge(x0, y1) - a)
    b = edge(x1, y0); b += ty * (edge(x1, y1) - b)
    return a + tx * (b - a)


def _tangent(d, n):
    d = d - np.einsum("ij,ij->i", d, n)[:, None] * n
    return d / np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-6)


def _strands(p, n, flow):
    stray = np.stack([_noise(p / 0.16 + o) for o in (3.7, 21.3, 44.9)], 1) - 0.5
    flow = flow / np.maximum(np.linalg.norm(flow, axis=1, keepdims=True), 1e-6)
    along = np.linalg.norm(flow - np.einsum("ij,ij->i", flow, n)[:, None] * n, axis=1)
    lie = _tangent(_tangent(flow, n) + 2 * WOBBLE * stray, n)
    out = np.zeros(len(p), dtype=np.float32)
    for gap, length, share in LAYERS:
        # Smear noise along the lie of the fur, heavier the further it has come: each
        # strand then brightens from root to tip and stops short, like a hair's end.
        acc = np.zeros(len(p), dtype=np.float32)
        for k in range(STEPS):
            t = (k + 0.5) / STEPS
            acc += t * _noise((p - lie * (t * length)) / gap + 17.0 * share)
        w = (np.arange(STEPS) + 0.5) / STEPS
        spread = 0.17 * math.sqrt((w ** 2).sum()) * math.sqrt(max(1.0, 1.4 * STEPS * gap / length))
        v = (acc - 0.5 * w.sum()) / spread
        # crowd the values towards the ends, so hairs have edges instead of melting together
        out += share * np.tanh(CRISP * v)
    # Where the fur points straight out - fingertips, the tail - strands meet in a star; fade it.
    return out * (0.25 + 0.75 * smoothstep((along - 0.10) / 0.45))


def strands(p, n, flow, chunk=120000, workers=6):
    """Height of the fur at each point, about -1 (root) to 1 (tip)."""
    p, n, flow = (np.asarray(a, dtype=np.float32) for a in (p, n, flow))
    parts = range(0, len(p), chunk)
    with ThreadPoolExecutor(workers) as pool:
        done = pool.map(lambda s: _strands(p[s:s + chunk], n[s:s + chunk], flow[s:s + chunk]), parts)
        return np.concatenate(list(done)) if len(p) else np.zeros(0, dtype=np.float32)


def tint(colours, height, amount):
    """Darken towards the roots and lift the tips; `amount` is 0 where there is no fur."""
    return np.clip(colours * np.exp((height * amount)[:, None] * CONTRAST), 0, 1)


def head_flow(p):
    """On the head the fur lies back from the nose, over the brow and out along the ears."""
    return p - NOSE


def body_flow(teddy, p, weights):
    """Down the body, along the arms to the fingers, and forward over the feet."""
    d = np.tile([0.0, 0.0, -1.0], (len(p), 1))
    q = teddy.body(p)
    tail = np.array([0.0, 0.40, -1.60])
    near_tail = smoothstep((0.17 - np.linalg.norm(q - tail - [0, 0.05, -0.02], axis=1)) / 0.05)[:, None]
    d = d + near_tail * ((q - tail) / 0.1 - d)
    for side in "LR":
        a = teddy.arms[side]
        w = sum(weights[f"{b}.{side}"] for b in ("UpperArm", "ForeArm", "Hand"))[:, None]
        run = teddy.along(teddy.lower(p, side), a)
        mid = (a["run"][1:] + a["run"][:-1]) / 2
        step = np.diff(a["line"], axis=0)
        step /= np.linalg.norm(step, axis=1, keepdims=True)
        axis = np.stack([np.interp(run, mid, step[:, k]) for k in range(3)], 1) @ a["lift"].T
        d = d + w * (axis - d)
        f = weights[f"Foot.{side}"][:, None] * smoothstep((-1.90 - p[:, 2]) / 0.12)[:, None]
        d = d + f * (np.array([0.0, -1.0, -0.25]) - d)
    return d


def normal_map(height, covered, texel):
    """Tangent-space normals (+Y up) from a height image; `texel` is each texel's size in space."""
    def slope(axis):
        up, down = np.roll(height, -1, axis), np.roll(height, 1, axis)
        return (up - down) / (2 * np.maximum(texel, 1e-6))
    n = np.stack([-slope(1), -slope(0), np.ones_like(height)], -1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    n[~covered] = (0, 0, 1)
    return n * 0.5 + 0.5
