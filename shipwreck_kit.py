"""Reusable set pieces and props. Blender 3.6+ (EEVEE). One make_* function per piece.

Every make_* returns a root Empty: move/rotate/scale the root and the piece follows.
Run demos:  blender -b -P shipwreck_kit.py -- shot01     (or shot11, shot05)
"""
import bpy, bmesh, json, math, random, sys
from mathutils import Vector, Matrix, noise
from bpy_extras.object_utils import world_to_camera_view

# Shadow colours are all warm browns: never black, never cold blue.
INK = "#2a1715"
PALETTE = {                     # name: (lit, shadow)
    "sand":   ("#d9a45f", "#6b4430"),
    "rock":   ("#8c7a5c", "#48332a"),
    "weed":   ("#4f9a72", "#3f3d28"),
    "bronze": ("#b9853a", "#4f3018"),
    "gold":   ("#e8b24a", "#6e441c"),
    "patina": ("#5fa183", "#41452f"),
    "wood":   ("#a8663a", "#48291c"),
}


# ---------------- core helpers ----------------
def rgb(hex_):
    """sRGB hex -> linear RGBA, so renders match the hex in Standard view."""
    def lin(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    return tuple(lin(int(hex_[i:i + 2], 16) / 255) for i in (1, 3, 5)) + (1.0,)


def _new_mat(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.node_tree.nodes.clear()
    return m, m.node_tree.nodes, m.node_tree.links


def _mix(N, L, blend, fac, a, b):
    n = N.new("ShaderNodeMix")
    n.data_type, n.blend_type = "RGBA", blend
    for index, value in ((0, fac), (6, a), (7, b)):
        if isinstance(value, bpy.types.NodeSocket):
            L.new(value, n.inputs[index])
        else:
            n.inputs[index].default_value = value
    return n.outputs[2]


def toon(key):
    """Two-tone cartoon material that still reacts to real lights and shadows."""
    if "toon_" + key in bpy.data.materials:
        return bpy.data.materials["toon_" + key]
    lit, shadow = PALETTE[key]
    m, N, L = _new_mat("toon_" + key)
    diffuse = N.new("ShaderNodeBsdfDiffuse")
    diffuse.inputs["Color"].default_value = (1, 1, 1, 1)
    light = N.new("ShaderNodeShaderToRGB")
    L.new(diffuse.outputs[0], light.inputs[0])
    ramp = N.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.12
    ramp.color_ramp.elements[1].position = 0.45
    L.new(light.outputs[0], ramp.inputs[0])
    two_tone = _mix(N, L, "MIX", ramp.outputs[0], rgb(shadow), rgb(lit))
    pooled = _mix(N, L, "ADD", 0.12, two_tone, light.outputs[0])  # keeps warm light tint
    emit, out = N.new("ShaderNodeEmission"), N.new("ShaderNodeOutputMaterial")
    L.new(pooled, emit.inputs["Color"])
    L.new(emit.outputs[0], out.inputs["Surface"])
    return m


def flat(name, hex_, strength=1.0):
    m, N, L = _new_mat(name)
    emit, out = N.new("ShaderNodeEmission"), N.new("ShaderNodeOutputMaterial")
    emit.inputs["Color"].default_value = rgb(hex_)
    emit.inputs["Strength"].default_value = strength
    L.new(emit.outputs[0], out.inputs["Surface"])
    return m


def root(name, location=(0, 0, 0)):
    e = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(e)
    e.location = location
    return e


def obj(name, verts, faces, mat, parent=None, outline=0.0):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    o.parent = parent
    me.materials.append(mat)
    if outline:
        add_outline(o, outline)
    return o


def add_outline(o, thickness):
    """Inverted-hull ink line."""
    ink = bpy.data.materials.get("ink") or flat("ink", INK)
    ink.use_backface_culling = True
    o.data.materials.append(ink)
    s = o.modifiers.new("outline", "SOLIDIFY")
    s.thickness, s.offset = thickness, 1.0
    s.use_flip_normals, s.use_rim = True, False
    s.material_offset = len(o.data.materials) - 1


def _from_bm(name, bm, mat, parent, outline):
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    verts = [v.co.copy() for v in bm.verts]
    faces = [[v.index for v in f.verts] for f in bm.faces]
    bm.free()
    return obj(name, verts, faces, mat, parent, outline)


def _blob(radius, seed, rough, subdiv=3):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=subdiv, radius=radius)
    offset = Vector((seed * 7.3, seed * 3.1, seed * 5.7))
    for v in bm.verts:
        v.co *= 1 + rough * noise.noise(v.co / radius * 1.7 + offset)
    return bm


def point_light(name, location, hex_, watts, parent=None, size=0.5):
    data = bpy.data.lights.new(name, "POINT")
    data.color, data.energy = rgb(hex_)[:3], watts
    data.shadow_soft_size = size
    o = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(o)
    o.location, o.parent = location, parent
    return o


# ---------------- seabed and underwater ----------------
def make_seabed(size=30.0, res=120, seed=1, location=(0, 0, 0)):
    r = root("seabed", location)
    verts, faces = [], []
    for j in range(res + 1):
        for i in range(res + 1):
            x, y = (i / res - .5) * size, (j / res - .5) * size
            dune = 0.45 * noise.noise(Vector((x * .22, y * .22, seed)))
            ripple = 0.05 * math.sin(y * 4.5 + 2 * noise.noise(Vector((x * .5, y * .5, seed))))
            verts.append((x, y, dune + ripple))
    for j in range(res):
        for i in range(res):
            a = j * (res + 1) + i
            faces.append((a, a + 1, a + res + 2, a + res + 1))
    obj("sand", verts, faces, toon("sand"), r)
    return r


def make_rock(radius=0.7, seed=2, location=(0, 0, 0)):
    r = root("rock", location)
    o = _from_bm("rock_mesh", _blob(radius, seed, .45), toon("rock"), r, radius * .04)
    o.scale.z = 0.65
    return r


def make_seaweed(height=2.0, blades=5, seed=3, location=(0, 0, 0)):
    r, rnd = root("seaweed", location), random.Random(seed)
    for b in range(blades):
        h, phase = height * rnd.uniform(.6, 1.0), rnd.uniform(0, 6.3)
        x0, y0 = rnd.uniform(-.35, .35), rnd.uniform(-.2, .2)
        verts, faces = [], []
        for k in range(13):
            t = k / 12
            x = x0 + .22 * t * math.sin(t * 6 + phase)
            w = .09 * (1 - t * .85)
            verts += [(x - w, y0, t * h), (x + w, y0, t * h)]
            if k:
                n = 2 * k
                faces.append((n - 2, n - 1, n + 1, n))
        obj(f"blade{b}", verts, faces, toon("weed"), r)
    return r


def make_water_backdrop(width=40, height=30, location=(0, 14, 0),
                        bottom="#a8794f", middle="#3f9c97", top="#9fd8c4"):
    """Gradient wall: warm sand haze at the horizon rising to bright teal."""
    r = root("water_backdrop", location)
    m, N, L = _new_mat("water_gradient")
    coord, sep = N.new("ShaderNodeTexCoord"), N.new("ShaderNodeSeparateXYZ")
    L.new(coord.outputs["Generated"], sep.inputs[0])
    ramp = N.new("ShaderNodeValToRGB")
    els = ramp.color_ramp.elements
    els[0].position, els[0].color = 0.05, rgb(bottom)
    els[1].position, els[1].color = 0.9, rgb(top)
    els.new(0.35).color = rgb(middle)
    L.new(sep.outputs["Z"], ramp.inputs[0])
    emit, out = N.new("ShaderNodeEmission"), N.new("ShaderNodeOutputMaterial")
    L.new(ramp.outputs[0], emit.inputs["Color"])
    L.new(emit.outputs[0], out.inputs["Surface"])
    w = width / 2
    obj("wall", [(-w, 0, -3), (w, 0, -3), (w, 0, height), (-w, 0, height)],
        [(0, 1, 2, 3)], m, r)
    return r


def make_light_shaft(length=12, top_radius=.3, bottom_radius=1.5, strength=.12,
                     location=(0, 3, 11), tilt_deg=18):
    r = root("light_shaft", location)
    r.rotation_euler.y = math.radians(tilt_deg)
    m, N, L = _new_mat("shaft")
    clear = N.new("ShaderNodeBsdfTransparent")
    emit, add = N.new("ShaderNodeEmission"), N.new("ShaderNodeAddShader")
    emit.inputs["Color"].default_value = rgb("#ffe2a8")
    emit.inputs["Strength"].default_value = strength
    out = N.new("ShaderNodeOutputMaterial")
    L.new(clear.outputs[0], add.inputs[0])
    L.new(emit.outputs[0], add.inputs[1])
    L.new(add.outputs[0], out.inputs["Surface"])
    if hasattr(m, "blend_method"):
        m.blend_method = "BLEND"
    m.use_backface_culling = True
    n = 24
    ring = [(math.cos(i / n * math.tau), math.sin(i / n * math.tau)) for i in range(n)]
    verts = [(x * top_radius, y * top_radius, 0) for x, y in ring]
    verts += [(x * bottom_radius, y * bottom_radius, -length) for x, y in ring]
    faces = [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)]
    obj("cone", verts, faces, m, r)
    return r


