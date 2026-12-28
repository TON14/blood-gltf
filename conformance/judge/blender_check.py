#!/usr/bin/env python3
"""Optional Blender import/bbox/render parity check (original vs blood-gltf round-trip)."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import numpy as np

TEST_MODEL_RELS = [
    ("OrientationTest", "OrientationTest/glTF-Binary/OrientationTest.glb"),
    ("NegativeScaleTest", "NegativeScaleTest/glTF-Binary/NegativeScaleTest.glb"),
    ("TextureCoordinateTest", "TextureCoordinateTest/glTF-Binary/TextureCoordinateTest.glb"),
    ("MultiUVTest", "MultiUVTest/glTF-Binary/MultiUVTest.glb"),
    ("VertexColorTest", "VertexColorTest/glTF-Binary/VertexColorTest.glb"),
    ("DamagedHelmet", "DamagedHelmet/glTF-Binary/DamagedHelmet.glb"),
    ("AlphaBlendModeTest", "AlphaBlendModeTest/glTF-Binary/AlphaBlendModeTest.glb"),
    ("SheenChair", "SheenChair/glTF-Binary/SheenChair.glb"),
    ("InterpolationTest", "InterpolationTest/glTF-Binary/InterpolationTest.glb"),
    ("CesiumMan", "CesiumMan/glTF-Binary/CesiumMan.glb"),
]

BLENDER_SCRIPT = r"""
import bpy, json, sys
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
model_path = argv[0]
out_json = argv[1]
out_png = argv[2] if len(argv) >= 3 else ""

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=model_path)

meshes = [o for o in bpy.context.scene.objects if o.type == 'MESH']
verts = sum(len(o.data.vertices) for o in meshes)
polys = sum(len(o.data.polygons) for o in meshes)
mats = len(bpy.data.materials)
anims = len(bpy.data.actions)

pts = []
for o in meshes:
    for corner in o.bound_box:
        pts.append(o.matrix_world @ Vector(corner))
if pts:
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
else:
    lo = [0.0, 0.0, 0.0]
    hi = [0.0, 0.0, 0.0]

if out_png:
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x = 256
    scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'TEXTURE'
    scene.render.filepath = out_png
    center = Vector([(lo[i] + hi[i]) * 0.5 for i in range(3)])
    size = max([hi[i] - lo[i] for i in range(3)] + [0.1])
    cam_data = bpy.data.cameras.new("Cam")
    cam_obj = bpy.data.objects.new("Cam", cam_data)
    scene.collection.objects.link(cam_obj)
    cam_obj.location = center + Vector((size * 1.8, -size * 2.2, size * 1.2))
    direction = center - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
    scene.camera = cam_obj
    bpy.ops.render.render(write_still=True)

with open(out_json, "w") as f:
    json.dump({"meshes": len(meshes), "verts": verts, "polys": polys, "materials": mats, "actions": anims, "lo": lo, "hi": hi}, f)
"""


def run_blender(model_path: str, json_out: str, png_out: str = ""):
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as tf:
        tf.write(BLENDER_SCRIPT)
        script_p = tf.name
    try:
        args = ["blender", "--background", "--python", script_p, "--", model_path, json_out]
        if png_out:
            args.append(png_out)
        r = subprocess.run(args, capture_output=True, text=True, timeout=60)
        if r.returncode != 0 or not os.path.exists(json_out):
            return None, f"rc={r.returncode} stderr={r.stderr[-300:]}"
        with open(json_out, "r", encoding="utf-8") as f:
            return json.load(f), ""
    finally:
        if os.path.exists(script_p):
            os.unlink(script_p)


def main() -> None:
    ap = argparse.ArgumentParser(description="Optional Blender round-trip parity check.")
    ap.add_argument("--blood-cli", required=True)
    ap.add_argument("--samples-dir", required=True, help="Path to glTF-Sample-Assets/Models")
    ap.add_argument("--render-diff", action="store_true")
    ap.add_argument("--e2e-glb", type=str, default=None)
    ap.add_argument("--out-json", default=None)
    args = ap.parse_args()

    if args.render_diff:
        from PIL import Image  # noqa: PLC0415

    results = []
    fails = 0
    with tempfile.TemporaryDirectory() as tmp:
        if args.e2e_glb:
            print(f"=== Blender E2E Consumer Import: {args.e2e_glb} ===")
            info, err = run_blender(args.e2e_glb, os.path.join(tmp, "e2e.json"))
            ok = False
            if not info:
                print("  FAIL:", err)
                fails += 1
            else:
                ok = info["meshes"] >= 1 and info["verts"] == 24 and info["polys"] == 12 and info["actions"] >= 1
                print(f"  {'PASS' if ok else 'FAIL'} {info}")
                if not ok:
                    fails += 1
            results.append({"name": "e2e_consumer", "ok": ok, "info": info, "err": err})

        print(f"\n=== Blender Round-Trip Parity ({len(TEST_MODEL_RELS)} models, render_diff={args.render_diff}) ===")
        for name, rel in TEST_MODEL_RELS:
            orig_p = os.path.join(args.samples_dir, rel)
            if not os.path.isfile(orig_p):
                print(f"  FAIL {name}: missing sample {orig_p}")
                fails += 1
                continue
            rt_p = os.path.join(tmp, f"{name}_rt.glb")
            try:
                r = subprocess.run([args.blood_cli, orig_p, rt_p], capture_output=True, text=True, timeout=60)
            except subprocess.TimeoutExpired:
                print(f"  FAIL {name}: blood rt timed out")
                fails += 1
                continue
            if r.returncode != 0 or not os.path.exists(rt_p):
                print(f"  FAIL {name}: blood rt failed rc={r.returncode}")
                fails += 1
                continue
            j1, p1 = os.path.join(tmp, f"{name}_o.json"), os.path.join(tmp, f"{name}_o.png") if args.render_diff else ""
            j2, p2 = os.path.join(tmp, f"{name}_r.json"), os.path.join(tmp, f"{name}_r.png") if args.render_diff else ""
            info1, e1 = run_blender(orig_p, j1, p1)
            info2, e2 = run_blender(rt_p, j2, p2)
            if not info1 or not info2:
                print(f"  FAIL {name}: blender error e1={e1} e2={e2}")
                fails += 1
                continue
            geo_ok = (info1["meshes"], info1["verts"], info1["polys"], info1["materials"], info1["actions"]) == (
                info2["meshes"], info2["verts"], info2["polys"], info2["materials"], info2["actions"],
            )
            bb_err = max(abs(a - b) for a, b in zip(info1["lo"] + info1["hi"], info2["lo"] + info2["hi"]))
            mae = None
            diff_px = None
            if args.render_diff:
                im1 = np.asarray(Image.open(p1).convert("RGB"), dtype=np.float64)
                im2 = np.asarray(Image.open(p2).convert("RGB"), dtype=np.float64)
                d = np.abs(im1 - im2)
                mae = float(d.mean())
                diff_px = int((d.max(axis=2) > 1.0).sum())
            ok = geo_ok and bb_err <= 1e-4 and (mae is None or mae <= 1.0)
            if not ok:
                fails += 1
            extra = f" mae={mae:.4f} diff_px={diff_px}" if mae is not None else ""
            print(f"  {'PASS' if ok else 'FAIL'} {name:24s} meshes={info1['meshes']} verts={info1['verts']} bb_err={bb_err:.2e}{extra}")
            results.append({"name": name, "ok": ok, "bb_err": bb_err, "mae": mae, "diff_px": diff_px, "orig": info1, "rt": info2})

    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print("Wrote:", args.out_json)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
