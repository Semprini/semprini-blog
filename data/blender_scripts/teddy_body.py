"""One continuous teddy body for the Semprini avatar: chest, belly, arms, paws, legs, feet.

Used by build_avatar.py. The body is described as a signed distance field - a
handful of ellipsoids and tubes joined with a smooth minimum - and meshed in one
go, so there is no join anywhere for a line to show along: the shoulders, hips
and fingers all flow out of the same surface.

It is sculpted with the arms lifted away from the sides (ARM_LIFT), because an arm
resting against the belly would otherwise fuse to it, then lowered into the rig's
rest pose through the same skin weights the armature uses.

Everything here is numpy on world-space points, shape (n, 3). Blender axes: Z up,
the character faces -Y, and its left is +X.
"""
import math

import bmesh
import bpy
import numpy as np
import openvdb

# ---------------------------------------------------------------- shape
VOXEL = 0.013           # sampling of the field; fine enough to resolve the fingers
TARGET_FACES = 11000    # quads after the flow-aligned remesh
ARM_LIFT = math.radians(36.0)
SOLE_Z = -2.17          # avatar.js frames the camera on this

# (centre, radii), in body space: x and y from the body's centre line, z absolute.
NECK = ((0.0, 0.0, -0.56), (0.350, 0.300, 0.34))
CHEST = ((0.0, 0.015, -0.92), (0.435, 0.370, 0.46))
BELLY = ((0.0, -0.075, -1.37), (0.560, 0.500, 0.480))
HIPS = ((0.0, -0.005, -1.62), (0.470, 0.410, 0.300))
TAIL = ((0.0, 0.455, -1.62), (0.105, 0.105, 0.105))
TORSO_BLEND = 0.22

ARM_ROOT_X = 0.36       # where the arm tube starts, inside the chest
ARM_R = (0.185, 0.172, 0.146)       # shoulder, elbow, wrist
ARM_JOIN = 0.16         # fillet between arm and chest

LEG_X, LEG_TOP_Z, ANKLE_Z = 0.245, -1.58, -1.98
LEG_R = (0.232, 0.188)  # hip, ankle
LEG_JOIN = 0.09
FOOT = ((0.262, -0.135, -2.055), (0.205, 0.285, 0.150))
TOES = [(-0.112, -0.330), (0.0, -0.372), (0.112, -0.330)]    # x from the foot's centre, y
TOE_R = (0.092, 0.104, 0.096)
TOE_Z = -2.075

# Hand space: u along the hand from the wrist, v towards the thumb, w out of the palm.
PALM = ((0.115, 0.0, 0.0), (0.165, 0.192, 0.142))
FINGERS = [  # base (u, v, w), tip (u, v, w), radius at base and tip
    ((0.140, 0.108, 0.0), (0.212, 0.128, 0.026), 0.084, 0.080),
    ((0.150, 0.000, 0.0), (0.240, 0.000, 0.030), 0.088, 0.084),
    ((0.140, -0.108, 0.0), (0.212, -0.128, 0.026), 0.084, 0.080),
]
THUMB = ((0.040, 0.120, 0.020), (0.118, 0.222, 0.046), 0.080, 0.074)
FINGER_JOIN = 0.022     # small, so a crease is left between the fingers
PAD_PUFF = 0.013        # how far the pads stand out of the fur

# Pads are ellipsoids that cut the surface; inside is pad, outside is fur.
HAND_PADS = [
    ((0.082, 0.0, 0.140), (0.092, 0.116, 0.070)),
    ((0.236, 0.136, 0.092), (0.044, 0.045, 0.056)),
    ((0.266, 0.000, 0.100), (0.046, 0.047, 0.056)),
    ((0.236, -0.136, 0.092), (0.044, 0.045, 0.056)),
    ((0.126, 0.236, 0.108), (0.043, 0.041, 0.056)),
]
FOOT_PADS = [((0.0, -0.075, SOLE_Z), (0.120, 0.135, 0.040))] + [
    ((x * 1.04, y - 0.030, SOLE_Z + 0.012), (0.046, 0.048, 0.050)) for x, y in TOES]