def make_bubbles(count=25, spread=(3, 1.5, 4), seed=4, location=(0, 0, 1)):
    r, rnd = root("bubbles", location), random.Random(seed)
    mat = flat("bubble", "#d8f0d8")
    for i in range(count):
        o = _from_bm(f"bubble{i}", _blob(rnd.uniform(.02, .07), i, 0, 2), mat, r, 0)
        o.location = (rnd.uniform(-.5, .5) * spread[0], rnd.uniform(-.5, .5) * spread[1],
                      rnd.uniform(0, spread[2]))
    return r


def make_underwater_glow(radius=.28, watts=250, location=(0, 0, .8)):
    """Glowing core plus a real warm point light: the pool on the sand."""
    r = root("glow", location)
    _from_bm("glow_core", _blob(radius, 9, .15), flat("glow_mat", "#ffd27a", 1.6), r, 0)
    point_light("glow_light", (0, -radius * 1.6, radius), "#ffb24d", watts, r, radius)
    return r


def key_glow_flash(glow, frame, peak=3.0):
    """Beat hit: flash on `frame` (the start of the bold word), then settle."""
    lamp = next(c for c in glow.children if c.type == "LIGHT").data
    base = lamp.energy
    for f, k in ((frame - 1, 1), (frame + 2, peak), (frame + 14, 1)):
        lamp.energy = base * k
        lamp.keyframe_insert("energy", frame=f)
        glow.scale = (1 + (k - 1) * .25,) * 3
        glow.keyframe_insert("scale", frame=f)


