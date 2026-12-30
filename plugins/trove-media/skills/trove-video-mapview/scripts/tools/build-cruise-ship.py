"""Build Trove's original Oasis-class-inspired cruise ship as a small GLB.

Run with Blender in background mode:
    blender -b --python scripts/tools/build-cruise-ship.py -- assets/models/oasis-class-cruise-ship.glb

The design uses generic cruise-ship features: a wide lofted hull, stacked balcony
decks, an open central park, twin stacks, lifeboats and a stern theatre. It carries
no shipping line's name, logo or proprietary model geometry. The generated asset is
covered by Trove's repository licence.
"""
import math
import os
import sys
from pathlib import Path

import bpy


def srgb(hex_colour):
    value = hex_colour.lstrip("#")
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)


def material(name, colour, roughness=0.45, metallic=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    surface = mat.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = (*srgb(colour), 1)
    surface.inputs["Roughness"].default_value = roughness
    surface.inputs["Metallic"].default_value = metallic
    return mat


def add_box(name, location, size, mat, bevel=0.0):
    bpy.ops.mesh.primitive_cube_add(location=location)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(mat)
    if bevel:
        modifier = obj.modifiers.new("Soft edges", "BEVEL")
        modifier.width = bevel
        modifier.segments = 2
    return obj


def add_cylinder(name, location, radius, depth, mat, vertices=16):
    bpy.ops.mesh.primitive_cylinder_add(vertices=vertices, radius=radius, depth=depth, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.data.materials.append(mat)
    for polygon in obj.data.polygons:
        polygon.use_smooth = True
    return obj


def add_ellipsoid(name, location, size, mat, segments=14, rings=8):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=rings, radius=1, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.scale = size
    obj.data.materials.append(mat)
    for polygon in obj.data.polygons:
        polygon.use_smooth = True
    return obj


def hull_stations():
    # Stern to bow, in Blender metres. +Y becomes -Z in glTF, so the bow points forward.
    return [
        (-3.10, 0.30), (-3.03, 0.42), (-2.88, 0.49), (-2.55, 0.51),
        (-1.90, 0.51), (-1.10, 0.51), (-0.20, 0.51), (0.70, 0.51),
        (1.45, 0.50), (1.95, 0.48), (2.35, 0.44), (2.67, 0.37),
        (2.92, 0.28), (3.12, 0.17), (3.25, 0.075), (3.31, 0.018),
    ]


def add_hull(white, navy):
    vertices, faces, material_indices = [], [], []
    stations = hull_stations()
    ring_size = 8
    for y, beam in stations:
        rise = max(0.0, (y - 2.15) * 0.19)
        keel = 0.015 + rise
        shoulder = 0.22 + rise * 0.55
        deck = 0.47 + rise * 0.35
        ring = [
            (-beam, y, deck), (-beam, y, shoulder), (-beam * 0.76, y, keel + 0.055),
            (-beam * 0.32, y, keel), (beam * 0.32, y, keel), (beam * 0.76, y, keel + 0.055),
            (beam, y, shoulder), (beam, y, deck),
        ]
        vertices.extend(ring)
    for station in range(len(stations) - 1):
        a, b = station * ring_size, (station + 1) * ring_size
        for edge in range(ring_size):
            nxt = (edge + 1) % ring_size
            face = (a + edge, a + nxt, b + nxt, b + edge)
            faces.append(face)
            mean_z = sum(vertices[index][2] for index in face) / 4
            material_indices.append(1 if mean_z < 0.165 else 0)
    faces.append(tuple(range(ring_size - 1, -1, -1)))
    material_indices.append(0)
    last = (len(stations) - 1) * ring_size
    faces.append(tuple(last + i for i in range(ring_size)))
    material_indices.append(0)

    mesh = bpy.data.meshes.new("Lofted hull mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(white)
    mesh.materials.append(navy)
    mesh.update()
    for polygon, index in zip(mesh.polygons, material_indices):
        polygon.material_index = index
        polygon.use_smooth = True
    hull = bpy.data.objects.new("Lofted white hull and navy waterline", mesh)
    bpy.context.collection.objects.link(hull)
    return hull


def build_ship(output):
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for block in (bpy.data.meshes, bpy.data.curves, bpy.data.materials):
        for item in list(block):
            if item.users == 0:
                block.remove(item)

    white = material("Hull and decks | warm white", "#F4F7FA", 0.34)
    navy = material("Lower hull | ocean navy", "#17395B", 0.3, 0.08)
    glass = material("Balcony and bridge glass", "#1C6A8E", 0.16, 0.22)
    dark_glass = material("Deep recess glass", "#0D344B", 0.2, 0.12)
    park = material("Central Park planting", "#467A4B", 0.86)
    leaf = material("Central Park trees", "#2D643B", 0.82)
    pool = material("Pool water", "#1CB4D0", 0.13, 0.08)
    amber = material("Lifeboat safety orange", "#EA8B32", 0.38)
    gold = material("Warm metal accents", "#C99743", 0.28, 0.65)
    deck = material("Promenade teak", "#A8794E", 0.72)
    stage = material("Aqua theatre water and glass", "#164F70", 0.18, 0.16)

    created = [add_hull(white, navy)]

    # Two long superstructure sides leave the open Central Park canyon between them.
    for side, label in ((-1, "port"), (1, "starboard")):
        outer = side * 0.43
        inner = side * 0.21
        created.append(add_box(
            f"{label} stacked superstructure", (side * 0.32, -0.42, 0.965), (0.22, 4.24, 1.01), white, 0.025
        ))
        for index, z in enumerate((0.585, 0.735, 0.885, 1.035, 1.185, 1.335)):
            created.append(add_box(
                f"{label} outer balcony glass {index + 1}", (outer + side * 0.008, -0.42, z), (0.014, 4.08, 0.073), glass
            ))
            created.append(add_box(
                f"{label} park-facing glass {index + 1}", (inner - side * 0.006, -0.48, z), (0.012, 3.65, 0.067), glass
            ))
        for index in range(19):
            y = -2.42 + index * 0.224
            created.append(add_box(
                f"{label} balcony divider {index + 1}", (outer + side * 0.016, y, 0.965), (0.018, 0.024, 0.91), white
            ))
        # Hull portholes below the balcony stack.
        for index in range(14):
            y = -2.15 + index * 0.31
            created.append(add_box(
                f"{label} hull window {index + 1}", (side * 0.516, y, 0.34), (0.014, 0.105, 0.052), dark_glass
            ))
        # Lifeboats hang just outside the hull at promenade level.
        for index in range(9):
            y = -2.02 + index * 0.47
            created.append(add_ellipsoid(
                f"{label} lifeboat {index + 1}", (side * 0.535, y, 0.405), (0.062, 0.205, 0.052), amber
            ))

    # Forward bridge and stepped decks close the canyon and taper toward the bow.
    created.extend([
        add_box("Forward bridge block", (0, 1.82, 0.97), (0.86, 0.52, 1.02), white, 0.04),
        add_box("Forward bridge glazing", (0, 2.088, 1.23), (0.76, 0.018, 0.13), glass),
        add_box("Upper forward deck", (0, 2.17, 0.825), (0.73, 0.42, 0.73), white, 0.035),
        add_box("Forward terrace", (0, 2.38, 0.69), (0.56, 0.30, 0.46), white, 0.03),
        add_box("Bow sun deck", (0, 2.55, 0.59), (0.39, 0.21, 0.23), white, 0.025),
        add_box("Aft promenade closure", (0, -2.72, 0.62), (0.88, 0.32, 0.31), white, 0.035),
    ])

    # Twin exhaust stacks rise from the open aft deck.
    for side, label in ((-1, "port"), (1, "starboard")):
        x = side * 0.155
        created.append(add_cylinder(f"{label} exhaust stack", (x, -2.02, 1.755), 0.118, 0.55, white))
        created.append(add_cylinder(f"{label} navy stack cap", (x, -2.02, 2.055), 0.124, 0.075, navy))
        created.append(add_cylinder(f"{label} stack accent band", (x, -2.02, 1.83), 0.121, 0.038, gold))

    # Central Park floor and trees, visible from the high camera.
    created.append(add_box("Central Park garden", (0, -0.39, 0.492), (0.33, 1.65, 0.035), park))
    for index, y in enumerate((-0.98, -0.66, -0.34, -0.02, 0.30)):
        x = 0.065 if index % 2 else -0.065
        created.append(add_cylinder(f"Tree trunk {index + 1}", (x, y, 0.55), 0.012, 0.12, deck, 8))
        created.append(add_ellipsoid(f"Tree crown {index + 1}", (x, y, 0.65), (0.055, 0.055, 0.072), leaf, 12, 7))

    # Boardwalk, pools, sports deck and AquaTheatre give the roof its Oasis-like character.
    created.extend([
        add_box("Boardwalk timber deck", (0, -1.52, 0.485), (0.31, 0.52, 0.03), deck),
        add_box("Main pool port", (-0.32, 0.56, 1.51), (0.135, 0.58, 0.018), pool),
        add_box("Main pool starboard", (0.32, 0.44, 1.51), (0.135, 0.50, 0.018), pool),
        add_box("Sports court", (0.32, -1.34, 1.51), (0.145, 0.56, 0.02), stage),
        add_box("Sports court centre line", (0.32, -1.34, 1.523), (0.145, 0.012, 0.006), white),
        add_box("Aqua theatre stage", (0, -2.34, 0.50), (0.35, 0.37, 0.05), stage, 0.025),
        add_box("Aqua theatre backdrop", (0, -2.53, 0.73), (0.42, 0.035, 0.46), dark_glass, 0.015),
    ])
    for side, label in ((-1, "port"), (1, "starboard")):
        created.append(add_box(f"{label} theatre tower", (side * 0.19, -2.36, 0.75), (0.055, 0.08, 0.50), white, 0.015))
        created.append(add_cylinder(f"{label} whirlpool", (side * 0.31, 0.05, 1.525), 0.045, 0.025, pool, 12))

    root = bpy.data.objects.new("CruiseShip_OasisInspired_Original", None)
    bpy.context.collection.objects.link(root)
    for obj in created:
        obj.parent = root
    root["description"] = "Original generic Oasis-class-inspired cruise ship for Trove map videos"
    root["license"] = "MIT, Trove project"
    root["trademarks"] = "No shipping line names, logos or proprietary geometry"
    root["units"] = "normalized on load, bow faces -Z in glTF"

    bpy.ops.object.select_all(action="DESELECT")
    root.select_set(True)
    for obj in created:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = root

    output.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(output), export_format="GLB", use_selection=True, export_apply=True,
        export_yup=True, export_extras=True, export_cameras=False, export_lights=False,
    )
    print(f"Wrote {output} with {len(created)} original meshes")


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(args) != 1:
        raise SystemExit("Pass one output .glb path after --")
    build_ship(Path(args[0]).resolve())
