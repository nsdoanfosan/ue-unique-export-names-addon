"""Run in Blender to check explicit glass assignment and ordinary material exports."""
import bpy

from ue_unique_export_names_addon.unreal_material_json import _material_json_entry


def expect_rejected(mat):
    try:
        _material_json_entry(mat, 3, {})
    except ValueError:
        return
    raise AssertionError(f"Invalid glass settings accepted for {mat.name}")


path = "/Game/Material/Glass/MI_OpticalPane_01"
key = "unreal_glass_material_path"
mat = bpy.data.materials.new("M_OpticalPane_01")
image = bpy.data.images.new("T_Window_01_Color", width=1, height=1)
try:
    image.filepath = "//T_Window_01_Color.png"
    maps = {mat: {"BaseColor": image}}
    mat.surface_render_method = "DITHERED"
    opaque = _material_json_entry(mat, 3, maps)
    assert not opaque["translucent"] and "material_instance_path" not in opaque
    mat[key] = path
    expect_rejected(mat)
    del mat[key]

    mat.surface_render_method = "BLENDED"
    ordinary = _material_json_entry(mat, 3, maps)
    assert ordinary["translucent"] and "material_instance_path" not in ordinary
    assert ordinary["textures"]
    mat[key] = path
    assert _material_json_entry(mat, 3, maps) == {
        "name": mat.name, "slot_name": mat.name, "slot_index": 3,
        "master_preset": "prop", "material_instance_path": path,
        "create_if_missing": False, "manage_existing_material_instance": False,
        "material_instance_ownership": "external", "translucent": True,
        "textures": [], "layers": [],
    }
    for bad_path in ("../MI_Invalid", "/Game/Glass/MI_Bad Name", "/Game/Glass/M_NotInstance"):
        mat[key] = bad_path
        expect_rejected(mat)
    mat[key] = path
    flag = "unreal_manage_existing_material_instance"
    mat[flag] = "false"
    assert _material_json_entry(mat, 3, maps)["manage_existing_material_instance"] is False
    mat[flag] = "invalid"
    expect_rejected(mat)
    del mat[flag]
    for other, value in (
        ("unreal_existing_material_instance", path),
        ("unreal_manage_existing_material_instance", True),
        ("unreal_generated_material_name", "M_Different_01"),
        ("unreal_instance_profile", "foliage"),
    ):
        mat[other] = value
        expect_rejected(mat)
        del mat[other]
    original = mat.name
    mat.name = "M_Gemstone_01"
    expect_rejected(mat)
    mat.name = original
    del mat[key]
    assert _material_json_entry(mat, 3, maps) == ordinary
finally:
    bpy.data.materials.remove(mat)
    bpy.data.images.remove(image)

print("GLASS_HANDOFF_SMOKE_OK")