# ---------------- bronze lump and gears ----------------
def make_bronze_lump(radius=1.0, seed=5, patches=14, location=(0, 0, 0)):
    r, rnd = root("bronze_lump", location), random.Random(seed)
    bm = _blob(radius, seed, .35, 4)
    spots = [v.co.copy() for v in rnd.sample(list(bm.verts), patches)]
    _from_bm("lump_body", bm, toon("bronze"), r, radius * .035)
    for i, p in enumerate(spots):
        o = _from_bm(f"patina{i}", _blob(radius * rnd.uniform(.09, .2), i, .6, 2),
                     toon("patina"), r, 0)
        o.location = p * .97
        o.rotation_euler = p.to_track_quat("Z", "Y").to_euler()
        o.scale.z = .3
    return r


def make_lump_half(side=1, radius=1.0, seed=5, location=(0, 0, 0)):
    """Half of the lump, split on the X plane (side -1 left, +1 right), for cutaways."""
    r = root("lump_half", location)
    bm = _blob(radius, seed, .35, 4)
    bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                           plane_co=(0, 0, 0), plane_no=(1, 0, 0),
                           clear_inner=side > 0, clear_outer=side < 0)
    bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary])
    _from_bm("half", bm, toon("bronze"), r, radius * .035)
    return r


def key_split(left, right, frame, distance=1.3, duration=10):
    """Crust splits open: call on the frame of 'gears'."""
    for half, sign in ((left, -1), (right, 1)):
        start = half.location.copy()
        half.keyframe_insert("location", frame=frame)
        half.keyframe_insert("rotation_euler", frame=frame)
        half.location.x = start.x + sign * distance
        half.rotation_euler.y = sign * math.radians(20)
        half.keyframe_insert("location", frame=frame + duration)
        half.keyframe_insert("rotation_euler", frame=frame + duration)