# ---------------------------------------------------------------- distance fields
def smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def smin(a, b, k):
    h = np.maximum(k - np.abs(a - b), 0.0) / k
    return np.minimum(a, b) - h * h * h * k / 6.0


def smax(a, b, k):
    return -smin(-a, -b, k)


def ellipsoid(p, centre, radii):
    q = p - np.asarray(centre)
    r = np.asarray(radii, dtype=float)
    k0 = np.linalg.norm(q / r, axis=1)
    k1 = np.linalg.norm(q / (r * r), axis=1)
    return np.where(k1 > 1e-9, k0 * (k0 - 1.0) / np.maximum(k1, 1e-9), -r.min())


def tube(p, points, radii):
    """Distance to a polyline whose radius varies along its length."""
    pts = np.asarray(points, dtype=float)
    d = np.full(len(p), 1e9)
    for a, b, ra, rb in zip(pts, pts[1:], radii, radii[1:]):
        ab = b - a
        t = np.clip(((p - a) @ ab) / (ab @ ab), 0.0, 1.0)
        d = np.minimum(d, np.linalg.norm(p - a - t[:, None] * ab, axis=1) - (ra + (rb - ra) * t))
    return d


def edge_list(faces):
    pairs = [(f[i], f[i - 1]) for f in faces for i in range(len(f))]
    return np.unique(np.sort(np.array(pairs), axis=1), axis=0)


def relax(p, edges, k, steps):
    """Laplacian smoothing; `k` is a strength, per point or for all of them."""
    n = len(p)
    a, b = edges[:, 0], edges[:, 1]
    deg = np.maximum(np.bincount(edges.ravel(), minlength=n), 1)[:, None]
    for _ in range(steps):
        acc = np.stack([np.bincount(a, p[b, c], n) + np.bincount(b, p[a, c], n) for c in range(p.shape[1])], 1)
        p = p + k * (acc / deg - p)
    return p


