"""Colour for the generated teddy body, matched to the head's own texture.

The head came with its lighting baked into its albedo: bright yellow where it faces
the light, amber to brown where it does not. A body in one flat yellow - or one
sampled from a single spot, as it used to be - therefore never matches it. Instead the
head's texture is fitted in two parts - how light the fur is for the way it faces
(second-order spherical harmonics), and which colour the head uses at that lightness -
and the body is painted with both. The same fit repairs the burnt back of the head.

All colours are linear RGB. Used by build_avatar.py.
"""
import numpy as np

FUR_FLATTEN = 0.35      # how far the body's baked light is pulled towards an even tone;
                        # the arms move, so a strong baked light would give them away
PAD_RIM = 0.009         # width of the darker seam around a pad
THREAD = np.array([0.105, 0.040, 0.012])


def srgb_to_linear(c):
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------------- the head's light
def harmonics(n):
    x, y, z = n.T
    return np.stack([np.ones_like(x), x, y, z, x * y, y * z, x * z, x * x - y * y, 3 * z * z - 1], 1)


def tone(c):
    """Perceptual lightness, 0..1: evenly spaced where the eye is, unlike luminance."""
    return np.clip(np.asarray(c) @ np.array([0.2126, 0.7152, 0.0722]), 0, None) ** (1 / 2.4)


class Light:
    """The head's fur: lightness as a function of facing, colour as a function of lightness."""

    def __init__(self, normals, colours, passes=25, bins=28):
        t = tone(colours)
        # The back of the head is burnt, so it cannot say how light it should be: hold it
        # to the tone of the sides, or the fit is free to go anywhere there.
        burnt = normals[:, 1] > 0.55
        sides = (normals[:, 1] > 0.10) & ~burnt
        t_fit = np.where(burnt, np.median(t[sides]), t)
        a = harmonics(normals)
        w = np.ones(len(a))
        for _ in range(passes):
            self.coef, *_ = np.linalg.lstsq(a * w[:, None], t_fit * w, rcond=None)
            err = np.abs(a @ self.coef - t_fit)
            w = 1.0 / (1.0 + (err / (1.5 * np.median(err) + 1e-6)) ** 2)     # shrug off outliers
        self.lo, self.hi = np.percentile(t[~burnt], (4, 97))
        # Palette: the typical colour of the head's fur at each lightness.
        good = ~burnt & (colours[:, 2] < 0.12 * colours[:, 0]) & (t > 0.18)
        edges = np.quantile(t[good], np.linspace(0, 1, bins + 1))
        which = np.clip(np.searchsorted(edges, t[good], side="right") - 1, 0, bins - 1)
        self.steps = np.array([np.median(t[good][which == i]) for i in range(bins)])
        ramp = np.array([np.median(colours[good][which == i], axis=0) for i in range(bins)])
        for _ in range(3):
            ramp[1:-1] = (ramp[:-2] + 2 * ramp[1:-1] + ramp[2:]) / 4
        self.ramp = ramp
        print(f"light fit: {len(a)} samples, median error {np.median(err):.3f}, "
              f"tones {self.lo:.2f}..{self.hi:.2f}")

    def colour(self, t):
        """Fur colour at lightness `t`; below the palette it simply fades to black."""
        c = np.stack([np.interp(t, self.steps, self.ramp[:, k]) for k in range(3)], 1)
        under = np.clip(t / self.steps[0], 0, 1)[:, None]
        return c * np.where(under < 1, under ** 2.4, 1.0)

    def lightness(self, normals, flatten=0.0):
        t = np.clip(harmonics(normals) @ self.coef, self.lo, self.hi)
        front = harmonics(np.array([[0.0, -0.94, 0.342]])) @ self.coef  # what the viewer sees most of
        return t + flatten * (np.clip(front, self.lo, self.hi) - t)

    def fur(self, normals, flatten=0.0, ao=None):
        t = self.lightness(normals, flatten)
        if ao is not None:
            t = t * np.clip(ao, 0.02, 1.0) ** 0.62
        return self.colour(t)