def make_gear(teeth=24, module=.06, depth=.12, spokes=4, key="gold", location=(0, 0, 0)):
    """Flat gear in the XZ plane, facing -Y. Gears with equal `module` mesh."""
    r = root("gear", location)
    pitch = module * teeth / 2
    outer, base = pitch + module * .9, pitch - module * 1.15
    inner = base * .72
    profile = ((-.30, base), (-.17, outer), (.17, outer), (.30, base))
    pts = [((t + u) / teeth * math.tau, rad) for t in range(teeth) for u, rad in profile]
    n = len(pts)
    verts = []
    for y in (-depth / 2, depth / 2):
        verts += [(rad * math.cos(a), y, rad * math.sin(a)) for a, rad in pts]
        verts += [(inner * math.cos(a), y, inner * math.sin(a)) for a, _ in pts]
    faces = []
    for i in range(n):
        j = (i + 1) % n
        fo, fi, bo, bi = 0, n, 2 * n, 3 * n
        faces += [(fo + i, fo + j, fi + j, fi + i), (bo + i, bi + i, bi + j, bo + j),
                  (fo + i, bo + i, bo + j, fo + j), (fi + i, fi + j, bi + j, bi + i)]
    obj("rim", verts, faces, toon(key), r, module * .28)

    def bar(name, length, width, angle):
        c, s, h = math.cos(angle), math.sin(angle), depth * .35
        v = [(x * c - z * s, y, x * s + z * c)
             for x in (0, length) for y in (-h, h) for z in (-width, width)]
        f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
        obj(name, v, f, toon(key), r, module * .2)

    for k in range(spokes):
        bar(f"spoke{k}", inner * 1.03, module * .7, k / spokes * math.tau)
    hub = _from_bm("hub", _blob(max(inner * .22, module), 1, 0, 2), toon("bronze"), r, module * .25)
    hub.scale.y = .6
    return r


# (teeth, parent index, angle in degrees from parent). Checked so unlinked gears don't touch.
GEAR_LAYOUT = ((24, None, 0), (16, 0, 35), (12, 0, 160), (20, 0, -80), (10, 1, 110))


def make_gear_cluster(module=.06, location=(0, 0, 0)):
    """Meshed gear train. Returns root; root["gears"] is JSON: (name, ratio, start angle)."""
    r = root("gear_cluster", location)
    info, gears = [], []
    for i, (teeth, parent, deg) in enumerate(GEAR_LAYOUT):
        g = make_gear(teeth, module, key="gold" if i % 2 == 0 else "bronze")
        g.parent = r
        if parent is None:
            pos, angle, ratio = Vector((0, 0, 0)), 0.0, 1.0
        else:
            pteeth, ppos, pangle, pratio = info[parent]
            phi = math.radians(deg)
            dist = module * (teeth + pteeth) / 2
            pos = ppos + Vector((math.cos(phi), 0, math.sin(phi))) * dist
            u_parent = ((phi - pangle) * pteeth / math.tau) % 1
            angle = phi + math.pi - (.5 - u_parent) * math.tau / teeth
            ratio = -pratio * pteeth / teeth
        g.location = pos
        g.rotation_euler.y = -angle          # -Y rotation = counter-clockwise on screen
        info.append((teeth, pos, angle, ratio))
        gears.append((g.name, ratio, angle))
    r["gears"] = json.dumps(gears)
    return r


def key_gears_turn(cluster, start, end, turns=1.0):
    """'puzzle': last gear clicks, all turn. Linear keys on every frame."""
    for name, ratio, angle in json.loads(cluster["gears"]):
        g = bpy.data.objects[name]
        for f in range(start, end + 1):
            d = turns * math.tau * (f - start) / max(end - start, 1)
            g.rotation_euler.y = -(angle + d * ratio)
            g.keyframe_insert("rotation_euler", index=1, frame=f)


def make_tabletop(width=14, location=(0, 0, 0)):
    r = root("tabletop", location)
    w = width / 2
    obj("top", [(-w, -w, 0), (w, -w, 0), (w, w, 0), (-w, w, 0)], [(0, 1, 2, 3)], toon("wood"), r)
    return r


# ---------------- scene, lights, camera, safe area ----------------
def reset_scene(world_hex="#8a6248", fps=30):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    for engine in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            sc.render.engine = engine
            break
        except TypeError:
            pass
    sc.render.resolution_x, sc.render.resolution_y, sc.render.fps = 1080, 1920, fps
    sc.view_settings.view_transform = "Standard"
    sc.world = bpy.data.worlds.new("warm_world")
    sc.world.use_nodes = True
    bg = sc.world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = rgb(world_hex)   # warm fill lifts every shadow
    bg.inputs["Strength"].default_value = .8
    return sc


