"""Give the Semprini avatar a complete teddy body, rig it for IK and export a GLB.

The source model is a bust that stops at the elbows. Its head is kept; everything
below the neck is replaced by one continuous body (teddy_body.py), coloured from the
head's own texture (teddy_paint.py) so that nothing shows where old meets new.

Usage:
  blender -b data/Semprini.blend --factory-startup --python data/blender_scripts/build_avatar.py -- \
      data/Semprini_rigged.blend app/static/models/glb/semprini_avatar.glb

Pass "" as the GLB path to build the .blend without exporting.

Coordinate notes (Blender, Z up, character faces -Y):
  +X is the character's LEFT (.L suffix), -X is its RIGHT (.R suffix).
"""
import sys, math, os, tempfile
import bpy, bmesh
import numpy as np
from mathutils import Vector, geometry
from mathutils.bvhtree import BVHTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import teddy_body
import teddy_fur as fur
import teddy_paint as paint

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT_BLEND = argv[0] if len(argv) > 0 else "/tmp/Semprini_rigged.blend"
OUT_GLB = argv[1] if len(argv) > 1 else ""

# ---------------------------------------------------------------- parameters
Z_CUT = -1.0            # where the bust ends; the torso bone starts here
Z_NECK = -0.63          # head / torso joint
HIPS_Z = -1.78
LEG_X, LEG_SPLAY = 0.22, 0.035          # leg bones: hip offset, and how much further out the ankle is
LEG_TOP_Z, LEG_BOT_Z = -1.45, teddy_body.SOLE_Z

# Joints, measured off the bust's arm stumps. avatar.js authors its gestures and arm
# reach against these, so the body is built around them rather than the reverse.
BODY_C = Vector((-0.10049, -0.12611, 0.0))
JOINTS = {
    "L": dict(shoulder=(0.39167, -0.15509, -0.72), elbow=(0.41167, -0.15509, -1.0),
              wrist=(0.48470, -0.56085, -1.32615), tip=(0.53163, -0.82154, -1.46699)),
    "R": dict(shoulder=(-0.61048, -0.15568, -0.72), elbow=(-0.63048, -0.15568, -1.0),
              wrist=(-0.70359, -0.56182, -1.32679), tip=(-0.75051, -0.82251, -1.46763)),
}

TEX_SIZE = int(os.environ.get("TEDDY_TEX", 2048))
WEB_TEX_SIZE = 1024     # textures in the GLB: the blog draws him under 700 device pixels tall
LID_BAND = 0.955        # the body is unwrapped below this v; the eyelids are painted above it
LID_CELL = {"L": (0.02, 0.10), "R": (0.14, 0.22)}      # u range of each eyelid in that band
BROW_CELL = (0.26, 0.30)                # and of the brows, which are one plain colour
PIT_AO = 0.72
BROW_INSET = 0.012      # how far the brows stand off the forehead they slide over
PAD_COLOUR = Vector((0.62, 0.215, 0.105))   # felt, a lighter shade of the nose

# The back of the head was closed with a crude triangle fan and a smeared texture.
BACK_C = Vector((-0.06, 0.40, -0.12))
NECK_C = Vector((-0.09, -0.18, -0.50))      # where the bust is cut away, under the chin
PANEL_RINGS = 9

# Face features (coordinates from data/blender_scripts/face_data.py analysis)
EYE = {  # painted-on eye patches on the head dome: x0, x1, z_top, z_bot
    "R": (-0.372, -0.192, 0.434, 0.178),
    "L": (0.024, 0.200, 0.358, 0.118),
}
LID_INSET = 0.014       # eyelid patch offset in front of the surface
LID_NX, LID_NZ = 11, 9
MOUTH_C = Vector((-0.213, -0.672, -0.558))   # small dark indent shell centroid (lip line)
MOUTH_W, MOUTH_H = 0.085, 0.045              # open-mouth patch half extents; chin ends ~0.09 below the lip
MOUTH_INSET = 0.012
MOUTH_NX, MOUTH_NZ = 11, 7
EAR_R_PIVOT = Vector((-0.47, -0.05, 0.75))   # up ear: root where the cup leaves the dome
EAR_R_TIP = Vector((-0.56, -0.04, 0.98))
EAR_L_PIVOT = Vector((0.45, -0.03, 0.62))    # folded ear: root at the side of the head
EAR_L_TIP = Vector((0.62, -0.10, 0.28))

# ---------------------------------------------------------------- helpers
def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

def smoothstep(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)

# ---------------------------------------------------------------- scene prep
scene = bpy.context.scene
mesh_ob = bpy.data.objects["mesh"]
mesh_ob.name = "SempriniAvatar"
for o in list(scene.objects):
    if o.type in {"CAMERA", "LIGHT"}:
        bpy.data.objects.remove(o, do_unlink=True)

bpy.ops.object.select_all(action="DESELECT")
mesh_ob.select_set(True)
bpy.context.view_layer.objects.active = mesh_ob
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
me = mesh_ob.data