# ---------------------------------------------------------------- rasterising
def rasterise(uv, attrs, size, chunk=6000, unique=True):
    """Interpolate per-corner attributes over UV triangles.

    uv: (t, 3, 2); attrs: (t, 3, k). Returns (texel index array, values (m, k))."""
    px = uv * size - 0.5
    idx_all, val_all = [], []
    for s in range(0, len(px), chunk):
        t, a = px[s:s + chunk], attrs[s:s + chunk]
        lo = np.clip(np.floor(t.min(1)).astype(int), 0, size - 1)
        hi = np.clip(np.ceil(t.max(1)).astype(int), 0, size - 1)
        w, h = (hi - lo + 1).T
        n = w * h
        tri = np.repeat(np.arange(len(t)), n)
        k = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
        x = lo[tri, 0] + k % w[tri]
        y = lo[tri, 1] + k // w[tri]
        p0, p1, p2 = t[tri, 0], t[tri, 1], t[tri, 2]
        den = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])
        den = np.where(np.abs(den) < 1e-12, 1e-12, den)
        b1 = ((x - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (y - p0[:, 1])) / den
        b2 = ((p1[:, 0] - p0[:, 0]) * (y - p0[:, 1]) - (x - p0[:, 0]) * (p1[:, 1] - p0[:, 1])) / den
        b0 = 1 - b1 - b2
        ok = np.minimum(np.minimum(b0, b1), b2) >= -0.02
        tri, b = tri[ok], np.stack([b0, b1, b2], 1)[ok]
        idx_all.append(y[ok] * size + x[ok])
        val_all.append(np.einsum("ij,ijk->ik", b, a[tri]))
    idx, val = np.concatenate(idx_all), np.concatenate(val_all)
    if not unique:
        return idx, val
    idx, first = np.unique(idx, return_index=True)
    return idx, val[first]


def overlap(uv, points, size=512, apart=0.05):
    """Share of the used texels that two separate parts of the surface both claim."""
    idx, val = rasterise(uv, points, size, unique=False)
    order = np.argsort(idx)
    idx, val = idx[order], val[order]
    starts = np.flatnonzero(np.r_[True, idx[1:] != idx[:-1]])
    span = np.maximum.reduceat(val, starts) - np.minimum.reduceat(val, starts)
    return float((np.linalg.norm(span, axis=1) > apart).mean())


def spread(img, filled, steps):
    """Bleed island colours outwards so filtering never picks up the background."""
    img, filled = img.copy(), filled.copy()
    for _ in range(steps):
        acc = np.zeros_like(img)
        cnt = np.zeros(filled.shape, dtype=np.float32)
        for ax, d in ((0, 1), (0, -1), (1, 1), (1, -1)):
            f = np.roll(filled, d, ax)
            acc += np.roll(img, d, ax) * f[..., None]
            cnt += f
        new = ~filled & (cnt > 0)
        img[new] = acc[new] / cnt[new][:, None]
        filled |= new
    return img


# ---------------------------------------------------------------- the body
def paint_body(teddy, light, pad_colour, p, n, ao):
    """Colour at body points `p` (sculpting pose), facing `n`, with occlusion `ao`.

    Returns (colours, how much fur grows there: 0 on the pads)."""
    fur = light.fur(n, FUR_FLATTEN, ao)
    pad = np.zeros(len(p))
    rim = np.zeros(len(p))
    for side in "LR":
        for q, pads, reach in ((teddy.hand(p, side), teddy.HAND_PADS, 0.5),
                               (teddy.foot(p, side), teddy.FOOT_PADS, 0.6)):
            near = np.linalg.norm(q - np.mean([c for c, _ in pads], axis=0), axis=1) < reach
            if not near.any():
                continue
            d = teddy.pad_distance(q[near], pads)
            pad[near] = np.maximum(pad[near], smoothstep(0.5 - d / 0.006))
            rim[near] = np.maximum(rim[near], np.exp(-(d / PAD_RIM) ** 2))
    felt = pad_colour * (0.45 + 0.55 * ao)[:, None]
    c = fur + pad[:, None] * (felt - fur)
    c = c + (0.55 * rim)[:, None] * (c * np.array([0.45, 0.33, 0.30]) - c)
    return np.clip(c, 0, 1), (1 - pad) * (1 - 0.8 * rim)