def light_rig(sun_hex="#ffe0b0", sun=2.0, pool_at=(-2, -2.5, 3), pool_watts=180):
    data = bpy.data.lights.new("sun", "SUN")
    data.color, data.energy = rgb(sun_hex)[:3], sun
    s = bpy.data.objects.new("sun", data)
    bpy.context.scene.collection.objects.link(s)
    s.rotation_euler = (math.radians(40), math.radians(-30), 0)
    point_light("warm_pool", pool_at, "#ffbf73", pool_watts)


def make_camera(target=(0, 0, 1), distance=11, height=1.5, lens=55, screen=(.46, .64)):
    """Aim at `target` and place it at `screen` (from left, from bottom)."""
    data = bpy.data.cameras.new("cam")
    data.lens, data.sensor_fit = lens, "VERTICAL"
    cam = bpy.data.objects.new("cam", data)
    bpy.context.scene.collection.objects.link(cam)
    target = Vector(target)
    cam.location = target + Vector((0, -distance, height))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    data.shift_x = (.5 - screen[0]) * 1080 / 1920
    data.shift_y = .5 - screen[1]
    bpy.context.scene.camera = cam
    return cam


def check_safe(*subjects, right=.83, bottom=.25):
    """Fail if any key subject's bounds enter the right edge or bottom quarter."""
    sc = bpy.context.scene
    bpy.context.view_layer.update()
    ok = True
    for s in subjects:
        pts = [world_to_camera_view(sc, sc.camera, o.matrix_world @ Vector(c))
               for o in [s, *s.children_recursive] if o.type == "MESH" for c in o.bound_box]
        x0, x1 = min(p.x for p in pts), max(p.x for p in pts)
        y0, y1 = min(p.y for p in pts), max(p.y for p in pts)
        good = x0 >= .02 and x1 <= right and y0 >= bottom and y1 <= .98
        ok &= good
        print(f"{'SAFE  ' if good else 'UNSAFE'} {s.name}: x {x0:.2f}-{x1:.2f}, y {y0:.2f}-{y1:.2f}")
    return ok


# ---------------- demo shots ----------------
def demo_shot01():
    """Seabed and glow (the broken ship is still to build)."""
    reset_scene()
    make_water_backdrop()
    make_seabed()
    for loc, rad, seed in (((-2.6, 1, .2), .9, 2), ((2.4, 2.5, .2), 1.2, 6), ((1.7, -.5, .1), .4, 8)):
        make_rock(rad, seed, loc)
    make_seaweed(2.8, location=(-3, 2.5, 0))
    make_seaweed(2.0, seed=11, location=(2.8, 1, 0))
    make_light_shaft(location=(-2, 4, 11))
    make_light_shaft(location=(1, 6, 11), tilt_deg=12)
    make_bubbles()
    glow = make_underwater_glow(location=(0, 0, 1.1))
    light_rig()
    make_camera((0, 0, 1.1), distance=13, height=2.5, screen=(.46, .55))
    key_glow_flash(glow, 24)
    return [glow]


def demo_shot05():
    reset_scene()
    make_tabletop()
    lump = make_bronze_lump(location=(0, 0, .9))
    light_rig(sun=1.8, pool_watts=220)
    make_camera((0, 0, .9), distance=10, height=7, screen=(.46, .6))
    return [lump]


def demo_shot11():
    reset_scene()
    make_tabletop(location=(0, 0, -2.2))
    cluster = make_gear_cluster(location=(0, 0, 0))
    left = make_lump_half(-1, 1.9, location=(0, -1.0, 0))
    right = make_lump_half(1, 1.9, location=(0, -1.0, 0))
    light_rig()
    make_camera((0, 0, 0), distance=15, height=1, screen=(.47, .6))
    key_split(left, right, frame=12, distance=2.0)   # halves slide off the gears
    key_gears_turn(cluster, 22, 70)
    bpy.context.scene.frame_set(40)
    return [cluster]


if __name__ == "__main__":
    name = sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else "shot01"
    subjects = {"shot01": demo_shot01, "shot05": demo_shot05, "shot11": demo_shot11}[name]()
    check_safe(*subjects)
    bpy.context.scene.render.filepath = f"//{name}.png"
    bpy.ops.render.render(write_still=True)