# ---------------------------------------------------------------- the body
class Teddy:
    """The body for a given rig: `joints` are build_avatar's arm joints."""

    HAND_PADS, FOOT_PADS = HAND_PADS, FOOT_PADS

    def __init__(self, centre, joints):
        self.c = np.array([centre[0], centre[1], 0.0])
        self.arms = {}
        for side, s in (("L", 1.0), ("R", -1.0)):
            j = {k: np.asarray(v, dtype=float) for k, v in joints[side].items() if k != "r"}
            h = j["fdir"] / np.linalg.norm(j["fdir"])
            medial = np.array([-s, 0.0, 0.0])
            v = medial - (medial @ h) * h
            v /= np.linalg.norm(v)
            w = np.cross(h, v) * (1.0 if side == "R" else -1.0)
            if w[2] > 0:            # the palm faces down and back at rest
                w = -w
            # One soft curve from the chest to the wrist, bending around the elbow.
            root = np.array([self.c[0] + s * ARM_ROOT_X, j["shoulder"][1], -0.71])
            t = np.linspace(0, 1, 25)[:, None]
            c1 = root + 0.88 * (j["elbow"] - root)
            c2 = j["wrist"] + 0.70 * (j["elbow"] - j["wrist"])
            line = ((1 - t) ** 3 * root + 3 * t * (1 - t) ** 2 * c1 + 3 * t * t * (1 - t) * c2 + t ** 3 * j["wrist"])
            line = np.vstack([line, j["wrist"] + h * 0.06])
            run = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))])
            at_elbow = run[np.argmin(np.linalg.norm(line - j["elbow"], axis=1))]
            radii = np.interp(run, [0, at_elbow, run[-2]], ARM_R)
            a = s * ARM_LIFT        # lifts the arm outwards, about the shoulder
            lift = np.array([[math.cos(a), 0, -math.sin(a)], [0, 1, 0], [math.sin(a), 0, math.cos(a)]])
            self.arms[side] = dict(j, s=s, h=h, frame=np.array([h, v, w]), line=line, radii=radii,
                                   run=run, lift=lift, elbow_run=at_elbow)

    # -- spaces
    def body(self, p):
        return p - self.c

    def lower(self, p, side):
        """Sculpting pose (arms lifted) -> rest pose, rigidly with the arm."""
        a = self.arms[side]
        return (p - a["shoulder"]) @ a["lift"] + a["shoulder"]

    def hand(self, p, side):
        a = self.arms[side]
        return (self.lower(p, side) - a["wrist"]) @ a["frame"].T

    def foot(self, p, side):
        q = self.body(p).copy()
        q[:, 0] = q[:, 0] * self.arms[side]["s"] - FOOT[0][0]
        return q

    # -- parts
    def d_torso(self, p):
        q = self.body(p)
        d = smin(ellipsoid(q, *CHEST), ellipsoid(q, *BELLY), TORSO_BLEND)
        d = smin(d, ellipsoid(q, *HIPS), TORSO_BLEND)
        d = smin(d, ellipsoid(q, *NECK), 0.16)
        return smin(d, ellipsoid(q, *TAIL), 0.03)

    def d_hand(self, p, side):
        q = self.hand(p, side)
        fingers = None
        for a, b, ra, rb in FINGERS:
            f = tube(q, (a, b), (ra, rb))
            fingers = f if fingers is None else smin(fingers, f, FINGER_JOIN)
        d = smin(ellipsoid(q, *PALM), fingers, 0.045)
        a, b, ra, rb = THUMB
        d = smin(d, tube(q, (a, b), (ra, rb)), 0.045)
        return d - PAD_PUFF * self.pad_mask(q, HAND_PADS, 0.5)

    def d_arm(self, p, side):
        a = self.arms[side]
        d = tube(self.lower(p, side), a["line"], a["radii"])
        return smin(d, self.d_hand(p, side), 0.07)

    def d_leg(self, p, side):
        q = self.body(p).copy()
        q[:, 0] *= self.arms[side]["s"]
        d = tube(q, ((LEG_X, 0.0, LEG_TOP_Z), (FOOT[0][0], -0.02, ANKLE_Z)), LEG_R)
        f = ellipsoid(q, *FOOT)
        toes = None
        for x, y in TOES:
            t = ellipsoid(q, (FOOT[0][0] + x, y, TOE_Z), TOE_R)
            toes = t if toes is None else smin(toes, t, FINGER_JOIN)
        f = smin(f, toes, 0.04)
        d = smin(d, f, 0.10)
        d = smax(d, SOLE_Z - q[:, 2], 0.07)         # a flat sole with a soft edge
        return d

    def sdf(self, p):
        d = self.d_torso(p)
        legs = smin(self.d_leg(p, "L"), self.d_leg(p, "R"), 0.02)
        d = smin(d, legs, LEG_JOIN)
        for side in "LR":
            d = smin(d, self.d_arm(p, side), ARM_JOIN)
        return d

    def gradient(self, p, e=2e-3):
        g = np.empty_like(p)
        for k in range(3):
            o = np.zeros(3)
            o[k] = e
            g[:, k] = self.sdf(p + o) - self.sdf(p - o)
        return g / np.maximum(np.linalg.norm(g, axis=1, keepdims=True), 1e-9)

    def creases(self, p, n, h=0.045):
        """1 on open fur, falling towards 0.45 down in a fold: between the fingers, under an arm."""
        open_ = np.clip(self.sdf(p + h * n) / h, 0.0, 1.0)
        return 0.45 + 0.55 * smoothstep((open_ - 0.15) / 0.75)

    # -- pads
    @staticmethod
    def pad_mask(q, pads, soft):
        """1 inside a pad, 0 on the fur, over `soft` of the pad's own radius."""
        m = np.zeros(len(q))
        for c, r in pads:
            d = np.linalg.norm((q - np.asarray(c)) / np.asarray(r), axis=1)
            m = np.maximum(m, smoothstep((1.0 - d) / soft))
        return m

    @staticmethod
    def pad_distance(q, pads):
        """Signed distance to the nearest pad's outline (negative inside)."""
        return np.min([ellipsoid(q, c, r) for c, r in pads], axis=0)

    # -- meshing
    def project(self, p, steps=4):
        for _ in range(steps):
            p = p - self.gradient(p) * np.clip(self.sdf(p), -0.02, 0.02)[:, None]
        return p

    def isosurface(self, lo, hi, block=5):
        """Mesh the zero level, sampling the field only in blocks near the surface."""
        nb = np.ceil((hi - lo) / (VOXEL * block)).astype(int)
        n = nb * block
        size = VOXEL * block
        idx = np.stack(np.meshgrid(*[np.arange(k) for k in nb], indexing="ij"), -1).reshape(-1, 3)
        mid = lo + size * idx + VOXEL * (block - 1) / 2
        d = self.sdf(mid)
        field = np.repeat(np.repeat(np.repeat(d.reshape(nb), block, 0), block, 1), block, 2).astype(np.float32)
        near = idx[np.abs(d) < 1.6 * size]
        off = np.stack(np.meshgrid(*[np.arange(block)] * 3, indexing="ij"), -1).reshape(-1, 3)
        cell = (near[:, None, :] * block + off[None]).reshape(-1, 3)
        field[tuple(cell.T)] = self.sdf(lo + VOXEL * cell)
        grid = openvdb.FloatGrid(background=0.2)
        grid.copyFromArray(np.clip(field, -0.2, 0.2))
        pts, quads = grid.convertToQuads(isovalue=0.0)
        print("body: sampled", len(cell), "of", int(np.prod(n)), "voxels")
        return lo + VOXEL * pts.astype(float), quads

    def mesh(self):
        """Quad mesh of the body in the sculpting pose: (points, faces)."""
        lo = np.array([self.c[0] - 1.30, self.c[1] - 1.05, SOLE_Z - 0.06])
        hi = np.array([self.c[0] + 1.30, self.c[1] + 0.70, -0.18])
        pts, quads = self.isosurface(lo, hi)
        # even the raw quads out: QuadriFlow refuses a mesh with near-zero edges
        pts = relax(pts, edge_list(quads), 0.5, 4)

        me = bpy.data.meshes.new("teddy_tmp")
        me.from_pydata(pts.tolist(), [], quads[:, ::-1].tolist())
        ob = bpy.data.objects.new("teddy_tmp", me)
        bpy.context.scene.collection.objects.link(ob)
        bpy.ops.object.select_all(action="DESELECT")
        ob.select_set(True)
        bpy.context.view_layer.objects.active = ob
        res = bpy.ops.object.quadriflow_remesh(mode="FACES", target_faces=TARGET_FACES, seed=3,
                                               use_mesh_symmetry=False)
        print("body: raw quads", len(quads), "remesh", res, "->", len(ob.data.polygons))
        assert "FINISHED" in res, "QuadriFlow rejected the body mesh"
        pts = np.array([v.co for v in ob.data.vertices])
        faces = [tuple(f.vertices) for f in ob.data.polygons]
        me = ob.data
        bpy.data.objects.remove(ob)
        bpy.data.meshes.remove(me)
        pts, faces = self.refine_paws(pts, faces)
        pts = self.project(pts)

        # outward winding: compare one well-defined face set with the field
        a, b, c = (pts[[f[k] for f in faces]] for k in range(3))
        fn = np.cross(b - a, c - a)
        if np.sum(np.einsum("ij,ij->i", fn, self.gradient((a + b + c) / 3))) < 0:
            faces = [f[::-1] for f in faces]
        return pts, faces

    def refine_paws(self, pts, faces):
        """Halve the quads on the hands and toes, where the body's spacing is too coarse."""
        fine = np.zeros(len(pts), dtype=bool)
        for side in "LR":
            fine |= (self.hand(pts, side)[:, 0] > 0.0) & (self.d_hand(pts, side) < 0.03)
            fine |= (self.foot(pts, side)[:, 1] < -0.20) & (np.abs(self.foot(pts, side)[:, 0]) < 0.24) \
                & (pts[:, 2] < TOE_Z + 0.16)
        bm = bmesh.new()
        vs = [bm.verts.new(q) for q in pts]
        for f in faces:
            bm.faces.new([vs[i] for i in f])
        bm.verts.index_update()
        edges = [e for e in bm.edges if all(fine[v.index] for v in e.verts)]
        bmesh.ops.subdivide_edges(bm, edges=edges, cuts=1, use_grid_fill=True)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
        bm.verts.index_update()
        pts = np.array([v.co for v in bm.verts])
        faces = [tuple(v.index for v in f.verts) for f in bm.faces]
        bm.free()
        return pts, faces

    # -- skinning
    def weights(self, p, hips_weight):
        """Per-bone weights in the sculpting pose; {bone: array}."""
        n = len(p)
        dt = self.d_torso(p)
        out = {}
        left = np.ones(n)
        for side in "LR":
            a = self.arms[side]
            da = self.d_arm(p, side)
            w = smoothstep(0.5 + (dt - da) / 0.30)
            # only ever on this arm's side of the chest
            w = w * smoothstep((self.body(p)[:, 0] * a["s"] - 0.20) / 0.16)
            q = self.lower(p, side)
            t = self.along(q, a)
            w_fore = smoothstep((t - a["elbow_run"] + 0.10) / 0.20)
            u = self.hand(p, side)[:, 0]
            w_hand = smoothstep((u + 0.07) / 0.11)
            out[f"UpperArm.{side}"] = w * (1 - w_fore)
            out[f"ForeArm.{side}"] = w * w_fore * (1 - w_hand)
            out[f"Hand.{side}"] = w * w_fore * w_hand
            left = left - w
        for side in "LR":
            s = self.arms[side]["s"]
            q = self.body(p)
            w = smoothstep(0.5 + (dt - self.d_leg(p, side)) / 0.22) * (q[:, 0] * s > 0)
            w = np.minimum(w, left)
            v = (LEG_TOP_Z + 0.13 - q[:, 2]) / (LEG_TOP_Z + 0.13 - SOLE_Z)
            w_shin = smoothstep((v - 0.35) / 0.35)
            w_foot = smoothstep((v - 0.70) / 0.22)
            out[f"Thigh.{side}"] = w * (1 - w_shin)
            out[f"Shin.{side}"] = w * (w_shin - w_foot * w_shin)
            out[f"Foot.{side}"] = w * w_shin * w_foot
            left = left - w
        left = np.clip(left, 0, 1)
        h = np.array([hips_weight(z) for z in p[:, 2]])
        out["Hips"] = left * h
        out["Torso"] = left * (1 - h)
        return out

    @staticmethod
    def along(q, a):
        """Arc length along the arm's centre line of the nearest point on it."""
        best = np.full(len(q), 1e9)
        t_out = np.zeros(len(q))
        for p0, p1, r0 in zip(a["line"], a["line"][1:], a["run"]):
            d = p1 - p0
            ln = np.linalg.norm(d)
            t = np.clip(((q - p0) @ d) / (ln * ln), 0, 1)
            dist = np.linalg.norm(q - p0 - t[:, None] * d, axis=1)
            near = dist < best
            best = np.where(near, dist, best)
            t_out = np.where(near, r0 + t * ln, t_out)
        return t_out

    def to_rest(self, p, faces, weights):
        """Lower the arms into the rig's rest pose, then relax the shoulders."""
        out = p.copy()
        moved = np.zeros(len(p))
        for side in "LR":
            w = sum(weights[f"{b}.{side}"] for b in ("UpperArm", "ForeArm", "Hand"))
            out += w[:, None] * (self.lower(p, side) - p)
            moved = np.maximum(moved, 4 * w * (1 - w))
        k = 0.5 * np.clip(moved * 1.3, 0, 1)[:, None]
        return relax(out, edge_list(faces), k, 14)
