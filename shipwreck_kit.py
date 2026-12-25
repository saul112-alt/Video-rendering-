"""Reusable set pieces and props. Blender 3.6+ (EEVEE). One make_* function per piece.

Every make_* returns a root Empty: move/rotate/scale the root and the piece follows.
Render:  blender -b --python-exit-code 1 -P shipwreck_kit.py -- all --out frames
         (or shot01 ... shot22; add --still 12 for one test frame)
"""
import argparse, bpy, bmesh, json, math, os, random, sys
from mathutils import Vector, Matrix, noise
from bpy_extras.object_utils import world_to_camera_view

# Shadow colours are all warm browns: never black, never cold blue.
INK = "#2a1715"
PALETTE = {                     # name: (lit, shadow)
    "sand":   ("#f0bb6c", "#a86a45"), "rock":  ("#a8957a", "#66504a"),
    "weed":   ("#55ab6e", "#2f6650"), "bronze": ("#cf9440", "#7d4a24"),
    "gold":   ("#ffc43d", "#b06f1c"), "patina": ("#56b89a", "#35705f"),
    "wood":   ("#c97c43", "#7e4430"),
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
    ramp.color_ramp.elements[0].position = 0.30
    ramp.color_ramp.elements[1].position = 0.56
    ramp.color_ramp.elements.new(0.42).color = (.6, .6, .6, 1)   # soft middle tone
    L.new(light.outputs[0], ramp.inputs[0])
    two_tone = _mix(N, L, "MIX", ramp.outputs[0], rgb(shadow), rgb(lit))
    pooled = _mix(N, L, "ADD", 0.06, two_tone, light.outputs[0])  # light tint without a wash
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
    s.thickness, s.offset = thickness * 1.35, 1.0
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
def reset_scene(world_hex="#bdb3a8", fps=30):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    for engine in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            sc.render.engine = engine
            break
        except TypeError:
            pass
    sc.render.resolution_x, sc.render.resolution_y, sc.render.fps = 1080, 1920, fps
    sc.render.resolution_percentage = 50  # 540x960 for fast tests; change to 100 for final
    if hasattr(sc, "eevee"):
        if hasattr(sc.eevee, "taa_render_samples"):
            sc.eevee.taa_render_samples = 8
        if hasattr(sc.eevee, "use_raytracing"):
            sc.eevee.use_raytracing = False
    sc.view_settings.view_transform = "Standard"
    sc.world = bpy.data.worlds.new("warm_world")
    sc.world.use_nodes = True
    bg = sc.world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = rgb(world_hex)   # near-neutral cream fill
    bg.inputs["Strength"].default_value = .55
    return sc


def light_rig(sun_hex="#ffeccb", sun=2.1, pool_at=(-2.4, -2.5, 3.2), pool_watts=110):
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
    CAM.update(cam=cam, target=target, distance=distance)
    return cam


def check_safe(*subjects, right=.83, bottom=.25):
    """Fail if any key subject's bounds enter the right edge or bottom quarter."""
    sc = bpy.context.scene
    bpy.context.view_layer.update()
    ok = True
    for s in subjects:
        box = bounds(s)
        if box is None:
            continue
        x0, x1, y0, y1 = box
        good = x0 >= .02 and x1 <= right and y0 >= bottom and y1 <= .98
        ok &= good
        print(f"{'SAFE  ' if good else 'UNSAFE'} {s.name}: x {x0:.2f}-{x1:.2f}, y {y0:.2f}-{y1:.2f}")
    return ok


# ---------------- timing (estimated from the voiceover pauses) ----------------
FPS = 24
# shot: (start s, end s, beat s, line, beat word)
TIMING = {
    1: (0.0, 1.79, 1.25, "A shipwreck was hiding a computer", "computer"),
    2: (1.79, 3.38, 1.97, "that shouldn’t have existed.", "shouldn’t"),
    3: (3.38, 5.6, 3.62, "In 1901, divers searching for treasure", "1901"),
    4: (5.6, 6.43, 5.93, "near Greece pulled up", "pulled"),
    5: (6.43, 7.69, 6.76, "a strange lump of bronze.", "lump"),
    6: (7.69, 8.64, 7.69, "Nobody cared about it.", "Nobody"),
    7: (8.64, 9.44, 9.21, "It was corroded, broken,", "broken"),
    8: (9.44, 10.91, 10.46, "and looked completely useless.", "useless"),
    9: (10.91, 12.27, 11.69, "But when scientists examined it,", "examined"),
    10: (12.27, 14.38, 13.48, "they discovered something insane.", "insane"),
    11: (14.38, 15.88, 15.73, "Inside were dozens of tiny gears,", "gears"),
    12: (15.88, 18.58, 17.74, "packed together like a mechanical puzzle.", "puzzle"),
    13: (18.58, 21.68, 20.23, "And this machine was over 2,000 years old.", "2,000"),
    14: (21.68, 22.51, 22.36, "It could track the Sun,", "Sun"),
    15: (22.51, 23.72, 23.19, "predict lunar eclipses,", "eclipses"),
    16: (23.72, 26.12, 25.15, "and calculate astronomical cycles.", "cycles"),
    17: (26.12, 27.55, 26.75, "But here’s the strangest part.", "strangest"),
    18: (27.55, 29.62, 29.1, "The Greeks had built a mechanical computer", "computer"),
    19: (29.62, 31.42, 29.79, "so advanced that technology like it", "advanced"),
    20: (31.42, 33.77, 32.54, "wouldn’t appear again for centuries.", "centuries"),
    21: (33.77, 34.33, 34.05, "And then, somehow,", "somehow"),
    22: (34.33, 36.2, 35.32, "the knowledge to build it disappeared.", "disappeared"),
}


def shot_frames(n):
    """(number of frames, beat frame) for one shot; frame 1 is the shot's first."""
    start, end, beat = TIMING[n][:3]
    first = round(start * FPS)
    return round(end * FPS) - first, round(beat * FPS) - first + 1


def key(o, path, frame, value):
    setattr(o, path, value)
    o.keyframe_insert(path, frame=frame)


def key_visible(piece, frame):
    """Hide a piece until `frame`."""
    for o in [piece, *piece.children_recursive]:
        for f, hidden in ((1, frame > 1), (frame, False)):
            key(o, "hide_render", f, hidden)
            key(o, "hide_viewport", f, hidden)


def dim_scene(frame, level=.45):
    """Lights out: drop every emissive surface on `frame`."""
    for m in bpy.data.materials:
        for n in m.node_tree.nodes if m.node_tree else []:
            if n.type == "EMISSION":
                strength = n.inputs["Strength"]
                base = strength.default_value
                for f, k in ((frame - 1, 1.0), (frame + 1, level)):
                    strength.default_value = base * k
                    strength.keyframe_insert("default_value", frame=max(f, 1))


def key_sway(piece, last, phase=0.0, degrees=4):
    for f in range(1, last + 1):
        piece.rotation_euler.y = math.radians(degrees) * math.sin(f / FPS * 2 + phase)
        piece.keyframe_insert("rotation_euler", index=1, frame=f)


# ---------------- animated shots ----------------
def anim_shot01(last, beat):
    """Seabed; on 'computer' the glow flashes a gear shape."""
    make_water_backdrop()
    make_seabed()
    for loc, rad, seed in (((-2.6, 1, .2), .9, 2), ((2.4, 2.5, .2), 1.2, 6), ((1.7, -.5, .1), .4, 8)):
        make_rock(rad, seed, loc)
    key_sway(make_seaweed(2.8, location=(-3, 2.5, 0)), last)
    key_sway(make_seaweed(2.0, seed=11, location=(2.8, 1, 0)), last, 2.0)
    make_light_shaft(location=(-2, 4, 11))
    make_light_shaft(location=(1, 6, 11), tilt_deg=12)
    bubbles = make_bubbles()
    key(bubbles, "location", 1, (0, 0, .6))
    key(bubbles, "location", last, (0, 0, .6 + .5 * last / FPS))
    glow = make_underwater_glow(location=(0, 0, 1.1))
    key_glow_flash(glow, beat)
    gear = make_gear(14, .09, location=(0, -.6, 1.1))
    shine = flat("gear_shine", "#fff0b8", 1.3)
    for part in gear.children:
        part.data.materials[0] = shine
    key_visible(gear, beat)
    for f, k in ((beat, .3), (beat + 3, 1.15), (beat + 6, 1.0)):
        key(gear, "scale", f, (k, k, k))
    light_rig()
    target = (0, 0, 1.1)
    cam = make_camera(target, distance=13, height=2.5, screen=(.46, .55))
    return [glow, gear]


def anim_shot05(last, beat):
    """Lump drops and lands with a splash on 'lump'."""
    make_tabletop()
    lump = make_bronze_lump(location=(0, 0, .9))
    land = max(beat, 8)
    key_visible(lump, land - 6)
    key(lump, "location", land - 6, (0, 0, 5.0))
    key(lump, "location", land, (0, 0, .9))
    for f, s in ((land, (1, 1, 1)), (land + 2, (1.12, 1.12, .82)), (land + 6, (1, 1, 1))):
        key(lump, "scale", f, s)
    water, rnd = flat("splash", "#bfe3d2"), random.Random(12)
    for i in range(20):
        drop = _from_bm(f"drop{i}", _blob(rnd.uniform(.05, .11), i, 0, 2), water, None, 0)
        a, far = i / 20 * math.tau, rnd.uniform(1.5, 2.2)
        key_visible(drop, land)
        key(drop, "location", land, (math.cos(a), math.sin(a), .2))
        key(drop, "location", land + 5, (math.cos(a) * far, math.sin(a) * far, rnd.uniform(.6, 1.4)))
        key(drop, "location", land + 10, (math.cos(a) * far * 1.2, math.sin(a) * far * 1.2, .05))
        key(drop, "scale", land + 6, (1, 1, 1))
        key(drop, "scale", land + 11, (0, 0, 0))
    light_rig(sun=1.8, pool_watts=220)
    target = (0, 0, .9)
    cam = make_camera(target, distance=13, height=9, screen=(.46, .6))
    return [lump]


def anim_shot11(last, beat):
    """Crust splits on 'gears', then the train turns."""
    make_tabletop(location=(0, 0, -2.2))
    cluster = make_gear_cluster()
    left = make_lump_half(-1, 1.9, location=(0, -1.0, 0))
    right = make_lump_half(1, 1.9, location=(0, -1.0, 0))
    light_rig()
    split = max(min(beat, last - 3), 1)
    key_split(left, right, split, distance=2.0, duration=max(min(8, last - split), 3))
    key_gears_turn(cluster, split, last, turns=.5 * (last - split) / FPS)
    cam = make_camera((0, 0, 0), distance=21.5, height=1.3, screen=(.47, .6))
    return [cluster]


# ---------------- extra pieces for the remaining shots ----------------
PALETTE.update({
    "skin": ("#f7efe8", "#cdb3c0"), "hair": ("#5a3426", "#36201c"), "dark": ("#4a2c26", "#33201e"),
    "yellow": ("#f2b52c", "#b4731a"), "purple": ("#8a62b4", "#573a7c"), "teal": ("#35a3a3", "#24696c"),
    "red": ("#d8603c", "#8c3424"), "stone": ("#e8c99a", "#a0765c"), "paper": ("#fbecc6", "#c29d74"),
})


def make_ball(size, key_, parent=None, location=(0, 0, 0), outline=.03):
    o = _from_bm("ball", _blob(1, 0, 0, 3), toon(key_), parent, outline)
    for v in o.data.vertices:
        v.co.x, v.co.y, v.co.z = v.co.x * size[0], v.co.y * size[1], v.co.z * size[2]
    o.location = location
    return o


def make_box(size, key_, parent=None, location=(0, 0, 0), outline=.03, mat=None):
    x, y, z = (s / 2 for s in size)
    v = [(i, j, k) for i in (-x, x) for j in (-y, y) for k in (-z, z)]
    f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    o = obj("box", v, f, mat or toon(key_), parent, outline)
    o.location = location
    return o


def make_ring(radius, thickness, mat, parent=None, location=(0, 0, 0), n=48):
    """Torus facing the camera."""
    verts, faces, m = [], [], 8
    for i in range(n):
        a = i / n * math.tau
        for j in range(m):
            b = j / m * math.tau
            r = radius + thickness * math.cos(b)
            verts.append((r * math.cos(a), thickness * math.sin(b), r * math.sin(a)))
    for i in range(n):
        for j in range(m):
            p, q = i * m, ((i + 1) % n) * m
            faces.append((p + j, q + j, q + (j + 1) % m, p + (j + 1) % m))
    o = obj("ring", verts, faces, mat, parent)
    o.location = location
    return o


def make_label(text, location, size=.8, hex_="#fff3d0"):
    """Flat lettering with an ink border, facing the camera."""
    r = root("label", location)
    for dy, grow, colour in ((0, 0, hex_), (.03, .035, INK)):
        c = bpy.data.curves.new("text", "FONT")
        c.body, c.size, c.offset = text, size, size * grow
        c.align_x, c.align_y = "CENTER", "CENTER"
        c.materials.append(flat("label_mat", colour))
        o = bpy.data.objects.new("text", c)
        bpy.context.scene.collection.objects.link(o)
        o.parent, o.location = r, (0, dy, 0)
        o.rotation_euler.x = math.radians(90)
    return r


# ---------------- characters: flat inked cut-outs standing in the 3D set ----------------
SKIN, SHADE, LIMB = "#f7efe8", "#d6c3d2", "#3a201c"
SHIRTS = {  # key: (fill, shade)
    "yellow": ("#eaac24", "#c07d17"), "purple": ("#7c55a8", "#5a3a80"),
    "teal": ("#2f8f93", "#1f6870"), "red": ("#c65a3a", "#973c29"),
}


def fill(hex_):
    name = "cut_" + hex_[1:]
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    return flat(name, hex_)


def oval(rx, rz, cx=0, cz=0, n=40, start=0, stop=math.tau, square=1.0):
    """Outline points; square < 1 gives a fuller, bean-like shape."""
    pts = []
    for i in range(n):
        a = start + (stop - start) * i / (n if stop - start >= math.tau else n - 1)
        c, s = math.cos(a), math.sin(a)
        pts.append((cx + rx * math.copysign(abs(c) ** square, c),
                    cz + rz * math.copysign(abs(s) ** square, s)))
    return pts


def bar_pts(x0, z0, x1, z1, width):
    dx, dz = x1 - x0, z1 - z0
    d = math.hypot(dx, dz) or 1
    nx, nz = -dz / d * width / 2, dx / d * width / 2
    return [(x0 + nx, z0 + nz), (x1 + nx, z1 + nz), (x1 - nx, z1 - nz), (x0 - nx, z0 - nz)]


def _grow(pts, width):
    n = len(pts)
    area = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    sign = 1 if area > 0 else -1
    out = []
    for i in range(n):
        (ax, az), (bx, bz), (cx, cz) = pts[i - 1], pts[i], pts[(i + 1) % n]
        e1, e2 = (bx - ax, bz - az), (cx - bx, cz - bz)
        l1, l2 = math.hypot(*e1) or 1, math.hypot(*e2) or 1
        n1 = (sign * e1[1] / l1, -sign * e1[0] / l1)
        n2 = (sign * e2[1] / l2, -sign * e2[0] / l2)
        mx, mz = n1[0] + n2[0], n1[1] + n2[1]
        k = width / max(1 + n1[0] * n2[0] + n1[1] * n2[1], .5)
        out.append((bx + mx * k, bz + mz * k))
    return out


def card(name, pts, hex_, parent, y=0.0, line=0.0, location=None):
    """Flat shape facing the camera, with an optional ink border just behind it."""
    face = [list(range(len(pts)))]
    o = obj(name, [(x, 0, z) for x, z in pts], face, fill(hex_), parent)
    o.location = location or (0, y, 0)
    if line:
        edge = obj("c_ink", [(x, 0, z) for x, z in _grow(pts, line)], face, fill(INK), o)
        edge.location = (0, .006, 0)
    return o


PEOPLE = []   # characters in the current shot, in creation order
CAM = {}      # current camera, its aim point and distance


def joint(name, parent, location):
    r = root(name, location)
    r.parent = parent
    return r


def make_person(shirt="yellow", location=(0, 0, 0), scale=1.0, glasses=False, mask=False,
                hat=None, style=None):
    """Feet at z=0, head centre at z=2.75. style: clerk, examiner, maker, guard, diver."""
    style = style or ("diver" if mask else {"purple": "examiner", "red": "maker",
                                            "teal": "guard"}.get(shirt, "clerk"))
    main, dim = SHIRTS.get(shirt, SHIRTS["yellow"])
    r = root("person", location)
    r.scale = (scale,) * 3
    PEOPLE.append(r)
    bounce = joint("bounce", r, (0, 0, 0))
    hips = joint("hips", bounce, (0, 0, 1.15))
    body = joint("space", hips, (0, 0, -1.15))     # same coordinates as the person root

    for side in (-1, 1):
        card("c_leg", bar_pts(side * .17, 1.15, side * .23, .06, .085), LIMB, bounce, .06)
        card("c_shoe", oval(.19, .065, side * .3, .06, 16), LIMB, bounce, .05)

    # torso: narrow shoulders, full bean belly, shade down the right side
    card("c_torso", oval(.47, .68, 0, 1.55, square=.78), main, body, .02, .05)
    card("c_torso_shade", oval(.45, .65, 0, 1.55, 20, -math.pi / 2, math.pi / 2, .78)
         + oval(.2, .65, 0, 1.55, 20, math.pi / 2, -math.pi / 2, .78), dim, body, .01)
    if style == "clerk":
        card("c_collar", [(-.24, 2.2), (0, 1.95), (.24, 2.2)], SKIN, body, -.01, .025)
        card("c_tie", [(-.05, 1.98), (.05, 1.98), (.11, 1.35), (0, 1.2), (-.11, 1.35)],
             "#7a3b22", body, -.02, .025)
        card("c_pocket", [(.17, 1.8), (.36, 1.8), (.35, 1.6), (.18, 1.6)], main, body, -.02, .02)
        card("c_pen", bar_pts(.28, 1.74, .3, 1.98, .045), "#3f5fa8", body, -.03, .015)
    elif style == "examiner":
        card("c_blouse", [(-.2, 2.21), (.2, 2.21), (0, 1.55)], SKIN, body, -.01, .03)
        for x in (-.2, .2):
            card("c_lapel", bar_pts(x * 1.2, 2.2, x * .1, 1.5, .07), dim, body, -.02, .018)
    elif style == "maker":  # draped tunic, sash and belt
        card("c_sash", bar_pts(-.3, 2.08, .36, 1.3, .2), "#f0d9a8", body, -.01, .025)
        card("c_belt", [(-.45, 1.32), (.45, 1.32), (.43, 1.18), (-.43, 1.18)], "#6b4022", body, -.02, .02)
    elif style == "guard":
        card("c_placket", bar_pts(0, 2.15, 0, 1.0, .04), INK, body, -.01)
        for z in (1.85, 1.55, 1.25):
            card("c_button", oval(.04, .04, .08, z, 12), "#f2c84b", body, -.02, .012)
        card("c_badge", oval(.09, .11, -.23, 1.8, 6), "#f2c84b", body, -.02, .02)
    elif style == "diver":
        card("c_belt", [(-.46, 1.35), (.46, 1.35), (.44, 1.17), (-.44, 1.17)], "#7a4a28", body, -.01, .02)
        card("c_strap", bar_pts(-.34, 2.05, .34, 1.35, .09), "#7a4a28", body, -.02, .02)

    for side, name in ((-1, "arm_l"), (1, "arm_r")):
        swing = joint("swing_l" if side < 0 else "swing_r", body, (side * .4, -.18, 1.95))
        arm = joint(name, swing, (0, 0, 0))
        arm.rotation_euler.y = -side * math.radians(20)
        card("c_upper", bar_pts(0, .02, 0, -.93, .085), LIMB, arm)
        card("c_hand", oval(.1, .11, 0, -.98, 16), SKIN, arm, -.01, .03)

    neck = joint("neck", body, (0, 0, 2.15))
    head = joint("head", neck, (0, 0, .6))
    hair = hat or {"clerk": "#43261d", "examiner": "#8a3f22", "maker": "#3a2a22",
                   "guard": "#2b3d6e", "diver": "#245a66"}[style]
    hair = hair if hair.startswith("#") else "#43261d"
    if style == "examiner":
        card("c_bun", oval(.24, .2, .08, .72), hair, head, -.05, .04)
        card("c_pencil", bar_pts(-.12, .66, .42, .86, .05), "#d94f30", head, -.06, .018)
    card("c_face", oval(.66, .61), SKIN, head, -.08, .055)
    card("c_face_shade", oval(.64, .59, 0, 0, 24, -1.35, 1.2)
         + oval(.42, .55, 0, 0, 24, 1.2, -1.35), SHADE, head, -.095)

    if style in ("clerk", "maker", "examiner"):   # swept cap with a side part
        low = -.12 if style == "examiner" else .06
        card("c_hair", oval(.71, .66, 0, .02, 30, .06, math.pi - .06)
             + [(-.64, low), (-.54, .34), (-.3, .39), (.1, .36), (.22, .5),
                (.34, .34), (.56, .28), (.66, low)], hair, head, -.13, .04)
        card("c_shine", bar_pts(-.3, .56, .02, .61, .045), "#a9745a", head, -.135)
    if style == "maker":
        card("c_beard", oval(.56, .42, 0, -.22, 30, math.pi + .15, math.tau - .15)
             + [(.3, -.36), (.12, -.4), (0, -.37), (-.12, -.4), (-.3, -.36)],
             hair, head, -.125, .035)
        card("c_band", bar_pts(-.66, .4, .66, .4, .08), "#f2c84b", head, -.14, .018)
    elif style == "guard":
        card("c_cap", [(-.62, .3), (-.68, .62), (-.3, .82), (.3, .82), (.68, .62), (.62, .3)],
             hair, head, -.13, .045)
        card("c_brim", [(-.7, .36), (.7, .36), (.55, .24), (-.55, .24)], INK, head, -.14)
        card("c_star", [(math.sin(i * math.pi / 5) * (.11 if i % 2 == 0 else .045),
                         .56 + math.cos(i * math.pi / 5) * (.11 if i % 2 == 0 else .045))
                        for i in range(10)], "#f2c84b", head, -.145, .012)
    elif style == "diver":
        card("c_hood", oval(.72, .68, 0, .03, 30, -.15, math.pi + .15)
             + [(-.56, .02), (-.46, .34), (0, .44), (.46, .34), (.56, .02)],
             hair, head, -.13, .045)
        card("c_snorkel", bar_pts(.64, -.3, .76, .62, .1), "#d9642f", head, -.12, .025)

    face = joint("face", head, (0, 0, 0))          # features: drifts to suggest head turns
    lift = joint("lift", face, (0, 0, 0))          # both brows
    for side, name in ((-1, "eye_l"), (1, "eye_r")):
        lid = joint("blink_l" if side < 0 else "blink_r", face, (side * .22, -.15, .03))
        eye = joint(name, lid, (0, 0, 0))
        card("c_white", oval(.105, .1, n=24), "#fffaf2", eye, 0, .022)
        card("c_pupil", oval(.055, .07, 0, -.01, 16), "#2a1715", eye, -.008)
        tilt = -.008 * side          # near-level brows: deadpan, not angry
        card("brow_l" if side < 0 else "brow_r", bar_pts(-.16, -tilt, .16, tilt, .06), LIMB,
             lift, location=(side * .22, -.165, .19))
    card("mouth", [(-.15, .012), (.02, .006), (.16, .04), (.09, -.022), (-.05, -.035)],
         LIMB, face, location=(0, -.15, -.27))

    if glasses or mask:
        g = joint("glasses", face, (0, -.18, .03))
        frame = "#d9642f" if mask else LIMB
        for x in (-.22, .22):
            make_ring(.19 if mask else .165, .04 if mask else .022, fill(frame), g, (x, 0, 0))
        card("c_bridge", bar_pts(-.06, .02, .06, .02, .035), frame, g)
    return r


def part(piece, name):
    return next(c for c in piece.children_recursive if c.name.startswith(name))


def make_boat(location=(0, 0, 0)):
    r = root("boat", location)
    x = ((-2.2, 1.0), (2.2, 1.0), (1.4, 0.0), (-1.5, 0.0))
    v = [(a, y, b) for y in (-.6, .6) for a, b in x]
    f = [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
    obj("hull", v, f, toon("wood"), r, .04)
    make_box((.12, .12, 3.0), "wood", r, (-.6, 0, 2.4))
    make_box((1.3, .06, 1.5), "paper", r, (.1, .1, 2.8))
    return r


def make_device(location=(0, 0, 0)):
    """The finished mechanism: wooden case, two gears, side crank. Sits on z=0."""
    r = root("device", location)
    make_box((1.6, .8, 1.8), "wood", r, (0, 0, .9))
    for teeth, x, z in ((20, -.15, 1.05), (12, .46, .55)):
        g = make_gear(teeth, .06, location=(x, -.48, z))
        g.parent = r
    make_box((.3, .1, .08), "bronze", r, (.92, -.3, .9))
    make_ball((.09, .09, .09), "dark", r, (1.06, -.3, .9))
    return r


def make_window(location=(0, 0, 0), width=3.0, height=3.6):
    r = root("window", location)
    for x in (-width / 2, width / 2):
        make_box((.2, .2, height), "wood", r, (x, 0, 0))
    for z in (-height / 2, height / 2):
        make_box((width + .2, .2, .2), "wood", r, (0, 0, z))
    return r


# ---------------- stages and keyframe helpers ----------------
def stage_room(floor="wood"):
    """Sunset window wall with mullions and two shafts of sun."""
    make_water_backdrop(location=(0, 8, 0), bottom="#e9955f", middle="#ffd27a", top="#e6819a")
    make_tabletop(30).children[0].data.materials[0] = toon(floor)
    for x in (-4.2, -1.9, 1.9, 4.2):
        make_box((.24, .2, 11), "wood", location=(x, 6, 5))
    make_box((12, .2, .3), "wood", location=(0, 6, 1.0))
    make_light_shaft(10, .25, 1.1, .07, (-2.6, 3, 8), 28)
    make_light_shaft(10, .2, .9, .05, (.4, 4, 8), 28)


def stage_sky():
    make_water_backdrop(location=(0, 14, 0), bottom="#ffc56e", middle="#f59a86", top="#4f9fd0")
    for cx, cz, k in ((-3.6, 7.5, 1.0), (2.8, 9.5, 1.3), (4.6, 5.2, .7)):
        for dx, dz, rx in ((0, 0, 1.5), (-.8, .25, .8), (.5, .4, .9)):
            card("c_cloud", oval(rx * k, .42 * k, cx + dx * k, cz + dz * k), "#f4b3b4", None, 13 + dz * -.1)


def stage_underwater(last):
    make_water_backdrop(bottom="#d79a62", middle="#2fa3a6", top="#b7ecd2")
    make_seabed()
    make_rock(.9, 2, (-2.8, 2, .2))
    key_sway(make_seaweed(2.6, location=(-2.6, 2.5, 0)), last)
    key_sway(make_seaweed(2.0, seed=11, location=(2.6, 2, 0)), last, 2.0)
    make_light_shaft(12, .3, 1.4, .09, (-2, 5, 11), 18)
    make_light_shaft(12, .2, 1.0, .07, (1.6, 6, 11), 14)
    make_bubbles(location=(0, 1, .5))


def stage_night():
    make_water_backdrop(location=(0, 14, 0), bottom="#8a5a48", middle="#5f4766", top="#3b3156")
    star, rnd = flat("star", "#ffe9b0"), random.Random(21)
    for i in range(60):
        s = _from_bm("star", _blob(rnd.uniform(.02, .05), i, 0, 1), star, None, 0)
        s.location = (rnd.uniform(-7, 7), 12, rnd.uniform(1, 16))


def shoot(last, width, z, screen=(.46, .6), tilt=.12):
    """Frame a scene `width` units wide at the target (24 mm vertical sensor, 55 mm)."""
    distance = width / (24 / 55 * 9 / 16)
    target = (0, 0, z)
    return make_camera(target, distance=distance, height=distance * tilt, screen=screen)


def move(o, path, f0, v0, f1, v1, snap=True):
    """Two-pose move. Quick ones get a wind-up, an overshoot and a settle."""
    f1 = max(f1, f0 + 1)
    if not (snap and f1 - f0 <= 8):
        key(o, path, f0, v0)
        key(o, path, f1, v1)
        return
    a, b = tuple(v0), tuple(v1)
    mix = lambda k: tuple(p + (q - p) * k for p, q in zip(a, b))
    for f, k in ((f0 - 3, 0), (f0, -.08), (f1, 1.12), (f1 + 3, .97), (f1 + 6, 1.0)):
        key(o, path, f, mix(k))


def pop(o, beat, amount=1.4):
    base = o.scale.copy()
    for f, k in ((beat - 1, 1), (beat + 2, amount), (beat + 6, 1 + (amount - 1) * .5)):
        key(o, "scale", f, base * k)


def appear(piece, beat, start=1.6):
    """Stamp in: shows on `beat` and settles to its size."""
    key_visible(piece, beat)
    base = piece.scale.copy()
    for f, k in ((beat, start), (beat + 3, .9), (beat + 6, 1.0)):
        key(piece, "scale", f, base * k)


def vanish(piece, frame):
    for o in [piece, *piece.children_recursive]:
        for f, hidden in ((1, frame <= 1), (frame, True)):
            key(o, "hide_render", f, hidden)
            key(o, "hide_viewport", f, hidden)


# ---------------- remaining shots ----------------
def anim_shot02(last, beat):
    stage_underwater(last)
    diver = make_person("teal", mask=True)
    make_underwater_glow(.2, 90, location=(-.8, -.7, 1.9))
    move(diver, "location", 1, (.15, .5, 0), last, (-.08, -.2, 0))
    for name in ("eye_l", "eye_r"):
        pop(part(diver, name), beat, 1.6)
    light_rig()
    shoot(last, 3.1, 2.7)
    return [part(diver, "head")]


def anim_shot03(last, beat):
    stage_sky()
    make_box((30, 1, 6), "teal", location=(0, -.9, -2.7))
    boat = make_boat()
    key_sway(boat, last, degrees=2)
    diver = make_person("teal", (1.2, -.3, .8), .55, mask=True)
    move(diver, "location", beat, (1.2, -.3, .8), beat + 8, (2.0, -1.0, 1.7), snap=False)
    move(diver, "location", beat + 8, (2.0, -1.0, 1.7), last, (2.2, -.4, -2.0), snap=False)
    stamp = make_label("1901", (0, -.5, 5.2), 1.3)
    appear(stamp, beat)
    light_rig()
    shoot(last, 9.8, 2.4)
    return [boat, stamp]


def anim_shot04(last, beat):
    stage_sky()
    make_box((30, 3, 2), "wood", location=(0, 0, -1))
    crew = [make_person(s, (x, .2, 0), .9) for s, x in (("red", -1.5), ("teal", 1.5))]
    rope = make_box((3.0, .1, .1), "paper", location=(0, -.4, 1.5))
    move(rope, "location", beat, (0, -.4, 1.35), beat + 2, (0, -.4, 1.7))
    key(rope, "location", beat + 5, (0, -.4, 1.55))
    for side, p in zip((-1, 1), crew):
        move(p, "rotation_euler", beat, (0, 0, 0), beat + 3, (0, side * math.radians(14), 0))
        for name in ("arm_l", "arm_r"):
            part(p, name).rotation_euler.y = side * math.radians(65)
    light_rig()
    shoot(last, 8.8, 1.9)
    return crew


def anim_shot06(last, beat):
    stage_sky()
    make_box((30, 3, 2), "wood", location=(0, 0, -1))
    make_box((1.0, .8, .8), "wood", location=(0, -.9, .4))
    make_bronze_lump(.42, location=(0, -.9, 1.15))
    crew = [make_person(s, (x, y, 0), .8) for s, x, y in
            (("red", -1.6, 0), ("teal", 0, .8), ("purple", 1.6, 0))]
    for i, p in enumerate(crew):
        look = Vector((-.22 if i == 0 else .22, 0, 0))     # faces slide: they look away
        for name in ("eye_l", "eye_r", "brow_l", "brow_r", "mouth"):
            feature = part(p, name)
            home = feature.location.copy()
            move(feature, "location", beat, home, beat + 5, home + look)
        start = p.location.copy()
        move(p, "location", beat + 8, start, last, start + Vector(((i - 1) * .5, 1.0, 0)))
    light_rig()
    shoot(last, 6.6, 1.9)
    return [part(p, "head") for p in crew]


def anim_shot07(last, beat):
    make_tabletop()
    lump = make_bronze_lump(location=(0, 0, .9))
    chunk = _from_bm("chunk", _blob(.38, 17, .6, 3), toon("patina"), None, .03)
    move(chunk, "location", beat, (.8, -.6, 1.2), beat + 4, (1.25, -1.2, .25))
    move(chunk, "rotation_euler", beat, (0, 0, 0), beat + 4, (1.2, .8, 0))
    light_rig(sun=1.8, pool_watts=220)
    shoot(last, 4.6, .8, tilt=.7)
    return [lump, chunk]


def anim_shot08(last, beat):
    make_water_backdrop(location=(0, 3, 0), bottom="#6e4a36", middle="#b98a62", top="#dcb88a")
    make_box((4.0, 1.6, .25), "wood", location=(0, 0, -.12))
    lump = make_bronze_lump(.85, location=(0, 0, .85))
    rnd = random.Random(8)
    for i in range(30):
        d = _from_bm("dust", _blob(.018, i, 0, 1), flat("dust", "#ffe6c0"), None, 0)
        p = Vector((rnd.uniform(-1.5, 1.5), rnd.uniform(-1.2, -.9), rnd.uniform(.2, 2.6)))
        move(d, "location", 1, p, last, p - Vector((0, 0, .25)))
    hinge = root("tag_hinge", (.55, -1.15, .75))
    make_box((1.1, .06, .55), "paper", hinge, (0, 0, -.35))
    word = make_label("junk?", (0, -.08, -.35), .34, "#fff3d0")
    word.parent = hinge
    key_visible(hinge, beat)
    for f, a in ((beat, -150), (beat + 4, 20), (beat + 7, -8), (beat + 10, 0)):
        key(hinge, "rotation_euler", f, (0, math.radians(a), 0))
    light_rig(sun=1.6)
    shoot(last, 4.4, .9, tilt=.2)
    return [lump]


def anim_shot09(last, beat):
    stage_room()
    who = make_person("purple", glasses=True)
    glass = root("magnifier")
    make_ring(.34, .055, toon("bronze"), glass)
    handle = make_box((.11, .11, .6), "wood", glass, (.34, 0, -.5))
    handle.rotation_euler.y = math.radians(-35)
    move(glass, "location", 1, (.9, -1.0, 1.7), beat, (.22, -.9, 2.8))
    pop(part(who, "eye_r"), beat, 2.2)
    light_rig()
    shoot(last, 3.0, 2.6)
    return [part(who, "head")]


def anim_shot10(last, beat):
    stage_room()
    who = make_person("purple", (0, .5, 0), glasses=True)
    make_box((2.6, 1.0, .9), "wood", location=(0, -.6, .45))
    make_bronze_lump(.45, location=(0, -.7, 1.3))
    glow = make_underwater_glow(.1, 60, location=(0, -1.2, 1.35))
    key_glow_flash(glow, beat, 5)
    move(who, "location", beat, (0, .5, 0), beat + 4, (-.25, 1.2, .15))
    move(part(who, "mouth"), "scale", beat, (1, 1, 1), beat + 3, (1, 1, 6))
    g = part(who, "glasses")
    home = g.location.copy()
    move(g, "location", beat + 2, home, beat + 7, home + Vector((.05, -.02, -.2)))
    for name in ("arm_l", "arm_r"):
        arm = part(who, name)
        a = math.radians(130 if name == "arm_l" else -130)
        move(arm, "rotation_euler", beat, tuple(arm.rotation_euler), beat + 4, (0, a, 0))
    light_rig(sun=1.6)
    shoot(last, 4.6, 2.0)
    return [part(who, "head")]


def anim_shot12(last, beat):
    make_tabletop(location=(0, 0, -2.2))
    cluster = make_gear_cluster()
    name, _, _ = json.loads(cluster["gears"])[-1]
    final = bpy.data.objects[name]
    home = final.location.copy()
    land = max(beat, 8)
    move(final, "location", 1, home + Vector((.3, -1.0, 1.0)), land, home)
    key_gears_turn(cluster, land, max(last, land + 1), turns=.4)
    light_rig()
    shoot(last, 5.3, 0, screen=(.47, .6))
    return [cluster]


def anim_shot13(last, beat):
    stage_room()
    maker = make_person("red", (0, .5, 0))
    make_box((2.8, 1.0, 1.1), "wood", location=(0, -.4, .55))
    rnd = random.Random(13)
    for i in range(14):
        page = make_box((.45, .03, .6), "paper", outline=.015)
        f = 1 + i * 3
        end = (rnd.uniform(-1.8, 1.5), rnd.uniform(-1, .5), rnd.uniform(3.0, 5.2))
        key_visible(page, f)
        move(page, "location", f, (.6, -.9, 1.3), f + 14, end)
        move(page, "rotation_euler", f, (0, 0, 0), f + 14, (rnd.random(), -3, rnd.random()))
        vanish_at = f + 15
        key(page, "hide_render", vanish_at, True)
        key(page, "hide_viewport", vanish_at, True)
    stamp = make_label("2,000", (0, -1.0, 4.1), .9)
    appear(stamp, beat)
    light_rig()
    shoot(last, 6.6, 2.5)
    return [part(maker, "head"), stamp]


def anim_shot14(last, beat):
    stage_room()
    maker = make_person("red", (-1.1, .3, 0), .9)
    make_box((3.4, 1.0, .9), "wood", location=(0, -.3, .45))
    device = make_device((.35, -.4, .9))
    arm = part(maker, "arm_r")
    for f in range(1, last + 1, 3):
        key(arm, "rotation_euler", f, (0, math.radians(-75 + 18 * math.sin(f / 2)), 0))
    pointer = root("pointer", (.2, -1.05, 1.95))
    make_box((.07, .05, .9), "bronze", pointer, (0, 0, .45))
    move(pointer, "rotation_euler", 1, (0, -.9, 0), beat, (0, .3, 0))
    sun = make_ball((.28, .1, .28), "gold", location=(.55, -1.05, 3.1))
    sun.data.materials[0] = flat("sun_glow", "#ffd45a", 1.4)
    appear(sun, beat, .4)
    point_light("sun_pool", (.55, -1.8, 3.1), "#ffb64d", 40)
    light_rig()
    shoot(last, 5.4, 2.0)
    return [part(maker, "head"), device, sun]


def anim_shot15(last, beat):
    stage_night()
    make_window((0, .4, 2.6))
    moon = make_ball((.8, .1, .8), "paper", location=(0, 0, 2.9))
    moon.data.materials[0] = flat("moon", "#ffe2a0", 1.1)
    shade = _from_bm("shade", _blob(.84, 0, 0, 3), flat("eclipse", "#6a3328"), None, 0)
    shade.scale.y = .1
    move(shade, "location", beat - 6, (-2.0, -.25, 2.9), beat + 3, (-.12, -.25, 2.9))
    key_visible(shade, beat - 6)
    make_box((5, 1, .5), "wood", location=(0, 0, .5))
    light_rig(sun=1.4)
    shoot(last, 4.6, 2.4)
    return [moon]


def anim_shot16(last, beat):
    stage_night()
    device = make_device((0, .3, .4))
    rings = []
    for i, radius in enumerate((1.15, 1.45, 1.75)):
        pivot = root("orbit", (0, -.4, 1.4))
        make_ring(radius, .03, toon("gold"), pivot)
        make_ball((.15, .15, .15), ("red", "teal", "paper")[i], pivot, (0, 0, radius))
        move(pivot, "rotation_euler", 1, (.6 - .5 * i, 2.5 * i + 1, .5 * i - .4),
             max(beat, 2), (0, 0, 0))
        rings.append(pivot)
    light_rig()
    shoot(last, 6.8, 1.6)
    return [device, *rings]


def anim_shot17(last, beat):
    stage_room()
    who = make_person("purple", glasses=True)
    move(who, "location", 1, (0, .6, 0), beat, (0, -.3, 0))
    brow = part(who, "brow_r")
    home = brow.location.copy()
    move(brow, "location", beat, home, beat + 3, home + Vector((0, 0, .14)))
    light_rig()
    shoot(last, 3.1, 2.7)
    return [part(who, "head")]


def anim_shot18(last, beat):
    stage_room()
    maker = make_person("red", (-1.2, .3, 0), .9)
    make_box((3.0, 1.0, .9), "wood", location=(.3, -.3, .45))
    device = make_device((.45, -.4, .9))
    cloth = make_box((2.3, 1.2, 2.1), "purple", location=(.55, -.4, 1.95))
    move(cloth, "location", beat, (.55, -.4, 1.95), beat + 8, (3.8, -1.0, 5.0))
    move(cloth, "rotation_euler", beat, (0, 0, 0), beat + 8, (0, 1.6, .4))
    light_rig()
    shoot(last, 5.6, 2.0)
    return [part(maker, "head"), device]


def anim_shot19(last, beat):
    stage_room()
    make_box((2.0, 1.0, .9), "wood", location=(0, -.6, .45))
    device = make_device((0, -.7, .9))
    maker = make_person("red", (0, .6, .5), .9)
    watchers = [make_person(s, (x, .1, 0), .8) for s, x in (("teal", -1.8), ("purple", 1.8))]
    arm = part(maker, "arm_r")
    for f in range(1, last + 1, 3):
        key(arm, "rotation_euler", f, (0, math.radians(20 + 25 * math.sin(f / 1.5)), 0))
    for p in watchers:
        for name in ("eye_l", "eye_r"):
            pop(part(p, name), beat, 2.0)
    light_rig()
    shoot(last, 7.8, 2.0)
    return [device, *[part(p, "head") for p in watchers]]


def anim_shot20(last, beat):
    stage_sky()
    make_box((30, 6, 1), "sand", location=(0, 1, -.5))
    pedestal = make_box((1.1, .8, 1.2), "stone", location=(0, -.5, .6))
    for i, x in enumerate((-2.6, -1.3, 1.3, 2.4)):
        h = 1.3 + .4 * (i % 2)
        house = root("house", (x, 2, 0))
        make_box((1.0, .8, h), "stone", house, (0, 0, h / 2))
        make_box((1.15, .9, .25), "red", house, (0, 0, h + .1))
        vanish(house, beat)
        tower = root("tower", (x, 2, 0))
        th = 3.0 + .7 * (i % 3)
        make_box((.9, .8, th), "stone", tower, (0, 0, th / 2))
        make_box((1.1, .9, .3), "red", tower, (0, 0, th + .15))
        make_ball((.32, .06, .32), "paper", tower, (0, -.45, th - .5))
        make_box((.05, .03, .26), "dark", tower, (0, -.52, th - .38), 0)
        appear(tower, beat, .5)
    sun = make_ball((.45, .1, .45), "gold", location=(-3, 5, 4))
    for f in range(1, last + 1, 2):
        a = math.pi * (1 - (f * 4 / last) % 1)
        key(sun, "location", f, (3.2 * math.cos(a), 5, 2.5 + 3 * math.sin(a)))
    light_rig()
    shoot(last, 7, 2.2)
    return [pedestal]


def anim_shot21(last, beat):
    stage_room()
    maker = make_person("red", (-.6, .4, 0), .9)
    make_box((3.2, 1.0, .9), "wood", location=(0, -.3, .45))
    make_box((.1, .1, .8), "bronze", location=(1.0, -.4, 1.3))
    bulb = make_ball((.28, .28, .22), "gold", location=(1.0, -.4, 1.85))
    flame = make_ball((.13, .13, .2), "gold", location=(1.0, -.4, 2.2), outline=0)
    flame.data.materials[0] = flat("flame", "#ffd45a", 1.5)
    lamp = point_light("lamp", (.9, -1.2, 2.3), "#ffb24d", 140)
    for f, k in ((1, 1), (3, .5), (5, 1), (7, .4), (9, .9), (beat - 1, .8), (beat + 1, 0)):
        lamp.data.energy = 140 * k
        lamp.data.keyframe_insert("energy", frame=max(f, 1))
    vanish(flame, beat + 1)
    light_rig(sun=1.1, pool_watts=60)
    dim_scene(beat)
    shoot(last, 5.0, 2.0)
    return [part(maker, "head"), bulb]


def anim_shot22(last, beat):
    stage_underwater(last)
    maker = make_person("red", (-1.0, .4, .3), .7)
    plans = make_box((.9, .04, .7), "paper", location=(-.2, -.5, 2.3))
    for piece in (maker, plans):
        for o in [piece, *piece.children_recursive]:
            for f, hidden in ((1, False), (beat, True), (beat + 2, False), (beat + 4, True)):
                key(o, "hide_render", f, hidden)
                key(o, "hide_viewport", f, hidden)
    device = make_device((.4, -.4, 1.1))
    move(device, "location", beat, (.4, -.4, 1.1), last, (.4, -.4, .1))
    move(device, "rotation_euler", beat, (0, 0, 0), last, (0, .25, 0))
    light_rig()
    shoot(last, 5.0, 1.8)
    return [device]


# ---------------- performance: layered motion on top of each shot's keys ----------------
# How hard each shot's beat hits the characters (1 = a normal reaction).
MOOD = {2: 1.4, 3: 1.2, 4: 1.0, 6: .7, 9: 1.1, 10: 1.8, 13: 1.0, 14: .8, 17: 1.3,
        18: 1.4, 19: 1.3, 21: 1.0, 22: 1.2}
# shot: {person index in creation order: (left, right)} extra arm raise in degrees on the beat.
GESTURE = {
    2: {0: (35, 35)}, 3: {0: (120, 120)}, 6: {0: (40, 40), 1: (48, 48), 2: (40, 40)},
    9: {0: (0, 95)}, 13: {0: (35, 115)}, 17: {0: (0, 100)}, 18: {0: (10, 105)},
    19: {1: (65, 20), 2: (20, 65)}, 21: {0: (75, 75)}, 22: {0: (45, 45)},
}
WALKERS = {6}          # shots where people walk off after the beat


def ease_out_back(x, over=1.7):
    x = min(max(x, 0.0), 1.0) - 1
    return 1 + (over + 1) * x ** 3 + over * x ** 2


def spring(x):
    """Damped bounce that starts at 0: overshoot, then settle."""
    return math.exp(-x / 5.0) * math.sin(x * .75) if x > 0 else 0.0


def anticipate(x):
    """Small crouch in the six frames before the beat."""
    return math.sin((x + 6) / 6 * math.pi) if -6 < x < 0 else 0.0


def perform(n, last, beat):
    mood = MOOD.get(n, 1.0)
    for i, p in enumerate(PEOPLE):
        phase = i * 2.1 + n * .7
        bounce, hips, neck, face, brows = (part(p, k) for k in
                                           ("bounce", "hips", "neck", "face", "lift"))
        swings = (part(p, "swing_l"), part(p, "swing_r"))
        blinks = (part(p, "blink_l"), part(p, "blink_r"))
        raise_ = GESTURE.get(n, {}).get(i, (0, 0))
        for f in range(1, last + 1):
            t, x = (f - 1) / FPS, f - beat
            breathe = math.sin(t * 5.2 + phase)
            crouch = anticipate(x)
            hit, late = spring(x) * mood, spring(x - 2) * mood     # late = follow-through

            z = .16 * max(hit, 0) - .07 * crouch * mood
            if n in WALKERS and x >= 8:
                z += .13 * abs(math.sin((x - 8) * .55))
            key(bounce, "location", f, (0, 0, z))

            squash = .022 * breathe + .09 * hit - .08 * crouch
            key(hips, "scale", f, (1 - squash * .6, 1, 1 + squash))
            key(hips, "rotation_euler", f, (0, math.radians(2.5) * math.sin(t * 2.3 + phase), 0))

            tilt = 5 * math.sin(t * 3.1 + phase) + 2 * math.sin(t * 7.4 + phase) + 9 * late
            key(neck, "rotation_euler", f, (0, math.radians(tilt), 0))
            key(neck, "location", f, (0, 0, 2.15 + .03 * math.sin(t * 5.2 + phase - .9)
                                      + .07 * late - .05 * crouch))
            # features drift inside the head, which reads as a small head turn
            key(face, "location", f, (.05 * math.sin(t * 1.9 + phase), 0,
                                      .02 * math.sin(t * 3.1 + phase)))
            key(brows, "location", f, (0, 0, .09 * ease_out_back(x / 5) * min(mood, 1.3)
                                       if x > 0 else -.035 * crouch))
            closed = (f + int(phase * 11)) % 46 < 2 or -3 <= x < -1
            for b in blinks:
                key(b, "scale", f, (1, 1, .12 if closed else 1))

            for side, swing, extra in zip((1, -1), swings, raise_):
                # side: positive Y rotation swings the left arm outward, negative the right
                sway = 7 * math.sin(t * 4.1 + phase + side) + 16 * spring(x - 3) * mood
                lift = extra * ease_out_back((x + 1) / 7) if x > -1 else -8 * crouch
                key(swing, "rotation_euler", f, (0, side * math.radians(sway + lift), 0))


# ---------------- camera direction ----------------
# zoom: start -> end. punch: extra zoom snapped in on the beat. x / z: pan from -> to,
# as a fraction of the frame width. shake: impact strength on the beat.
CAMERA = {
    1:  dict(zoom=(.90, 1.10), punch=.14, x=(-.05, .02), z=(.05, 0), shake=.006),
    2:  dict(zoom=(1.00, 1.08), punch=.16, x=(.03, -.02)),
    3:  dict(zoom=(1.25, .98), punch=.08, x=(-.09, .05), z=(.08, -.02)),
    4:  dict(zoom=(1.02, 1.10), punch=.12, z=(-.04, .03), shake=.010),
    5:  dict(zoom=(.95, 1.05), punch=.18, z=(.07, 0), shake=.026),
    6:  dict(zoom=(1.18, .95), x=(.06, -.05)),
    7:  dict(zoom=(1.00, 1.10), punch=.16, x=(-.03, .03), shake=.018),
    8:  dict(zoom=(1.16, 1.00), punch=.10, x=(.05, -.03), z=(.06, -.01)),
    9:  dict(zoom=(.95, 1.10), punch=.20, x=(-.04, .01)),
    10: dict(zoom=(1.12, .94), punch=.24, shake=.022),
    11: dict(zoom=(.96, 1.08), punch=.20, shake=.022),
    12: dict(zoom=(1.30, 1.00), punch=.12, x=(.07, -.03), z=(.05, 0), shake=.012),
    13: dict(zoom=(.92, 1.08), punch=.14, z=(-.08, .04), shake=.008),
    14: dict(zoom=(1.00, 1.10), punch=.12, x=(-.07, .04)),
    15: dict(zoom=(1.02, 1.14), punch=.08, z=(-.09, .02)),
    16: dict(zoom=(1.28, .96), punch=.10, x=(-.05, .04), z=(-.04, .02)),
    17: dict(zoom=(.92, 1.16), punch=.16, x=(.02, 0)),
    18: dict(zoom=(1.20, 1.00), punch=.18, x=(-.08, .03), shake=.012),
    19: dict(zoom=(1.00, 1.08), punch=.14, x=(.08, -.06)),
    20: dict(zoom=(1.22, .94), punch=.08, z=(-.14, .05), shake=.010),
    21: dict(zoom=(1.00, 1.12), punch=.10, shake=.012),
    22: dict(zoom=(1.14, .92), x=(.03, -.03), z=(.06, -.05)),
}


def smooth(a):
    a = min(max(a, 0.0), 1.0)
    return a * a * (3 - 2 * a)


def animate_camera(n, last, beat):
    spec = CAMERA[n]
    cam, target = CAM["cam"], CAM["target"]
    offset = cam.location.copy() - target
    width = CAM["distance"] * 24 / 55 * 9 / 16          # frame width at the target
    z0, z1 = spec["zoom"]
    for f in range(1, last + 1):
        u, x = (f - 1) / max(last - 1, 1), f - beat
        travel = .65 * u + .35 * smooth(u)             # never fully parks
        zoom = z0 + (z1 - z0) * travel
        if x >= -1:
            zoom += spec.get("punch", 0) * ease_out_back((x + 1) / 5, 2.2)
        px, pz = (spec.get(k, (0, 0)) for k in ("x", "z"))
        px = px[0] + (px[1] - px[0]) * smooth(u)
        pz = pz[0] + (pz[1] - pz[0]) * smooth(u)
        # faint handheld float, plus a decaying shake on impacts
        px += .004 * math.sin(f * .21 + n)
        pz += .003 * math.sin(f * .29)
        if x >= 0:
            amp = spec.get("shake", 0) * math.exp(-x / 3.5)
            px += amp * math.sin(x * 2.9)
            pz += amp * math.cos(x * 3.7)
        key(cam, "location", f, target + offset * (1 / zoom) + Vector((px * width, 0, pz * width)))


def bounds(subject):
    """Screen rectangle (x0, x1, y0, y1) of a subject's visible geometry, or None."""
    sc = bpy.context.scene
    pts = [world_to_camera_view(sc, sc.camera, o.matrix_world @ Vector(c))
           for o in [subject, *subject.children_recursive]
           if o.type in {"MESH", "FONT"} and not getattr(o, "hide_render", False)
           for c in o.bound_box]
    if not pts:
        return None
    return (min(p.x for p in pts), max(p.x for p in pts),
            min(p.y for p in pts), max(p.y for p in pts))


def fit_safe(subjects, last, passes=8):
    """Ease the camera back or across wherever a move pushes a subject out of bounds."""
    sc = bpy.context.scene
    cam, target = sc.camera, CAM["target"]
    for _ in range(passes):
        base, need = [], []
        for f in range(1, last + 1):
            sc.frame_set(f)
            bpy.context.view_layer.update()
            here = cam.location.copy()
            base.append(here)
            boxes = [b for b in map(bounds, subjects) if b]
            back, dx, dz = 1.0, 0.0, 0.0
            if boxes:
                x0, x1 = min(b[0] for b in boxes), max(b[1] for b in boxes)
                y0, y1 = min(b[2] for b in boxes), max(b[3] for b in boxes)
                back = max(1.0, (x1 - x0) / .76, (y1 - y0) / .68)
                view_h = abs(here.y - target.y) * 24 / 55
                view_w = view_h * 9 / 16
                if x1 > .81:
                    dx = (x1 - .81) * view_w
                elif x0 < .04:
                    dx = (x0 - .04) * view_w
                if y1 > .96:
                    dz = (y1 - .96) * view_h
                elif y0 < .27:
                    dz = (y0 - .27) * view_h
            need.append((back, dx, dz))
        if all(b == 1.0 and dx == 0 and dz == 0 for b, dx, dz in need):
            return
        for f in range(1, last + 1):
            # widen each correction over neighbouring frames so it eases rather than pops
            near = need[max(f - 5, 0):f + 4]
            back = sum(n_[0] for n_ in near) / len(near)
            back = max(back, need[f - 1][0])
            # a frame that needs a fix gets exactly its own; neighbours ease toward it
            dx = need[f - 1][1] or sum(n_[1] for n_ in near) / len(near)
            dz = need[f - 1][2] or sum(n_[2] for n_ in near) / len(near)
            loc = target + (base[f - 1] - target) * back + Vector((dx, 0, dz))
            key(cam, "location", f, loc)


SHOTS = {n: globals()[f"anim_shot{n:02d}"] for n in sorted(TIMING)}


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("shot", help="shot01 ... shot22, or all")
    ap.add_argument("--out", default="frames")
    ap.add_argument("--still", type=int, help="render only this frame, as a test")
    args = ap.parse_args(argv)
    shot_arg = args.shot.strip().lower()
    names = list(SHOTS) if shot_arg == "all" else [int(shot_arg.removeprefix("shot"))]
    out = os.path.abspath(args.out)
    for n in names:
        if n not in SHOTS:
            sys.exit(f"shot{n:02d} has no scene yet; built: {sorted(SHOTS)}")
        last, beat = shot_frames(n)
        sc = reset_scene(fps=FPS)
        sc.frame_start, sc.frame_end = 1, last
        PEOPLE.clear()
        CAM.clear()
        subjects = SHOTS[n](last, beat)
        perform(n, last, beat)
        animate_camera(n, last, beat)
        fit_safe(subjects, last)
        for f in sorted({min(beat + 6, last), last}):
            sc.frame_set(f)
            print(f"shot{n:02d} frame {f}")
            check_safe(*subjects)
        sc.render.image_settings.file_format = "PNG"
        if args.still:
            sc.frame_set(args.still)
            sc.render.filepath = os.path.join(out, f"shot{n:02d}_{args.still:04d}.png")
            bpy.ops.render.render(write_still=True)
        else:
            sc.render.filepath = os.path.join(out, f"shot{n:02d}_####")
            bpy.ops.render.render(animation=True)


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else ["all"])