mat0 = me.materials[0]
bsdf0 = next(n for n in mat0.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
tex_img = next(n for n in mat0.node_tree.nodes if n.type == "TEX_IMAGE").image
print("mat0 roughness", bsdf0.inputs["Roughness"].default_value,
      "metallic", bsdf0.inputs["Metallic"].default_value, "image", tex_img.name, tex_img.size[:])

# ---------------------------------------------------------------- analyse stumps
bm = bmesh.new()
bm.from_mesh(me)
bm.verts.ensure_lookup_table()
uv_layer = bm.loops.layers.uv.active

# Triangulated copy for BVH / UV lookup
bm_tri = bm.copy()
bmesh.ops.triangulate(bm_tri, faces=bm_tri.faces[:])
bm_tri.faces.ensure_lookup_table()
bvh = BVHTree.FromBMesh(bm_tri)
uv_tri = bm_tri.loops.layers.uv.active

W, H = tex_img.size
PIX = tex_img.pixels[:]

def sample_tex(uv):
    x = int(uv.x * W) % W
    y = int(uv.y * H) % H
    i = (y * W + x) * 4
    return Vector((srgb_to_linear(PIX[i]), srgb_to_linear(PIX[i + 1]), srgb_to_linear(PIX[i + 2])))

def colour_at_hit(loc, fidx):
    f = bm_tri.faces[fidx]
    l = f.loops
    uv = geometry.barycentric_transform(
        loc, l[0].vert.co, l[1].vert.co, l[2].vert.co,
        Vector((l[0][uv_tri].uv.x, l[0][uv_tri].uv.y, 0)),
        Vector((l[1][uv_tri].uv.x, l[1][uv_tri].uv.y, 0)),
        Vector((l[2][uv_tri].uv.x, l[2][uv_tri].uv.y, 0)))
    return sample_tex(uv)

# ---------------------------------------------------------------- face feature shells
# The model is a pile of overlapping shells; classify them before new geometry is added.
_seen = set()
_comps = []
for _v in bm.verts:
    if _v.index in _seen:
        continue
    _stack = [_v]
    _comp = []
    while _stack:
        _cur = _stack.pop()
        if _cur.index in _seen:
            continue
        _seen.add(_cur.index)
        _comp.append(_cur)
        for _e in _cur.link_edges:
            _o = _e.other_vert(_cur)
            if _o.index not in _seen:
                _stack.append(_o)
    _comps.append(_comp)

dome_comp = max(_comps, key=lambda c: sum(1 for v in c if v.co.z > 0.3))
dome_idx = {v.index for v in dome_comp}

feature_idx = {"Brow.R": set(), "Brow.L": set(), "Ear.L": set(), "Ear.R": set()}
for _comp in _comps:
    if _comp is dome_comp:
        continue
    n = len(_comp)
    c = sum((v.co for v in _comp), Vector()) / n
    idxs = {v.index for v in _comp}
    if n <= 40 and -0.38 < c.x < -0.18 and 0.44 < c.z < 0.52 and c.y < -0.2:
        feature_idx["Brow.R"] |= idxs        # black brow arc + lash strips
    elif n <= 40 and 0.02 < c.x < 0.24 and 0.36 < c.z < 0.47 and c.y < -0.2:
        feature_idx["Brow.L"] |= idxs
    elif n <= 130 and c.x > 0.42 and 0.08 < c.z < 0.66:
        feature_idx["Ear.L"] |= idxs         # folded ear flap shells
    elif n <= 130 and c.x < -0.32 and c.z > 0.60:
        feature_idx["Ear.R"] |= idxs         # up ear trim shells
for k, s in feature_idx.items():
    print(f"feature {k}: {len(s)} verts")

def ear_weight(p):
    """Spatial ear membership with a soft base, independent of which shell a vertex is on."""
    # up ear (.R): everything high on the -x side of the dome
    w_r = smoothstep((-0.26 - p.x) / 0.20) * smoothstep((p.z - 0.60) / 0.20)
    # folded ear (.L): the flap hanging off the +x side, front half only
    w_l = (smoothstep((p.x - 0.34) / 0.16)
           * smoothstep((p.z - 0.04) / 0.12) * smoothstep((0.72 - p.z) / 0.10)
           * smoothstep((0.18 - p.y) / 0.14))
    return w_l, w_r

new_vert_weights = {}   # BMVert -> {bone_name: weight}

# ---------------------------------------------------------------- materials
# setup_paint.py finds the generated fur by these two names, "mat_arms" and
# "semprini_arms". They date from when only the arms were generated.
mat_arms = bpy.data.materials.new("mat_arms")
mat_arms.use_nodes = True
nt = mat_arms.node_tree
nt.nodes.clear()
out = nt.nodes.new("ShaderNodeOutputMaterial")
bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
texn = nt.nodes.new("ShaderNodeTexImage")
texn.interpolation = "Linear"
nt.links.new(texn.outputs["Color"], bsdf.inputs["Base Color"])
nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
# Specular matters as much as colour here: left at its default the body carried a
# grey sheen that the head, at 0, does not have.
for name in ("Roughness", "Metallic", "Specular IOR Level"):
    bsdf.inputs[name].default_value = bsdf0.inputs[name].default_value
me.materials.append(mat_arms)
ARM_MAT_INDEX = len(me.materials) - 1

def add_fur_nodes(mat, shader):
    """Give a fur material its relief.

    No sheen: it looks like plush in Blender, but three.js lights it from the whole
    room, which bleaches the yellow and turns the black eyes grey."""
    tree = mat.node_tree
    img = tree.nodes.new("ShaderNodeTexImage")
    bump = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(img.outputs["Color"], bump.inputs["Color"])
    tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    return img

body_relief, head_relief = add_fur_nodes(mat_arms, bsdf), add_fur_nodes(mat0, bsdf0)

def flat_material(name, rgb, roughness=0.6):
    """Untextured material; JS finds the mouth parts by these names."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*rgb, 1.0)
    b.inputs["Roughness"].default_value = roughness
    m.diffuse_color = (*rgb, 1.0)
    me.materials.append(m)
    return len(me.materials) - 1

MOUTH_MASK_MAT = flat_material("mouth_mask", (0.02, 0.005, 0.005))
MOUTH_CAVITY_MAT = flat_material("mouth_cavity", (0.16, 0.025, 0.02), 0.8)
MOUTH_TONGUE_MAT = flat_material("mouth_tongue", (0.75, 0.22, 0.25), 0.45)
MOUTH_TEETH_MAT = flat_material("mouth_teeth", (0.92, 0.9, 0.82), 0.35)

# ---------------------------------------------------------------- the head's light
def fit_head_light():
    """Fit the head's baked colour against facing; see teddy_paint."""
    ns, cs = [], []
    for f in bm_tri.faces:
        c = f.calc_center_median()
        if c.z < -0.55 or f.calc_area() < 1e-6:
            continue
        uv = sum((l[uv_tri].uv for l in f.loops), Vector((0, 0))) / 3
        col = sample_tex(uv)
        if c.y < -0.72 and col.z > 0.04 * col.x:        # the nose
            continue
        ns.append(f.normal[:]); cs.append(col[:])
    return paint.Light(np.array(ns), np.array(cs))

LIGHT = fit_head_light()

# ---------------------------------------------------------------- keep the head, drop the bust
# The mesh is split along its UV seams, so anything that walks across it goes by
# position: vertices at the same spot are the same point.
def pos_key(co):
    return tuple(round(c, 5) for c in co)

def welded():
    """(BMVert -> point index, points) with the UV-seam duplicates merged."""
    ids, pts, vid = {}, [], {}
    for v in bm.verts:
        k = pos_key(v.co)
        if k not in ids:
            ids[k] = len(pts)
            pts.append(v.co[:])
        vid[v] = ids[k]
    return vid, np.array(pts)

def drop_bust():
    """Delete the torso and arm stumps, leaving a hole under the chin (closed by fill)."""
    doomed = []
    for f in bm.faces:
        c = f.calc_center_median()
        shoulder = c.z < -0.50 and f.normal.z > 0.15 and c.y > -0.40
        collar = c.z < -0.58 and c.y > -0.40 and f.normal.z > -0.60
        if c.z < -0.65 or shoulder or collar:
            doomed.append(f)
    bmesh.ops.delete(bm, geom=doomed, context="FACES")
    # stray scraps of neck and shoulder that the rule above left floating
    vid, pts = welded()
    root = list(range(len(pts)))
    def find(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i
    for f in bm.faces:
        ids = [find(vid[v]) for v in f.verts]
        for i in ids[1:]:
            root[find(i)] = find(ids[0])
    groups = {}
    for f in bm.faces:
        groups.setdefault(find(vid[f.verts[0]]), []).append(f)
    main = max(groups.values(), key=len)
    scraps = [f for g in groups.values() if g is not main
              and max(f.calc_center_median().z for f in g) < -0.30 for f in g]
    bmesh.ops.delete(bm, geom=scraps, context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    print(f"bust: removed {len(doomed)} faces and {len(scraps)} scraps, head keeps {len(bm.faces)}")

feature_vert = {bm.verts[i]: name for name, idxs in feature_idx.items() for i in idxs}
drop_bust()
feature_vert = {v: name for v, name in feature_vert.items() if v.is_valid}

# ---------------------------------------------------------------- close the head
def rims():
    """Outlines of the holes in the head, as {point index: next}, wound to be filled."""
    vid, pts = welded()
    half = set()
    for f in bm.faces:
        ids = [vid[v] for v in f.verts]
        half.update((ids[i - 1], ids[i]) for i in range(len(ids)))
    out = {}
    pinched = set()
    for a, b in half:
        if (b, a) not in half:
            if b in out:
                pinched.add(b)
            out[b] = a
    return vid, pts, out, pinched

def trim_rim(passes=6):
    """Cut back the ragged edge the bust leaves, until each hole has one clean outline."""
    for k in range(40):
        vid, _pts, rim, pinched = rims()
        edge = {frozenset(e) for e in rim.items()}
        ragged = []
        for f in bm.faces:
            ids = [vid[v] for v in f.verts]
            n = sum(frozenset((ids[i - 1], ids[i])) in edge for i in range(len(ids)))
            if (n >= 2 and k < passes) or (n and any(i in pinched for i in ids)):
                ragged.append(f)
        if not ragged:
            return
        bmesh.ops.delete(bm, geom=ragged, context="FACES")
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")

def fill(near, fade, bulge=0.0, rings=PANEL_RINGS):
    """Close the hole around `near` with a smooth panel, easing the surface within `fade` of it.

    Returns (points, faces); the first points are the rim, shared with the head."""
    vid, pts, rim, _ = rims()
    left, loops = dict(rim), []
    while left:
        loop = [next(iter(left))]
        while left[loop[-1]] != loop[0]:
            loop.append(left[loop[-1]])
        for i in loop:
            del left[i]
        loops.append(loop)
    loop = min(loops, key=lambda l: np.linalg.norm(pts[l].mean(0) - np.array(near)))

    n, n0 = len(loop), len(pts)
    mid = pts[loop].mean(0)
    rows, extra = [list(loop)], []
    for r in range(1, rings):
        rows.append([n0 + len(extra) + i for i in range(n)])
        extra += [mid + (pts[i] - mid) * (1 - r / rings) for i in loop]
    extra.append(mid)
    centre = n0 + len(extra) - 1
    faces = [(a[i], a[(i + 1) % n], b[(i + 1) % n], b[i]) for a, b in zip(rows, rows[1:]) for i in range(n)]
    faces += [(rows[-1][i], rows[-1][(i + 1) % n], centre) for i in range(n)]
    allp = np.vstack([pts, np.array(extra)])

    edges = teddy_body.edge_list([tuple(vid[v] for v in f.verts) for f in bm.faces] + faces)
    gap = np.min(np.linalg.norm(allp[:, None] - pts[loop][None], axis=2), axis=1)
    k = paint.smoothstep(1.0 - gap / fade)
    k[n0:] = 1.0
    new = teddy_body.relax(allp, edges, 0.5 * k[:, None], 80)
    if bulge:       # push the middle out, along y, so it is not left flat
        across = np.linalg.norm((new - new[centre])[:, [0, 2]], axis=1) / (gap[centre] + 0.10)
        new[:, 1] += bulge * np.clip(1 - across ** 2, 0, 1) ** 2 * (new[:, 1] > 0.15)
    for v in bm.verts:
        i = vid[v]
        if np.linalg.norm(new[i] - allp[i]) > 1e-6:
            v.co = Vector(new[i])
            resurfaced.add(pos_key(v.co))
    local = {i: j for j, i in enumerate(loop + list(range(n0, len(allp))))}
    panel = new[list(local)]
    resurfaced.update(pos_key(Vector(q)) for q in panel)
    print(f"head: closed a hole of {n} edges with {len(faces)} faces")
    return panel, [tuple(local[i] for i in f) for f in faces], n

resurfaced = set()      # positions whose normals have to be recomputed at the end
trim_rim()
panels = [fill(NECK_C, 0.07)]

def open_back():
    """Remove the triangle fan that closed the back of the head."""
    vid, pts = welded()
    ring = {}
    for f in bm.faces:
        ids = [vid[v] for v in f.verts]
        for i, a in enumerate(ids):
            ring.setdefault(a, set()).update((ids[i - 1], ids[(i + 1) % len(ids)]))
    hub = max((i for i in ring if np.linalg.norm(pts[i] - np.array(BACK_C)) < 0.36),
              key=lambda i: len(ring[i]))
    core = {hub} | ring[hub]
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if any(vid[v] in core for v in f.verts)], context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")

open_back()
panels.append(fill(BACK_C, 0.16, bulge=0.055))

def flatten_brows():
    """Press the source's raised brow pieces into the curve of the forehead around them."""
    vid, pts = welded()
    pts = np.array([q[:] for q in pts])
    ends = np.array([(vid[a], vid[b]) for a, b in (e.verts for e in bm.edges)])
    for side in ("L", "R"):
        mine = sorted({vid[v] for v, name in feature_vert.items() if name == f"Brow.{side}"})
        c = pts[mine].mean(0)
        gap = np.sqrt(((pts[:, None, (0, 2)] - pts[None, mine][:, :, (0, 2)]) ** 2).sum(-1).min(1))
        around = (gap > 0.004) & (gap < 0.11) & (np.abs(pts[:, 1] - c[1]) < 0.12)
        around[mine] = False
        def terms(x, z):
            x, z = np.asarray(x) - c[0], np.asarray(z) - c[2]
            return np.stack([np.ones_like(x), x, z, x * x, x * z, z * z], -1)
        w = 1.0 / (gap[around] + 0.012)         # the skin right at the edge counts most
        a = terms(pts[around, 0], pts[around, 2])
        k = np.linalg.lstsq(a * w[:, None], pts[around, 1] * w, rcond=None)[0]
        off = (pts[around, 1] - a @ k)[gap[around] < 0.04]
        want = terms(pts[mine, 0], pts[mine, 2]) @ k
        print(f"brow {side}: {len(mine)} points move up to {np.abs(want - pts[mine, 1]).max():.4f}, "
              f"skin beside them fitted within {np.abs(off).max():.4f}")
        level = dict(zip(mine, want))
        ring = set(mine) | {a for a, b in ends if b in level} | {b for a, b in ends if a in level}
        for v in bm.verts:
            if vid[v] in level:
                v.co.y = level[vid[v]]
            if vid[v] in ring:
                resurfaced.add(pos_key(v.co))

flatten_brows()
panel_pts = np.vstack([p for p, _f, _n in panels])
panel_faces, _at = [], 0
for _p, _f, _n in panels:
    panel_faces += [tuple(i + _at for i in f) for f in _f]
    _at += len(_p)

def smooth_normals(faces_pts):
    """{position: normal} averaged over every face touching it, whatever the UV seams do."""
    acc = {}
    for ps in faces_pts:
        nrm = sum(((ps[i - 1] - ps[0]).cross(ps[i] - ps[0]) for i in range(2, len(ps))), Vector())
        for q in ps:
            k = pos_key(q)
            acc[k] = acc.get(k, Vector()) + nrm
    return {k: v.normalized() for k, v in acc.items()}

head_normals = smooth_normals([[v.co for v in f.verts] for f in bm.faces]
                              + [[Vector(panel_pts[i]) for i in f] for f in panel_faces])

def corner_texel(pts, uvs, size):
    """Edge length in space of one texel, over one triangle."""
    a3 = (Vector(pts[1]) - Vector(pts[0])).cross(Vector(pts[2]) - Vector(pts[0])).length
    (ax, ay), (bx, by), (cx, cy) = uvs
    a2 = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay))
    return min(math.sqrt(a3 / max(a2, 1e-12)) / size, 0.02)

brow_arcs = {}          # side -> (x, z) of the painted brow, for build_brow

def paint_over_brows(colours, p, n):
    """Carry the forehead's colour across the brows, noting where they were.

    The source cuts the brows out of the head, so moving them opened a slot into it
    that looked like a second pair. They become plain skin, and build_brow lays new
    ones on top that can move freely."""
    dark = paint.tone(colours) < 0.12
    for side, (x0, x1, z1, z0) in EYE.items():
        xc, zc = (x0 + x1) / 2, (z0 + z1) / 2
        near = np.nonzero((np.abs(p[:, 0] - xc) < 0.20) & (p[:, 2] > zc) & (p[:, 2] < z1 + 0.20)
                          & (p[:, 1] < -0.18) & (n[:, 1] < 0))[0]
        q = p[near][:, (0, 2)]
        eye = np.hypot((q[:, 0] - xc) / ((x1 - x0) / 2), (q[:, 1] - zc) / ((z1 - z0) / 2))
        arc = q[dark[near] & (eye > 1.1)]
        brow_arcs[side] = arc
        arc = arc[::max(1, len(arc) // 500)]
        gap = np.concatenate([np.sqrt(((part[:, None] - arc[None]) ** 2).sum(-1).min(1))
                              for part in np.array_split(q, max(1, len(q) // 4000))])
        ring = np.nonzero((gap > 0.036) & (gap < 0.065) & (eye > 1.2))[0]
        ring = ring[::max(1, len(ring) // 300)]
        under = np.nonzero((gap < 0.034) & (eye > 1.0))[0]
        w = 1.0 / (((q[under][:, None] - q[ring][None]) ** 2).sum(-1) + 1e-4)
        skin = (w @ colours[near[ring]]) / w.sum(1, keepdims=True)
        k = (1 - paint.smoothstep((gap[under] - 0.022) / 0.012)) * paint.smoothstep((eye[under] - 1.0) / 0.12)
        colours[near[under]] += k[:, None] * (skin - colours[near[under]])

def paint_head():
    """Repair the back of the head, then grow fur over all of it but the face's features.

    Returns the repaired colours without fur, which the panels are matched to."""
    size = TEX_SIZE
    uv, at = [], []
    for f in bm.faces:
        ls = list(f.loops)
        for i in range(2, len(ls)):
            tri = (ls[0], ls[i - 1], ls[i])
            uv.append([l[uv_layer].uv[:] for l in tri])
            t = corner_texel([l.vert.co for l in tri], uv[-1], size)
            at.append([(*l.vert.co, *head_normals[pos_key(l.vert.co)], t) for l in tri])
    idx, val = paint.rasterise(np.array(uv), np.array(at), size)
    p, n = val[:, :3], val[:, 3:6]
    n = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    tex_img.scale(size, size)
    px = np.empty(size * size * 4, dtype=np.float32)
    tex_img.pixels.foreach_get(px)
    img = paint.srgb_to_linear(px.reshape(size, size, 4)[..., :3])
    flat = img.reshape(-1, 3)
    m = paint.smoothstep((n[:, 1] - 0.05) / 0.45) * paint.smoothstep((p[:, 1] - 0.10) / 0.14)
    flat[idx] += m[:, None] * (LIGHT.fur(n, 0.25) - flat[idx])
    c = flat[idx]
    paint_over_brows(c, p, n)
    flat[idx] = c
    plain = img.copy()

    # Bare: the nose (the only part with blue in it), the eyes (the only black),
    # and the inside of the mouth. Fur shortens towards the nose.
    c = flat[idx]
    nose = paint.smoothstep((c[:, 2] / np.maximum(c[:, 0], 1e-3) - 0.03) / 0.05) * (p[:, 1] < -0.68)
    eyes = np.zeros(len(p))
    for x0, x1, z1, z0 in EYE.values():
        r = np.hypot((p[:, 0] - (x0 + x1) / 2) / ((x1 - x0) / 2), (p[:, 2] - (z0 + z1) / 2) / ((z1 - z0) / 2))
        eyes = np.maximum(eyes, paint.smoothstep((1.12 - r) / 0.22) * (n[:, 1] < 0))
    lips = paint.smoothstep((0.075 - np.linalg.norm(p - np.array(MOUTH_C), axis=1)) / 0.04)
    grow = (1 - nose) * (1 - eyes) * (1 - lips)
    grow *= 0.35 + 0.65 * paint.smoothstep((np.linalg.norm(p - fur.NOSE, axis=1) - 0.16) / 0.30)
    h = fur.strands(p, n, fur.head_flow(p))
    flat[idx] = fur.tint(c, h, grow)

    covered = np.zeros(size * size, dtype=bool); covered[idx] = True
    relief = np.zeros(size * size, dtype=np.float32); relief[idx] = h * grow * fur.RELIEF
    texel = np.full(size * size, 0.01, dtype=np.float32); texel[idx] = val[:, 6]
    shape = (size, size)
    covered, texel = covered.reshape(shape), texel.reshape(shape)
    bled = paint.spread(np.dstack([img, relief.reshape(shape)]), covered, 5)
    near = covered.copy()
    for _ in range(5):
        near |= np.roll(near, 1, 0) | np.roll(near, -1, 0) | np.roll(near, 1, 1) | np.roll(near, -1, 1)
    img[near] = bled[..., :3][near]
    pack_jpeg(tex_img, img)
    head_relief.image = relief_image("semprini_head_relief", bled[..., 3], covered, texel)
    print(f"head: fur over {covered.mean() * 100:.0f}% of {size}")
    return plain

def pack_jpeg(image, linear, quality=92, data=False):
    """Fill `image` with these pixels and pack it as a JPEG, a fraction of a PNG's size."""
    h, w = linear.shape[:2]
    px = np.ones((h, w, 4), dtype=np.float32)
    px[..., :3] = linear if data else paint.linear_to_srgb(linear)
    image.pixels.foreach_set(px.ravel())
    image.update()
    with tempfile.TemporaryDirectory() as tmp_dir:
        jpg = os.path.join(tmp_dir, image.name.replace(".", "_") + ".jpg")
        image.file_format = "JPEG"
        image.save(filepath=jpg, quality=quality)
        with open(jpg, "rb") as f:
            blob = f.read()
    image.pack(data=blob, data_len=len(blob))

def relief_image(name, height, covered, texel):
    im = bpy.data.images.new(name, height.shape[1], height.shape[0])
    im.colorspace_settings.name = "Non-Color"
    pack_jpeg(im, fur.normal_map(height, covered, texel), data=True)
    return im

assert W == H, "the head texture is expected to be square"
head_tex = paint_head()

def panel_colours():
    """Carry the fur colour at each panel's rim smoothly across it."""
    seen = {}
    for f in bm.faces:
        for l in f.loops:
            k = pos_key(l.vert.co)
            if k in resurfaced:
                u, v = l[uv_layer].uv
                seen.setdefault(k, []).append(head_tex[int(v * TEX_SIZE) % TEX_SIZE, int(u * TEX_SIZE) % TEX_SIZE])
    out = []
    for pts, faces, n in panels:
        rim = np.array([np.mean(seen[pos_key(Vector(q))], axis=0) for q in pts[:n]])
        for _ in range(6):
            rim = (np.roll(rim, 1, 0) + 2 * rim + np.roll(rim, -1, 0)) / 4
        c = np.vstack([rim, np.tile(rim.mean(0), (len(pts) - n, 1))])
        k = np.ones((len(pts), 1)); k[:n] = 0
        out.append(teddy_body.relax(c, teddy_body.edge_list(faces), k, 300))
    return np.vstack(out)

panel_cols = panel_colours()

# ---------------------------------------------------------------- the body
def hips_weight(z):
    """Torso -> Hips handover, so the breathing torso does not stretch the legs."""
    return smoothstep((Z_CUT - 0.02 - z) / 0.30)

joints = {side: {k: Vector(v) for k, v in j.items()} for side, j in JOINTS.items()}
for j in joints.values():
    j["fdir"] = (j["tip"] - j["wrist"]).normalized()

teddy = teddy_body.Teddy(BODY_C, joints)
sculpt_pts, body_faces = teddy.mesh()
body_weights = teddy.weights(sculpt_pts, hips_weight)
body_pts = teddy.to_rest(sculpt_pts, body_faces, body_weights)

def occlusion(points, normals, rays=40, reach=0.75):
    """Share of the sky each body point sees, arms lifted, with the head in place."""
    verts = [v.co for v in bm.verts]
    polys = [[v.index for v in f.verts] for f in bm.faces]
    n0 = len(verts)
    verts += [Vector(p) for p in panel_pts]
    polys += [[i + n0 for i in f] for f in panel_faces]
    n0 = len(verts)
    tree = BVHTree.FromPolygons(verts + [Vector(p) for p in points],
                                polys + [[i + n0 for i in f] for f in body_faces])
    k = np.arange(rays) + 0.5
    r, a = np.sqrt(k / rays), k * math.pi * (3 - math.sqrt(5))
    dirs = np.stack([r * np.cos(a), r * np.sin(a), np.sqrt(1 - r * r)], 1)      # cosine weighted
    up = np.where(np.abs(normals[:, 2:3]) < 0.9, [[0.0, 0, 1]], [[1.0, 0, 0]])
    t = np.cross(up, normals)
    t /= np.linalg.norm(t, axis=1, keepdims=True)
    frames = np.stack([t, np.cross(normals, t), normals], 1)
    world = np.einsum("rk,nkj->nrj", dirs, frames)
    starts = points + 0.006 * normals
    ao = np.empty(len(points))
    cast = tree.ray_cast
    for i in range(len(points)):
        s, lost = Vector(starts[i]), 0.0
        for d in world[i].tolist():
            dist = cast(s, d, reach)[3]
            if dist is not None:
                lost += 1.0 - dist / reach
        ao[i] = 1.0 - lost / rays
    return teddy_body.relax(ao[:, None], teddy_body.edge_list(body_faces), 0.5, 6)[:, 0]

bm.verts.index_update()
sculpt_nrm = teddy.gradient(sculpt_pts)
body_ao = occlusion(sculpt_pts, sculpt_nrm) * teddy.creases(sculpt_pts, sculpt_nrm)
# He waves, and the shade baked into an armpit comes out with the arm: keep it light.
for _side in ("L", "R"):
    _s = np.array(joints[_side]["shoulder"])
    _low = np.nonzero((np.linalg.norm(sculpt_pts - _s, axis=1) < 0.42) & (sculpt_pts[:, 2] < _s[2] - 0.08))[0]
    _low = _low[np.argsort(body_ao[_low])[:60]]
    pit = sculpt_pts[_low].mean(0)
    print(f"armpit {_side}: {pit.round(3)} occlusion {body_ao[_low].mean():.2f}")
    near_pit = 1 - paint.smoothstep((np.linalg.norm(sculpt_pts - pit, axis=1) - 0.14) / 0.22)
    body_ao = body_ao + near_pit * np.maximum(0.0, PIT_AO - body_ao)
print(f"body: occlusion {body_ao.min():.2f}..{body_ao.max():.2f}")

def unwrap(points, faces):
    """Smart-project a mesh below LID_BAND; returns per-face UVs and vertex normals."""
    tmp = bpy.data.meshes.new("unwrap_tmp")
    tmp.from_pydata([tuple(p) for p in points], [], faces)
    ob = bpy.data.objects.new("unwrap_tmp", tmp)
    scene.collection.objects.link(ob)
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    # A wide angle limit gives fewer, larger islands, but lets one that wraps a limb
    # fold over itself, and then two bits of fur share their paint: tighten until not.
    pts = np.asarray(points)
    tris = [(f.loop_start, f.loop_start + i - 1, f.loop_start + i) for f in tmp.polygons
            for i in range(2, f.loop_total)]
    where = pts[np.array([l.vertex_index for l in tmp.loops])[np.array(tris)]]
    for limit in (34, 28, 22):
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(limit), island_margin=0.004)
        bpy.ops.object.mode_set(mode="OBJECT")
        uv = np.empty(len(tmp.loops) * 2)
        tmp.uv_layers.active.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2) * (1.0, LID_BAND)
        shared = paint.overlap(uv[np.array(tris)], where)
        print(f"unwrap: at {limit} degrees {shared * 100:.2f}% of the texture is shared")
        if shared < 0.0005:
            break
    else:
        raise RuntimeError("no unwrap without overlaps")
    nrm = np.empty(len(tmp.vertices) * 3)
    tmp.vertices.foreach_get("normal", nrm)
    per_face = [uv[f.loop_start:f.loop_start + f.loop_total] for f in tmp.polygons]
    bpy.data.objects.remove(ob)
    bpy.data.meshes.remove(tmp)
    return per_face, nrm.reshape(-1, 3)

# One unwrap for everything generated: the body, then the panels that close the head.
nb = len(body_pts)
gen_pts = np.vstack([body_pts, panel_pts])
gen_faces = [tuple(f) for f in body_faces] + [tuple(i + nb for i in f) for f in panel_faces]
gen_uv, gen_nrm = unwrap(gen_pts, gen_faces)
gen_nrm[nb:] = [head_normals[pos_key(Vector(p))][:] for p in panel_pts]

def paint_generated():
    """Colour, fur height and texel size over the whole generated texture."""
    lie = np.vstack([fur.body_flow(teddy, sculpt_pts, body_weights), fur.head_flow(panel_pts)])
    at = np.hstack([np.vstack([sculpt_pts, panel_pts]), gen_nrm,
                    np.concatenate([body_ao, np.ones(len(panel_pts))])[:, None],
                    (np.arange(len(gen_pts)) >= nb)[:, None],
                    np.vstack([np.zeros((nb, 3)), panel_cols]),
                    np.vstack([sculpt_nrm, gen_nrm[nb:]]), lie])
    uv, corner, size = [], [], []
    for f, fuv in zip(gen_faces, gen_uv):
        for i in range(2, len(f)):
            uv.append((fuv[0], fuv[i - 1], fuv[i]))
            corner.append((f[0], f[i - 1], f[i]))
            size.append(corner_texel([gen_pts[j] for j in corner[-1]], uv[-1], TEX_SIZE))
    per_corner = np.dstack([at[np.array(corner)], np.repeat(np.array(size)[:, None], 3, 1)])
    idx, val = paint.rasterise(np.array(uv), per_corner, TEX_SIZE)
    unit = lambda v: v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
    p, n, ao, panel = val[:, :3], unit(val[:, 3:6]), val[:, 6], val[:, 7] > 0.5
    col, grow = paint.paint_body(teddy, LIGHT, np.array(PAD_COLOUR), p, n, ao)
    col[panel], grow[panel] = np.clip(val[panel, 8:11], 0, 1), 1.0
    h = fur.strands(p, unit(val[:, 11:14]), val[:, 14:17])
    n_tex = TEX_SIZE * TEX_SIZE
    img, done = np.zeros((n_tex, 4), dtype=np.float32), np.zeros(n_tex, dtype=bool)
    texel = np.full(n_tex, 0.01, dtype=np.float32)
    img[idx, :3], img[idx, 3], done[idx], texel[idx] = fur.tint(col, h, grow), h * grow * fur.RELIEF, True, val[:, 17]
    print(f"body texture: {done.mean() * 100:.0f}% of {TEX_SIZE} used")
    shape = (TEX_SIZE, TEX_SIZE)
    done = done.reshape(shape)
    img = paint.spread(img.reshape(*shape, 4), done, max(4, TEX_SIZE // 170))
    return img[..., :3], relief_image("semprini_arms_relief", img[..., 3], done, texel.reshape(shape))

body_tex, body_relief.image = paint_generated()

def add_generated():
    """Put the body and the head's panels into the avatar mesh."""
    names = list(body_weights)
    w = np.array([body_weights[k] for k in names]).T
    vs = []
    for i, p in enumerate(gen_pts):
        v = bm.verts.new(p)
        new_vert_weights[v] = ({names[j]: float(w[i, j]) for j in np.nonzero(w[i] > 1e-3)[0]}
                               if i < nb else {"Head": 1.0})
        vs.append(v)
    for f, fuv in zip(gen_faces, gen_uv):
        bf = bm.faces.new([vs[i] for i in f])
        bf.material_index = ARM_MAT_INDEX
        bf.smooth = True
        for l, c in zip(bf.loops, fuv):
            l[uv_layer].uv = c

add_generated()

def conformal_patch(xc, zc, half_w, half_h, nx, nz, inset, weights, uv_of, y_clamp=0.05, mat_index=None):
    """Elliptical grid of verts projected onto the surface from the front (-y) and
    pushed forward by `inset`. Hits are clamped to within y_clamp of the centre
    hit so rays that miss the feature's shell don't drag verts onto the body."""
    if mat_index is None:
        mat_index = ARM_MAT_INDEX
    c_hit = bvh.ray_cast(Vector((xc, -2.0, zc)), Vector((0, 1, 0)), 3.0)[0]
    y_c = c_hit.y if c_hit is not None else -0.30
    grid = []
    for j in range(nz):
        u = math.cos(math.pi * (j + 0.5) / nz)   # 1 = top .. -1 = bottom, clustered at the ends
        t = (1 - u) / 2
        zz = zc + half_h * u
        hw = half_w * math.sqrt(max(0.0, 1 - u * u))
        row = []
        for i in range(nx):
            s = i / (nx - 1)
            xx = xc + hw * (2 * s - 1)
            loc, _n, _f, _d = bvh.ray_cast(Vector((xx, -2.0, zz)), Vector((0, 1, 0)), 3.0)
            yy = loc.y if loc is not None else y_c
            yy = max(y_c - y_clamp, min(y_c + y_clamp, yy)) - inset
            v = bm.verts.new(Vector((xx, yy, zz)))
            new_vert_weights[v] = weights
            row.append((v, s, t))
        grid.append(row)
    for j in range(nz - 1):
        for i in range(nx - 1):
            quad = (grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i])
            try:
                f = bm.faces.new(tuple(q[0] for q in quad))
            except ValueError:
                continue
            f.material_index = mat_index
            f.smooth = True
            for l, (_v, s, t) in zip(f.loops, quad):
                l[uv_layer].uv = uv_of(s, t)
    return grid, y_c - inset

# ---------------------------------------------------------------- eyelid patches
# The eyes are painted on the dome, so blinking needs geometry: a conformal
# "sticker" over each eye, weighted to a Lid bone that points down the eye.
# JS keeps the bone's scale.y tiny (lid retracted under the brow) and raises
# it towards 1 to blink; the patch is modelled fully closed.
lid_bones = {}
LASH = np.array([0.035, 0.014, 0.006])

def build_lid(side):
    x0, x1, z_top, z_bot = EYE[side]
    xc, zc = (x0 + x1) / 2, (z_top + z_bot) / 2
    # The lid has to pass for the fur it covers, and that runs from bright to amber
    # across the eye, so blend it from a ring of samples all the way round.
    ring, tones = [], []
    for i in range(32):
        a = 2 * math.pi * i / 32
        for grow in (1.30, 1.45):
            q = Vector((xc + math.cos(a) * (x1 - x0) / 2 * grow, 0, zc + math.sin(a) * (z_top - z_bot) / 2 * grow))
            loc, _n, fidx, _d = bvh.ray_cast(Vector((q.x, -2.0, q.z)), Vector((0, 1, 0)), 3.0)
            if loc is not None:
                ring.append((q.x, q.z)); tones.append(colour_at_hit(loc, fidx)[:])
    ring, tones = np.array(ring), np.array(tones)
    fair = tones[:, 0] > 0.6 * np.median(tones[:, 0])       # not the brow
    ring, tones = ring[fair], tones[fair]
    u0, u1 = LID_CELL[side]
    v0, v1 = LID_BAND + 0.012, 0.988
    cols = np.arange(int((u0 - 0.01) * TEX_SIZE), int((u1 + 0.01) * TEX_SIZE))
    rows = np.arange(int((v0 - 0.006) * TEX_SIZE), TEX_SIZE)
    s_, t_ = np.meshgrid(((cols + 0.5) / TEX_SIZE - u0) / (u1 - u0), (v1 - (rows + 0.5) / TEX_SIZE) / (v1 - v0))
    s_, t_ = np.clip(s_, 0, 1), np.clip(t_, 0, 1)
    hw, hh = (x1 - x0) / 2 * 1.08, (z_top - z_bot) / 2 * 1.06
    dz = hh * np.cos(math.pi * t_)       # texels crowd towards the rims, as the lash line needs
    dx = hw * np.sqrt(np.clip(1 - (dz / hh) ** 2, 0, 1)) * (2 * s_ - 1)
    w = 1.0 / (np.hypot(xc + dx[..., None] - ring[:, 0], zc + dz[..., None] - ring[:, 1]) ** 2 + 1e-4)
    lid = (w[..., None] * tones).sum(2) / w.sum(2)[..., None]
    where = np.stack([xc + dx, np.full_like(dx, -0.30), zc + dz], -1).reshape(-1, 3)
    h = fur.strands(where, np.tile([0.0, -1.0, 0.0], (len(where), 1)), fur.head_flow(where))
    lid = fur.tint(lid.reshape(-1, 3), h, np.ones(len(h))).reshape(lid.shape)
    # A lash line round the lower edge, so a shut eye still reads as an eye.
    edge = np.hypot(dx / hw, dz / hh)
    lash = (paint.smoothstep((edge - 0.86) / 0.05) * paint.smoothstep((-dz / hh - 0.30) / 0.25))[..., None]
    body_tex[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1] = lid + lash * (LASH - lid)
    conformal_patch(xc, zc, hw, hh, LID_NX, LID_NZ, LID_INSET, {f"Lid.{side}": 1.0},
                    lambda s, t: (u0 + (u1 - u0) * s, v1 - (v1 - v0) * math.acos(1 - 2 * t) / math.pi), y_clamp=0.08)
    # The bone lies along the slope of the eye, so a half-shut lid slides down the face.
    # Pointing straight down it kept the depth of a shut one, and stood out like a shelf.
    ends = [bvh.ray_cast(Vector((xc, -2.0, z)), Vector((0, 1, 0)), 3.0)[0] for z in (z_top, z_bot)]
    lid_bones[side] = tuple(e - Vector((0, LID_INSET, 0)) for e in ends)

build_lid("L")
build_lid("R")

# ---------------------------------------------------------------- brows
forehead = BVHTree.FromBMesh(bm)        # as it is now: `bvh` still has the old brows on it

def build_brow(side, ns=17, nt=5):
    """A tapered stroke over the forehead, along the line of the brow that was painted there."""
    q = brow_arcs[side]
    t = (q[:, 0] - q[:, 0].min()) / np.ptp(q[:, 0])
    line = np.polyfit(t, q[:, 1], 2)
    half = 0.5 * np.median([np.ptp(q[np.abs(t - m) < 0.04, 1]) for m in np.linspace(0.25, 0.75, 9)])
    half = max(1.1 * half, 0.013)
    slope = np.polyder(line)
    v = LID_BAND + 0.024
    grid = []
    for i in range(ns):
        a = 0.5 - 0.5 * math.cos(math.pi * i / (ns - 1))         # closer together at the ends
        x, z = q[:, 0].min() + a * np.ptp(q[:, 0]), np.polyval(line, a)
        nx, nz = -np.polyval(slope, a) / np.ptp(q[:, 0]), 1.0
        l = math.hypot(nx, nz)
        wide = half * max(0.0, 1 - abs(2 * a - 1) ** 3.2) ** 0.5 * 0.96
        row = []
        for k in range(nt):
            b = 2 * k / (nt - 1) - 1
            xx, zz = x + nx / l * wide * b, z + nz / l * wide * b
            y = forehead.ray_cast(Vector((xx, -2.0, zz)), Vector((0, 1, 0)), 3.0)[0].y
            w = bm.verts.new(Vector((xx, y - BROW_INSET - 0.007 * (1 - b * b), zz)))
            new_vert_weights[w] = {f"Brow.{side}": 1.0}
            row.append((w, i / (ns - 1), k / (nt - 1)))
        grid.append(row)
    for i in range(ns - 1):
        for k in range(nt - 1):
            quad = (grid[i][k], grid[i + 1][k], grid[i + 1][k + 1], grid[i][k + 1])
            f = bm.faces.new([c[0] for c in quad])
            f.material_index, f.smooth = ARM_MAT_INDEX, True
            for l, (_w, s, t_) in zip(f.loops, quad):
                l[uv_layer].uv = (BROW_CELL[0] + (BROW_CELL[1] - BROW_CELL[0]) * (0.3 + 0.4 * s), v + 0.004 * t_)
    print(f"brow {side}: {np.ptp(q[:, 0]):.3f} long, {2 * half:.3f} thick")

body_tex[int((LID_BAND + 0.010) * TEX_SIZE):, int(BROW_CELL[0] * TEX_SIZE):int(BROW_CELL[1] * TEX_SIZE)] = (0.010, 0.007, 0.006)
build_brow("L")
build_brow("R")

# ---------------------------------------------------------------- mouth
# The mouth is a stencil portal (set up in avatar.js): the *mask* is a flat
# ellipse on the lip line, scaled open by the Mouth bone; wherever the mask is
# visible the JS draws the *cavity* (a dark bowl recessed into the head), the
# tongue and the teeth instead of the muzzle. Those interior parts ride with the
# Head and are modelled at full-open size.
mouth_zc = MOUTH_C.z - MOUTH_H + 0.01

mouth_grid, mouth_y = conformal_patch(
    MOUTH_C.x, mouth_zc, MOUTH_W, MOUTH_H, MOUTH_NX, MOUTH_NZ, MOUTH_INSET,
    {"Mouth": 1.0}, lambda s, t: (0.5, 0.5), y_clamp=0.04, mat_index=MOUTH_MASK_MAT)
mouth_bone = (Vector((MOUTH_C.x, mouth_y, mouth_zc + MOUTH_H)),
              Vector((MOUTH_C.x, mouth_y, mouth_zc - MOUTH_H)))

def tuck(p):
    """Push a mouth-interior point back (never sideways) until the muzzle covers it.

    The muzzle curves away under the lip, which left the bottom of the bowl hanging out
    of the chin. The site draws the interior through a stencil, so depth is free there."""
    hit = bvh.ray_cast(Vector((p.x, -2.0, max(p.z, -0.622))), Vector((0, 1, 0)), 3.0)[0]
    back = min(max(0.0, hit.y - mouth_y), 0.15) if hit is not None else 0.0
    q = Vector((p.x, p.y + back + 0.01, p.z))
    chin = bvh.ray_cast(Vector((q.x, q.y, -0.68)), Vector((0, 0, 1)), 0.2)[0]
    if chin is not None:
        q.z = max(q.z, chin.z + 0.004)
    return q

def add_solid(verts_faces, mat_index, weights):
    vs = [bm.verts.new(tuck(p)) for p in verts_faces[0]]
    for v in vs:
        new_vert_weights[v] = weights
    for idx in verts_faces[1]:
        try:
            f = bm.faces.new([vs[i] for i in idx])
        except ValueError:
            continue
        f.material_index = mat_index
        f.smooth = True
        for l in f.loops:
            l[uv_layer].uv = (0.5, 0.5)
    return vs

def ellipsoid(centre, rx, ry, rz, nu=16, nv=8, half=False):
    """UV ellipsoid around `centre`; half=True keeps only the +y half (a bowl
    opening towards -y, i.e. towards the camera) with its rim in the y=0 plane."""
    pts, faces = [], []
    rows = []
    for j in range(nv + 1):
        phi = math.pi * j / nv
        if half:
            phi = math.pi / 2 * j / nv        # equator (rim) .. pole (back wall)
        row = []
        for i in range(nu):
            th = 2 * math.pi * i / nu
            p = Vector((math.sin(phi) * math.cos(th) * rx, math.cos(phi) * ry, math.sin(phi) * math.sin(th) * rz))
            if half:
                p = Vector((math.cos(phi) * math.cos(th) * rx, math.sin(phi) * ry, math.cos(phi) * math.sin(th) * rz))
            pts.append(centre + p)
            row.append(len(pts) - 1)
        rows.append(row)
    for j in range(nv):
        for i in range(nu):
            a, b = rows[j][i], rows[j][(i + 1) % nu]
            c, d = rows[j + 1][(i + 1) % nu], rows[j + 1][i]
            faces.append((a, b, c, d))
    return pts, faces

# cavity: bowl behind the lip, rim just behind the mask, depth into the head (+y)
MOUTH_DEPTH = 0.11
cav_c = Vector((MOUTH_C.x, mouth_y + MOUTH_INSET + 0.002, mouth_zc))
add_solid(ellipsoid(cav_c, MOUTH_W * 1.15, MOUTH_DEPTH, MOUTH_H * 1.25, 18, 8, half=True),
          MOUTH_CAVITY_MAT, {"Head": 1.0})

# tongue: flattened ellipsoid resting on the cavity floor, tip a little forward
tongue_c = Vector((MOUTH_C.x, cav_c.y + MOUTH_DEPTH * 0.45, mouth_zc - MOUTH_H * 0.55))
tongue = ellipsoid(tongue_c, MOUTH_W * 0.62, MOUTH_DEPTH * 0.42, MOUTH_H * 0.42, 14, 7)
add_solid(tongue, MOUTH_TONGUE_MAT, {"Head": 1.0})

# teeth: small blocks hanging from the upper rim, just inside the cavity
tooth_w, tooth_h, tooth_d = MOUTH_W * 0.28, MOUTH_H * 0.42, 0.02
for k in (-1.55, -0.5, 0.5, 1.55):
    cx = MOUTH_C.x + k * tooth_w * 1.05
    x0, x1 = cx - tooth_w / 2, cx + tooth_w / 2
    y0, y1 = cav_c.y + 0.004, cav_c.y + 0.004 + tooth_d
    # start below the closed-mouth sliver (mask scale.y 0.05) so a shut mouth is just a dark line
    z1 = mouth_zc + MOUTH_H * 0.98 - 2 * MOUTH_H * 0.09
    z0 = z1 - tooth_h
    box = ([Vector((x0, y0, z0)), Vector((x1, y0, z0)), Vector((x1, y1, z0)), Vector((x0, y1, z0)),
            Vector((x0, y0, z1)), Vector((x1, y0, z1)), Vector((x1, y1, z1)), Vector((x0, y1, z1))],
           [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)])
    add_solid(box, MOUTH_TEETH_MAT, {"Head": 1.0})

bm.verts.index_update()
bmesh.ops.recalc_face_normals(bm, faces=[f for f in bm.faces if f.material_index >= ARM_MAT_INDEX])
bm.to_mesh(me)
me.update()

arm_img = bpy.data.images.new("semprini_arms", TEX_SIZE, TEX_SIZE)
pack_jpeg(arm_img, body_tex)
texn.image = arm_img

# Where the head was resurfaced, shade across the UV seams and the panels' edges.
loop_normals = np.empty(len(me.loops) * 3, dtype=np.float32)
me.corner_normals.foreach_get("vector", loop_normals)
loop_normals = loop_normals.reshape(-1, 3)
for l in me.loops:
    k = pos_key(me.vertices[l.vertex_index].co)
    if k in resurfaced:
        loop_normals[l.index] = head_normals[k]
me.normals_split_custom_set(loop_normals)

# ---------------------------------------------------------------- vertex groups (weights)
bone_names = ["Hips", "Torso", "Head", "UpperArm.L", "ForeArm.L", "Hand.L", "UpperArm.R", "ForeArm.R", "Hand.R",
              "Thigh.L", "Shin.L", "Foot.L", "Thigh.R", "Shin.R", "Foot.R",
              "Ear.L", "Ear.R", "Brow.L", "Brow.R", "Lid.L", "Lid.R", "Mouth"]
vgs = {n: mesh_ob.vertex_groups.new(name=n) for n in bone_names}

feature_of = {v.index: name for v, name in feature_vert.items()}
new_idx_weights = {v.index: w for v, w in new_vert_weights.items()}
for v in me.vertices:
    i = v.index
    if i in new_idx_weights:
        for n, w in new_idx_weights[i].items():
            if w > 1e-4:
                vgs[n].add([i], w, "REPLACE")
        continue
    p = v.co
    # What is left of the source mesh is all head: ears by position, the rest rigid.
    w_l, w_r = ear_weight(p)
    w_ear = max(w_l, w_r)
    if w_ear > 1e-3:
        vgs["Ear.L" if w_l >= w_r else "Ear.R"].add([i], w_ear, "REPLACE")
    if 1 - w_ear > 1e-3:
        vgs["Head"].add([i], 1 - w_ear, "REPLACE")

bm.free(); bm_tri.free()

# ---------------------------------------------------------------- armature
arm_data = bpy.data.armatures.new("SempriniRig")
rig = bpy.data.objects.new("SempriniRig", arm_data)
scene.collection.objects.link(rig)
bpy.ops.object.select_all(action="DESELECT")
rig.select_set(True)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode="EDIT")

eb = arm_data.edit_bones
def bone(name, head, tail, parent=None, connect=False, deform=True):
    b = eb.new(name)
    b.head, b.tail = head, tail
    b.use_deform = deform
    if parent:
        b.parent = eb[parent]
        b.use_connect = connect
    return b

TORSO_BASE = Vector((-0.1, -0.15, Z_CUT))
NECK = Vector((-0.05, -0.15, Z_NECK + 0.04))
# Hips is the root and points straight up, so its local axes line up with the
# world ones and avatar.js can keep nudging Torso along y to breathe. Legs hang
# off Hips rather than Torso, so that breathing does not stretch them.
HIPS_BASE = Vector((BODY_C.x, BODY_C.y, HIPS_Z))
bone("Hips", HIPS_BASE, HIPS_BASE + Vector((0, 0, 0.32)))
bone("Torso", TORSO_BASE, NECK, "Hips")
bone("Head", NECK, NECK + Vector((0, 0, 0.9)), "Torso", connect=True)
for side in ("L", "R"):
    s = 1.0 if side == "L" else -1.0
    hx = BODY_C.x + s * LEG_X
    hip = Vector((hx, BODY_C.y, LEG_TOP_Z - 0.06))
    knee = Vector((hx + s * LEG_SPLAY * 0.5, BODY_C.y - 0.02, LEG_TOP_Z - 0.40))
    ankle = Vector((hx + s * LEG_SPLAY, BODY_C.y - 0.04, LEG_BOT_Z + 0.10))
    bone(f"Thigh.{side}", hip, knee, "Hips")
    bone(f"Shin.{side}", knee, ankle, f"Thigh.{side}", connect=True)
    bone(f"Foot.{side}", ankle, ankle + Vector((0, -0.17, -0.09)), f"Shin.{side}", connect=True)
for side in ("L", "R"):
    j = joints[side]
    bone(f"UpperArm.{side}", j["shoulder"], j["elbow"], "Torso")
    bone(f"ForeArm.{side}", j["elbow"], j["wrist"], f"UpperArm.{side}", connect=True)
    bone(f"Hand.{side}", j["wrist"], j["tip"], f"ForeArm.{side}", connect=True)
    # IK control: sits at the wrist, parented to the torso so it follows the body
    bone(f"IK_Hand.{side}", j["wrist"], j["wrist"] + Vector((0, 0, -0.12)), "Torso", deform=False)
look = Vector((-0.05, -1.6, -0.2))
bone("LookTarget", look, look + Vector((0, 0, 0.12)), "Torso", deform=False)

# Face bones, all children of Head. Brow and Mouth bones point straight down
# (-Z) so their glTF local axes line up with world axes for simple JS control:
# scale.y = along the bone, position offsets in Head space.
bone("Ear.R", EAR_R_PIVOT, EAR_R_TIP, "Head")
bone("Ear.L", EAR_L_PIVOT, EAR_L_TIP, "Head")
for side in ("L", "R"):
    h, t = lid_bones[side]
    bone(f"Lid.{side}", h, t, "Head")
brow_c = {"R": Vector((-0.28, -0.30, 0.49)), "L": Vector((0.13, -0.29, 0.42))}
for side in ("L", "R"):
    c = brow_c[side]
    bone(f"Brow.{side}", c, c + Vector((0, 0, -0.1)), "Head")
bone("Mouth", mouth_bone[0], mouth_bone[1], "Head")

bpy.ops.object.mode_set(mode="POSE")
pb = rig.pose.bones
for side in ("L", "R"):
    c = pb[f"ForeArm.{side}"].constraints.new("IK")
    c.target = rig
    c.subtarget = f"IK_Hand.{side}"
    c.chain_count = 2
    c.use_stretch = False
    c.iterations = 50
    pb[f"ForeArm.{side}"].lock_ik_x = False
    pb[f"ForeArm.{side}"].use_ik_limit_x = True
    pb[f"ForeArm.{side}"].ik_min_x = math.radians(-150)
    pb[f"ForeArm.{side}"].ik_max_x = math.radians(5)
    pb[f"ForeArm.{side}"].lock_ik_y = True
    pb[f"ForeArm.{side}"].lock_ik_z = True

# Head: damped-track towards LookTarget along whichever local axis points forward (-Y world)
head_mat = rig.matrix_world @ pb["Head"].matrix
forward = Vector((0, -1, 0))
best = max(("X", "Y", "Z", "-X", "-Y", "-Z"),
           key=lambda ax: (-1 if ax.startswith("-") else 1) * (head_mat.to_3x3() @ Vector(
               (1 if ax.endswith("X") else 0, 1 if ax.endswith("Y") else 0, 1 if ax.endswith("Z") else 0))).dot(forward))
trk = pb["Head"].constraints.new("DAMPED_TRACK")
trk.target = rig
trk.subtarget = "LookTarget"
trk.track_axis = "TRACK_" + ("NEGATIVE_" + best[1] if best.startswith("-") else best)
trk.influence = 0.6
print("Head track axis:", trk.track_axis)
bpy.ops.object.mode_set(mode="OBJECT")

# parent mesh to rig with armature modifier
mesh_ob.parent = rig
mod = mesh_ob.modifiers.new("Armature", "ARMATURE")
mod.object = rig
mod.use_vertex_groups = True

# ---------------------------------------------------------------- save + export
# Open the eyes and shut the mouth for whoever opens the file. The rest pose, which is
# what gets exported, has them the other way round, at full size.
for side in ("L", "R"):
    pb[f"Lid.{side}"].scale = (0.001, 0.001, 0.001)
pb["Mouth"].scale = (0.001, 0.001, 0.001)

scene.view_settings.view_transform = "Standard"        # AgX washes the yellows out
bpy.context.preferences.filepaths.save_version = 0      # git keeps the old ones, not .blend1
bpy.ops.wm.save_as_mainfile(filepath=OUT_BLEND)
print("SAVED", OUT_BLEND)
if not OUT_GLB:
    print("no GLB path given: not exporting")
    sys.exit(0)

def shrink_for_web(image, quality=86):
    """Average an image down to WEB_TEX_SIZE. Only the export sees it: the .blend is saved."""
    n = image.size[0] // WEB_TEX_SIZE
    if n < 2:
        return
    size = image.size[0]
    px = np.empty(size * size * 4, dtype=np.float32)
    image.pixels.foreach_get(px)
    data = image.colorspace_settings.name == "Non-Color"
    px = px.reshape(size, size, 4)[..., :3]
    px = px if data else paint.srgb_to_linear(px)
    small = px.reshape(WEB_TEX_SIZE, n, WEB_TEX_SIZE, n, 3).mean((1, 3))
    image.scale(WEB_TEX_SIZE, WEB_TEX_SIZE)
    pack_jpeg(image, small, quality, data)

for image in (tex_img, arm_img, head_relief.image, body_relief.image):
    shrink_for_web(image)

bpy.ops.object.select_all(action="DESELECT")
rig.select_set(True); mesh_ob.select_set(True)
bpy.context.view_layer.objects.active = rig
bpy.ops.export_scene.gltf(
    filepath=OUT_GLB,
    export_format="GLB",
    use_selection=True,
    export_apply=True,
    export_yup=True,
    export_skins=True,
    export_def_bones=False,
    export_animations=False,
    export_rest_position_armature=True,
    export_materials="EXPORT",
    export_image_format="AUTO",
    export_texcoords=True,
    export_normals=True,
)
print("EXPORTED", OUT_GLB)
for side in ("L", "R"):
    j = joints[side]
    print(f"JOINTS {side}: shoulder={tuple(round(x,3) for x in j['shoulder'])} elbow={tuple(round(x,3) for x in j['elbow'])} "
          f"wrist={tuple(round(x,3) for x in j['wrist'])} tip={tuple(round(x,3) for x in j['tip'])}")
