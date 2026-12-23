import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import bpy

from .constants import PAINTER_ROLE_NAMES, SURFACE_LAYER_PARAM_BY_ROLE, TEXTURE_PREFIX
from .contract import pipeline_contract, speedtree_handoff_contract
from .gpro import effective_material_slot_entries
from .naming import image_disk_path
from .utils import clean_token


HAIR_TEXTURE_ROOT = Path(
    r"D:\OneDrive\Forestportfolio\Characters\MainCharacter\03_Hair\texture"
)
HAIR_TEXTURE_SET_BY_MATERIAL = {
    "ht_default_material": "Hair_Long_01",
    "m_ht_default_material_01": "Hair_Long_01",
    "m_ht_default_material_blow_01": "Hair_Blow_01",
    "m_ht_default_material_short_01": "Hair_Short_01",
    "m_ht_default_material_short_02": "Hair_Short_02",
}
HAIR_TEXTURE_SUFFIXES = {
    "Flow Map": "flow",
    "IRD Map": "IRD",
    "ORM Map": "ORM",
    "Opacity Map": "Opacity",
}
HTUE_CONTRACT_PROPERTY = "htue_contract_json"
HTUE_CONTRACT_SCHEMA = "htue.material.v3"
HTUE_CONTRACT_VERSION = 3
TREE_PART_ALIASES = {
    "leaf": "leaf",
    "leaves": "leaf",
    "foliage": "leaf",
    "cluster": "leaf",
    "branch": "branch",
    "branches": "branch",
    "twig": "branch",
    "twigs": "branch",
    "stem": "branch",
    "stems": "branch",
    "bark": "bark",
    "trunk": "bark",
    "stump": "bark",
}
TREE_PART_NAME_TOKENS = {
    "leaf": {"leaf", "leaves", "foliage", "cluster"},
    "branch": {"branch", "branches", "twig", "twigs", "stem", "stems"},
    "bark": {"bark", "trunk", "stump"},
}
TREE_SHADING_ALIASES = {
    "wood": "wood",
    "opaque": "wood",
    "foliage": "foliage",
    "subsurface": "foliage",
    "sss": "foliage",
    "stem": "stem",
    "wrap": "stem",
}
TREE_LAYER_PARENT_BY_PART = {
    "bark": "/Game/Material/Tree/AssetTree/Master/MaterialLayer/MY_Tree_Bark",
    "branch": "/Game/Material/Tree/AssetTree/Master/MaterialLayer/MY_Tree_Branch",
    "leaf": "/Game/Material/Tree/AssetTree/Master/MaterialLayer/MY_Tree_Leaf",
}
TREE_LAYER_INSTANCE_FOLDER = "/Game/Material/Tree/AssetTree/MYI"
TREE_IGNORED_TEXTURE_PARAMS = {
    "transmission",
}
TREE_BASE_COLOR_SUFFIXES = (
    "_base_color",
    "_basecolor",
    "_albedo",
    "_diffuse",
    "_color",
)
TREE_SUBSURFACE_SOURCE_SUFFIXES = (
    "_subsurface",
    "_subsurfacecolor",
    "_translucency",
)
TREE_OPACITY_SOURCE_SUFFIXES = (
    "_opacity",
    "_opacitymap",
    "_alpha",
)
UNREAL_INSTANCE_PROFILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")


def _normalized_tree_part(value):
    contract_api = speedtree_handoff_contract()
    if contract_api is not None:
        return contract_api.normalize_tree_part(value)
    return TREE_PART_ALIASES.get(str(value or "").strip().casefold())


def _unreal_instance_profile(mat):
    profile = str(mat.get("unreal_instance_profile") or "").strip()
    if not profile:
        return ""
    contract_api = speedtree_handoff_contract()
    if contract_api is not None:
        try:
            return contract_api.normalize_instance_profile(profile)
        except ValueError as exc:
            raise ValueError(
                f"Material '{mat.name}' has an invalid "
                f"unreal_instance_profile: {profile!r}. {exc}"
            ) from exc
    if not UNREAL_INSTANCE_PROFILE_RE.fullmatch(profile):
        raise ValueError(
            f"Material '{mat.name}' has an invalid unreal_instance_profile: "
            f"{profile!r}. Use one key made of letters, numbers, '_' or '-'."
        )
    return profile.casefold()


def _tree_name_tokens(material_name):
    return {
        token
        for token in re.split(r"[^a-z0-9]+", clean_token(material_name).casefold())
        if token
    }


def tree_part_for_material(mat):
    explicit_value = mat.get("unreal_tree_part")
    contract_api = speedtree_handoff_contract()
    if contract_api is not None:
        return contract_api.classify_tree_part(
            mat.name,
            explicit=str(explicit_value or ""),
        )

    explicit_part = _normalized_tree_part(explicit_value)
    if explicit_part:
        return explicit_part

    name_tokens = _tree_name_tokens(mat.name)
    # Leaf-atlas scope wins over a subgroup label.  Materials such as
    # ``M_leaf_parsley_atlas_02_stem`` and ``M_leaf_*_twig`` use the same leaf
    # UV/translucency contract even though their object collection says stem.
    for tree_part in ("leaf", "branch", "bark"):
        matched = bool(name_tokens.intersection(TREE_PART_NAME_TOKENS[tree_part]))
        if tree_part == "branch":
            matched = matched or any(
                token.endswith(("branch", "twig"))
                for token in name_tokens
            )
        if matched:
            return tree_part
    return None


def tree_shading_for_material(mat, tree_part=None):
    explicit_value = (
        mat.get("unreal_tree_shading")
        or mat.get("unreal_tree_master_variant")
        or ""
    )
    contract_api = speedtree_handoff_contract()
    if contract_api is not None:
        return contract_api.classify_tree_shading(
            mat.name,
            explicit=str(explicit_value),
            tree_part=tree_part,
        )

    explicit = TREE_SHADING_ALIASES.get(
        str(explicit_value).strip().casefold()
    )
    if explicit:
        return explicit

    tree_part = tree_part or tree_part_for_material(mat)
    if tree_part == "leaf":
        return "foliage"
    name_tokens = _tree_name_tokens(mat.name)
    if name_tokens.intersection({"stem", "stems"}):
        return "stem"
    return "wood"


def first_slot_index_for_material(objects, material):
    for obj in objects:
        for slot_index, mat, _location in effective_material_slot_entries(obj):
            if mat == material:
                return slot_index
    return 0


def is_translucent_material(mat):
    """블렌더 머티리얼이 반투명인지 판정. EEVEE Next(4.2+)와 구버전 모두 대응.
    언리얼 파이프라인이 이 플래그를 보고 해당 메쉬의 Nanite 를 끈다."""
    # Blender 4.2+ (EEVEE Next): surface_render_method ∈ {'DITHERED', 'BLENDED'}
    method = getattr(mat, "surface_render_method", None)
    if method is not None:
        return method == "BLENDED"
    # 구버전: blend_method ∈ {'OPAQUE','CLIP','HASHED','BLEND'}
    legacy = getattr(mat, "blend_method", "OPAQUE")
    return legacy in {"BLEND", "HASHED"}


def surface_layer_param_for_role(role):
    return SURFACE_LAYER_PARAM_BY_ROLE.get(role, role)


def is_layerblend_material_name(material_name):
    return clean_token(material_name).lower().startswith("m_layerblend_")


def is_hair_material_name(material_name):
    name = clean_token(material_name).lower()
    return name == "ht_default_material" or name.startswith("m_ht_")


def _hair_shader_node(mat):
    if not mat.use_nodes or not mat.node_tree:
        return None
    required = {
        "Base Color",
        "Root Color",
        "Root Color Mix Factor",
        "Tip Color",
        "Tip Color Mix Factor",
        "Factor [Map]",
    }
    for node in mat.node_tree.nodes:
        if node.bl_idname != "ShaderNodeGroup" or not node.node_tree:
            continue
        if required.issubset({socket.name for socket in node.inputs}):
            return node
    return None


def _hair_socket_value(node, name, fallback):
    socket = node.inputs.get(name) if node else None
    if socket is None:
        return fallback
    value = socket.default_value
    if hasattr(value, "__len__") and not isinstance(value, str):
        return [float(component) for component in value]
    return float(value)


def _hair_bridge_contract(mat):
    """Refresh the optional sidecar, then read its persisted export contract."""
    try:
        from hair_tool_unreal_bridge import contract as htue_contract
    except ImportError:
        htue_contract = None
    if htue_contract is not None and getattr(mat, "htue_settings", None):
        try:
            htue_contract.refresh_material_contract(mat)
        except Exception as exc:
            raise ValueError(
                f"Material '{mat.name}' could not refresh its live Hair Tool/HTUE data: {exc}"
            ) from exc
    raw_value = mat.get(HTUE_CONTRACT_PROPERTY)
    if not raw_value:
        return None
    try:
        data = json.loads(str(raw_value))
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Material '{mat.name}' has invalid {HTUE_CONTRACT_PROPERTY}: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"Material '{mat.name}' HTUE contract must be an object")
    if data.get("schema") != HTUE_CONTRACT_SCHEMA:
        raise ValueError(
            f"Material '{mat.name}' has unsupported HTUE schema: {data.get('schema')!r}"
        )
    version = data.get("version")
    if version not in (HTUE_CONTRACT_VERSION, str(HTUE_CONTRACT_VERSION)):
        raise ValueError(
            f"Material '{mat.name}' has unsupported HTUE version: {data.get('version')!r}"
        )
    hair_tool = data.get("hair_tool")
    if not isinstance(hair_tool, dict):
        raise ValueError(f"Material '{mat.name}' HTUE contract has no hair_tool payload")
    return data


def _hair_tool_json(mat):
    bridge_contract = _hair_bridge_contract(mat)
    if bridge_contract:
        return bridge_contract["hair_tool"]
    node = _hair_shader_node(mat)
    base_color = _hair_socket_value(node, "Base Color", [0.8, 0.8, 0.8, 1.0])
    root_color = _hair_socket_value(node, "Root Color", [0.0, 0.0, 0.0, 1.0])
    tip_color = _hair_socket_value(node, "Tip Color", [0.8, 0.8, 0.8, 1.0])
    return {
        "contract_version": 3,
        "control_source_material": mat.name,
        "vertex_color": {
            "name": "RFAOS",
            "R": "Random",
            "G": "Factor",
            "B": "Ambient AO",
            "A": "Reserved compatibility channel; SystemColor Alpha is ignored",
        },
        "vertex_uv_payload": {
            "version": 3,
            "encoding": "HTUE_RGB_TAGGED_UV",
            "UV1.RG": "SystemColor.RG in linear color space",
            "UV2.R": "6 + packed UNORM8 Random/Depth",
            "UV2.G": "Factor",
            "UV3.R": "6 + Ambient AO",
            "UV3.G": "SystemColor.B in linear color space",
            "system_color_source": "evaluated SystemColor.RGB",
            "system_color_alpha_used": False,
        },
        "vector_parameters": {
            "HT Base Color": base_color,
            "HT Root Color": root_color,
            "HT Tip Color": tip_color,
        },
        "scalar_parameters": {
            "HT Root Mix": _hair_socket_value(node, "Root Color Mix Factor", 0.0),
            "HT Root Range": _hair_socket_value(node, "Root Color Range", 0.0),
            "HT Root Random Influence": _hair_socket_value(node, "Root Texture Overaly", 0.0),
            "HT Root Random Brightness": _hair_socket_value(node, "Root  Texture Brightness", 0.0),
            "HT Tip Mix": _hair_socket_value(node, "Tip Color Mix Factor", 0.0),
            "HT Tip Range": _hair_socket_value(node, "Tip Color Range", 0.0),
            "HT Tip Random Influence": _hair_socket_value(node, "Tip Texture Overlay", 0.0),
            "HT Tip Random Brightness": _hair_socket_value(node, "Tip  Texture Brightness", 0.0),
            "Roughness Minimum": _hair_socket_value(node, "SpecRoughness", 0.08),
        },
    }


def _hair_texture_json_entries(mat):
    bridge_contract = _hair_bridge_contract(mat)
    if bridge_contract:
        textures = bridge_contract.get("textures") or []
        if not isinstance(textures, list) or any(not isinstance(row, dict) for row in textures):
            raise ValueError(f"Material '{mat.name}' HTUE textures must be an array of objects")
        return list(textures)
    texture_set = HAIR_TEXTURE_SET_BY_MATERIAL.get(clean_token(mat.name).lower())
    if not texture_set:
        return []
    entries = []
    for param, suffix in HAIR_TEXTURE_SUFFIXES.items():
        source_path = HAIR_TEXTURE_ROOT / f"{texture_set}_{suffix}.tga"
        entries.append({
            "param": param,
            "asset_name": source_path.stem,
            "file": source_path.as_posix(),
            "virtual_texture_streaming": param != "Opacity Map",
        })
    return entries


def _material_instance_base_name(material_name):
    contract_api = speedtree_handoff_contract()
    if contract_api is not None:
        return contract_api.material_instance_base_name(material_name)
    name = clean_token(material_name)
    if name.startswith("M_"):
        return name[2:]
    if name.startswith("MI_"):
        return name[3:]
    return name


def _strip_first_prefix(value, prefixes):
    value = str(value or "")
    for prefix in prefixes:
        if value.startswith(prefix):
            return value[len(prefix):]
    return value


DEFAULT_MATERIAL_LAYER_PRESETS = {
    "gemstone": {
        "parent": "/Game/Materials/Gemstone/Layers/ML_Gemstone_Crystal",
        "folder": "/Game/Materials/Gemstone/MYI",
        "strip_prefixes": (),
    },
    "fabric_twosided": {
        "parent": "/Game/Material/AssetSurface/Master/MaterialLayer/MY_FabricTwoSided",
        "folder": "/Game/Material/AssetSurface/MYI/FabricTwoSided",
        "strip_prefixes": (),
    },
    "layer": {
        "parent": "/Game/Material/AssetSurface/Master/MaterialLayer/MY_Mesh_UV0",
        "folder": "/Game/Material/AssetSurface/MYI/LayerBlend",
        "strip_prefixes": ("LayerBlend_",),
    },
    "cloth": {
        "parent": "/Game/Material/AssetSurface/Master/MaterialLayer/MY_Cloth",
        "folder": "/Game/Material/AssetSurface/MYI/Cloth",
        "strip_prefixes": (),
    },
}


COMMON_TEXTURE_PARAM_BY_LAYER_PARAM = {
    "Albedo": "Albedo",
    "Extra": "Extra",
    "Normal": "Normal",
    "Height": "Height",
    "Opacity Map": "Opacity Map",
    "Transmission": "Transmission",
    "Emissive": "Emissive",
    "Moss Blend Mask": "Moss Blend Mask",
}
MATERIAL_LAYER_TEXTURE_PARAM_OVERRIDES = {
    "cloth": {
        "Albedo": "BaseColor",
        "Extra": "ORM",
    },
}
CLOTH_TEXTURE_PARAM_EXTRAS = {
    "Sheen Color": "Fuzz Color Map",
    "Sheen Opacity": "Fuzz Mask",
    "Sheen Roughness": "Fuzz Roughness Map",
}


def _texture_param_map(overrides=None, extras=None):
    mapping = dict(COMMON_TEXTURE_PARAM_BY_LAYER_PARAM)
    if overrides:
        mapping.update({str(key): str(value) for key, value in overrides.items()})
    if extras:
        mapping.update({str(key): str(value) for key, value in extras.items()})
    return mapping


def _texture_param_map_for_material_layer_preset(key):
    if key == "gemstone":
        # Crystal inputs and appearance are authored in Unreal, independently
        # of the source's Painter maps.
        return {}
    if key == "fabric_twosided":
        front = _texture_param_map(MATERIAL_LAYER_TEXTURE_PARAM_OVERRIDES.get("cloth"), CLOTH_TEXTURE_PARAM_EXTRAS)
        supported = {k: v for k, v in front.items() if k in {"Albedo", "Extra", "Normal", "Sheen Color", "Sheen Opacity", "Sheen Roughness"}}
        supported["Opacity Map"] = "Opacity Map"
        return dict(supported, **{"Backface " + k: "Backface " + v for k, v in supported.items()})
    if key == "cloth":
        return _texture_param_map(
            MATERIAL_LAYER_TEXTURE_PARAM_OVERRIDES.get("cloth"),
            CLOTH_TEXTURE_PARAM_EXTRAS,
        )
    if key == "tree":
        mapping = _texture_param_map()
        mapping.pop("Transmission", None)
        mapping["Opacity Map"] = "Opacity Map"
        mapping["Subsurface"] = "Subsurface"
        return mapping
    return _texture_param_map()


def _contract_cloth_material_layer():
    return (
        pipeline_contract()
        .get("unreal_handoff_sidecar", {})
        .get("cloth_master_param_remap", {})
        .get("material_layer", {})
    )


def _material_layer_presets():
    presets = {
        key: {
            preset_key: (dict(preset_value) if isinstance(preset_value, dict) else preset_value)
            for preset_key, preset_value in preset.items()
        }
        for key, preset in DEFAULT_MATERIAL_LAYER_PRESETS.items()
    }
    for key, preset in presets.items():
        preset["texture_remap"] = _texture_param_map_for_material_layer_preset(key)
    gemstone_layer = pipeline_contract().get("unreal_handoff_sidecar", {}).get("gemstone_material_layer", {})
    if gemstone_layer.get("parent"):
        presets["gemstone"]["parent"] = gemstone_layer["parent"]
    if gemstone_layer.get("instance_folder"):
        presets["gemstone"]["folder"] = gemstone_layer["instance_folder"]
    cloth_layer = _contract_cloth_material_layer()
    if isinstance(cloth_layer, dict) and cloth_layer:
        cloth = presets.setdefault("cloth", {})
        if cloth_layer.get("parent"):
            cloth["parent"] = str(cloth_layer["parent"])
        if cloth_layer.get("instance_folder"):
            cloth["folder"] = str(cloth_layer["instance_folder"])
        texture_remap = cloth_layer.get("texture_remap")
        if isinstance(texture_remap, dict) and texture_remap:
            merged = dict(cloth.get("texture_remap", {}))
            merged.update({str(key): str(value) for key, value in texture_remap.items()})
            cloth["texture_remap"] = merged
    return presets


def material_layer_entry_for_material(mat, master_preset):
    if master_preset == "tree":
        tree_part = tree_part_for_material(mat)
        tree_shading = tree_shading_for_material(mat, tree_part)
        parent = TREE_LAYER_PARENT_BY_PART.get(tree_part)
        if not parent:
            return None
        instance_base = _material_instance_base_name(mat.name)
        return {
            "assignment": "background",
            "tree_part": tree_part,
            "tree_shading": tree_shading,
            "parent": parent,
            "instance_path": f"{TREE_LAYER_INSTANCE_FOLDER}/MYI_{instance_base}",
            "texture_remap": _texture_param_map_for_material_layer_preset("tree"),
        }

    preset = _material_layer_presets().get(master_preset)
    if not preset:
        return None
    base_name = _material_instance_base_name(mat.name)
    instance_base = _strip_first_prefix(base_name, preset["strip_prefixes"])
    return {
        "assignment": "background",
        "parent": preset["parent"],
        "instance_path": f'{preset["folder"]}/MYI_{instance_base}',
        "texture_remap": dict(preset["texture_remap"]),
    }


def _texture_json_entry(role, image, param=None):
    source = image_disk_path(image)
    source_path = source.as_posix() if source else ""
    entry = {
        "param": param or role,
        "asset_name": texture_asset_name_for_image(image, source_path),
        "file": source_path,
    }
    if param and param != role:
        entry["source_param"] = role
    if (param or role) in {"Opacity Map", "Backface Opacity Map"}:
        entry["virtual_texture_streaming"] = False
    return entry


def _texture_json_entry_from_path(param, source_path):
    source_path = Path(source_path)
    clean_name = clean_token(source_path.stem)
    asset_name = clean_name if clean_name.startswith(TEXTURE_PREFIX) else f"{TEXTURE_PREFIX}{clean_name}"
    entry = {
        "param": param,
        "asset_name": asset_name,
        "file": source_path.as_posix(),
    }
    if param == "Opacity Map":
        entry["virtual_texture_streaming"] = False
    return entry


def texture_asset_name_for_image(image, source_path=None):
    alias = str(image.get("unreal_texture_asset_name", "") or "").strip()
    if alias:
        if clean_token(alias) != alias or not alias.startswith(TEXTURE_PREFIX):
            raise ValueError(f"Invalid Unreal texture asset name: {alias!r}")
        return alias
    source_path = source_path or image_disk_path(image)
    stem = Path(source_path).stem if source_path else image.name
    clean_name = clean_token(stem)
    if clean_name.startswith(TEXTURE_PREFIX):
        return clean_name
    return f"{TEXTURE_PREFIX}{clean_name}"


def _tree_texture_param_allowed(param, tree_shading):
    contract_api = speedtree_handoff_contract()
    if contract_api is not None:
        return contract_api.tree_texture_param_allowed(param, tree_shading)
    normalized = str(param or "").strip().casefold()
    if normalized in TREE_IGNORED_TEXTURE_PARAMS:
        return False
    return not (
        tree_shading == "wood"
        and normalized in {"alpha", "opacity", "opacity map", "subsurface"}
    )


def _tree_texture_role_is_excluded(role, tree_shading):
    layer_param = _tree_layer_param_for_role(role)
    return not (
        _tree_texture_param_allowed(role, tree_shading)
        and _tree_texture_param_allowed(
            layer_param,
            tree_shading,
        )
    )


def _tree_layer_param_for_role(role):
    if str(role or "").strip().casefold() in {
        "alpha",
        "opacity",
        "opacity map",
    }:
        return "Opacity Map"
    return surface_layer_param_for_role(role)


def _subsurface_sibling_path(source_path):
    source_path = Path(source_path)
    stem_lower = source_path.stem.casefold()
    # SpeedTree exports Color as M_<material>.png (without a color suffix)
    # and its paired SSS as M_<material>_SubsurfaceColor.png. This helper is
    # only called for a confirmed Albedo role: keep the full stem unless an
    # authored color suffix needs removing, and require an exact sibling.
    base_stem = source_path.stem
    for suffix in TREE_BASE_COLOR_SUFFIXES:
        if stem_lower.endswith(suffix):
            base_stem = source_path.stem[:-len(suffix)]
            break
    extensions = [source_path.suffix, ".tga", ".png", ".tif", ".tiff", ".exr"]
    seen_extensions = set()
    for source_suffix in TREE_SUBSURFACE_SOURCE_SUFFIXES:
        for extension in extensions:
            extension_key = extension.casefold()
            if not extension or extension_key in seen_extensions:
                continue
            seen_extensions.add(extension_key)
            candidate = source_path.with_name(f"{base_stem}{source_suffix}{extension}")
            if candidate.is_file():
                return candidate.resolve()
        seen_extensions.clear()
    return None


def _speedtree_declared_subsurface_path(mat, albedo_paths):
    """Read an authored SSS binding only when its Color matches this material.

    SpeedTree's exported File and original Source can have different layouts.
    Keep the SSS in the same path domain as the actual Albedo, including when
    the artist explicitly uses one image for both Color and SubsurfaceColor.
    """
    source_fbx = str(mat.get("codex_source_fbx", "")).strip()
    if not source_fbx:
        return None
    stmat = Path(source_fbx).with_suffix(".stmat")
    try:
        root = ET.parse(stmat).getroot()
    except (OSError, ET.ParseError):
        return None

    def identity(path):
        return str(Path(path).resolve()).casefold()

    def map_path(value):
        path = Path(value)
        return path if path.is_absolute() else stmat.parent / path

    def material_key(value):
        return re.sub(r"_mat$", "", str(value), flags=re.IGNORECASE).casefold()

    albedos = {identity(path) for path in albedo_paths}
    candidates = {}
    for material in root.findall("Material"):
        if material_key(material.get("Name")) != material_key(mat.name):
            continue
        maps = {node.get("Name", "").casefold(): node for node in material.findall("Map")}
        color, sss = maps.get("color"), maps.get("subsurfacecolor")
        if color is None or sss is None:
            continue
        for domain in ("File", "Source"):
            color_value, sss_value = color.get(domain), sss.get(domain)
            if not color_value or not sss_value:
                continue
            candidate = map_path(sss_value)
            if identity(map_path(color_value)) in albedos and candidate.is_file():
                candidates[identity(candidate)] = candidate.resolve()
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def _tree_subsurface_path(mat, texture_map, tree_shading):
    if tree_shading == "wood":
        return None

    material_textures = list(texture_map.get(mat, {}).items())
    for role, image in material_textures:
        if str(surface_layer_param_for_role(role)).casefold() != "subsurface":
            continue
        source_path = image_disk_path(image)
        if source_path and source_path.is_file():
            return source_path

    preferred = []
    fallback = []
    for role, image in material_textures:
        if str(surface_layer_param_for_role(role)).casefold() != "albedo":
            continue
        target = preferred if str(role).casefold() in {"basecolor", "albedo"} else fallback
        target.append(image)
    albedo_paths = [
        path for image in preferred + fallback
        if (path := image_disk_path(image)) is not None
    ]
    declared_path = _speedtree_declared_subsurface_path(mat, albedo_paths)
    if declared_path:
        return declared_path
    for source_path in albedo_paths:
        sibling_path = _subsurface_sibling_path(source_path)
        if sibling_path:
            return sibling_path
    return None


def _tree_texture_sibling_path(source_path, suffixes):
    source_path = Path(source_path)
    stem_lower = source_path.stem.casefold()
    base_stem = None
    for suffix in TREE_BASE_COLOR_SUFFIXES:
        if stem_lower.endswith(suffix):
            base_stem = source_path.stem[:-len(suffix)]
            break
    if not base_stem:
        return None

    extensions = [source_path.suffix, ".tga", ".png", ".tif", ".tiff", ".exr"]
    for source_suffix in suffixes:
        seen_extensions = set()
        for extension in extensions:
            extension_key = extension.casefold()
            if not extension or extension_key in seen_extensions:
                continue
            seen_extensions.add(extension_key)
            candidate = source_path.with_name(f"{base_stem}{source_suffix}{extension}")
            if candidate.is_file():
                return candidate.resolve()
    return None


def _tree_opacity_path(mat, texture_map):
    material_textures = list(texture_map.get(mat, {}).items())
    for role, image in material_textures:
        source_path = image_disk_path(image)
        if not source_path or not source_path.is_file():
            continue
        role_key = str(role or "").strip().casefold()
        stem_key = source_path.stem.casefold()
        if role_key in {"alpha", "opacity", "opacity map"} or stem_key.endswith(
            TREE_OPACITY_SOURCE_SUFFIXES
        ):
            return source_path

    for role, image in material_textures:
        if str(_tree_layer_param_for_role(role)).casefold() != "albedo":
            continue
        source_path = image_disk_path(image)
        if not source_path:
            continue
        sibling_path = _tree_texture_sibling_path(
            source_path,
            TREE_OPACITY_SOURCE_SUFFIXES,
        )
        if sibling_path:
            return sibling_path
    return None


def _canonical_tree_texture_param(role, image):
    source_path = image_disk_path(image)
    if source_path and source_path.stem.casefold().endswith(
        TREE_OPACITY_SOURCE_SUFFIXES
    ):
        return "Opacity Map"
    if str(role or "").strip().casefold() in {
        "alpha",
        "opacity",
        "opacity map",
    }:
        return "Opacity Map"
    return str(role)


def _tree_texture_json_entries(mat, texture_map, tree_shading):
    textures = []
    seen_params = set()
    for role, image in texture_map.get(mat, {}).items():
        if _tree_texture_role_is_excluded(role, tree_shading):
            continue
        param = _canonical_tree_texture_param(role, image)
        if not _tree_texture_param_allowed(param, tree_shading):
            continue
        if param in seen_params:
            continue
        seen_params.add(param)
        textures.append(_texture_json_entry(role, image, param=param))

    opacity_path = (
        _tree_opacity_path(mat, texture_map)
        if _tree_texture_param_allowed("Opacity Map", tree_shading)
        else None
    )
    if opacity_path and "Opacity Map" not in seen_params:
        entry = _texture_json_entry_from_path("Opacity Map", opacity_path)
        entry["virtual_texture_streaming"] = False
        textures.append(entry)
        seen_params.add("Opacity Map")
    subsurface_path = _tree_subsurface_path(mat, texture_map, tree_shading)
    if subsurface_path and "Subsurface" not in seen_params:
        textures.append(_texture_json_entry_from_path("Subsurface", subsurface_path))
    return textures


def _material_layer_json_entries(
    mat,
    texture_map,
    master_preset=None,
    tree_shading=None,
):
    textures = []
    seen_params = set()
    for role, image in texture_map.get(mat, {}).items():
        if master_preset == "tree" and _tree_texture_role_is_excluded(role, tree_shading):
            continue
        param = (
            _tree_layer_param_for_role(role)
            if master_preset == "tree"
            else surface_layer_param_for_role(role)
        )
        if master_preset == "tree":
            param = _canonical_tree_texture_param(param, image)
            if not _tree_texture_param_allowed(param, tree_shading):
                continue
        if param in seen_params:
            continue
        seen_params.add(param)
        textures.append(_texture_json_entry(role, image, param=param))
    if master_preset == "tree":
        opacity_path = (
            _tree_opacity_path(mat, texture_map)
            if _tree_texture_param_allowed("Opacity Map", tree_shading)
            else None
        )
        if opacity_path and "Opacity Map" not in seen_params:
            entry = _texture_json_entry_from_path("Opacity Map", opacity_path)
            entry["virtual_texture_streaming"] = False
            textures.append(entry)
            seen_params.add("Opacity Map")
        subsurface_path = _tree_subsurface_path(mat, texture_map, tree_shading)
        if subsurface_path and "Subsurface" not in seen_params:
            textures.append(_texture_json_entry_from_path("Subsurface", subsurface_path))
    if not textures:
        return []
    return [
        {
            "name": "Base",
            "index": 0,
            "textures": textures,
        }
    ]


def master_preset_for_material(mat):
    name = clean_token(mat.name).lower()
    if re.search(r"(?:^|_)gemstone(?:_|$)", name):
        return "gemstone"
    if re.search(r"(?:^|_)fabrictwosided(?:_|$)", name):
        return "fabric_twosided"
    if tree_part_for_material(mat):
        return "tree"
    if is_hair_material_name(mat.name):
        return "hair"
    if is_layerblend_material_name(mat.name):
        return "layer"
    if "cloth" in name or "clothes" in name:
        return "cloth"
    return None


def _speedtree_material_intent(mat, instance_profile=None):
    contract_api = speedtree_handoff_contract()
    if contract_api is None:
        return None
    if instance_profile is None:
        instance_profile = _unreal_instance_profile(mat)
    return contract_api.build_material_intent(
        mat.name,
        explicit_tree_part=str(mat.get("unreal_tree_part") or ""),
        explicit_tree_shading=str(
            mat.get("unreal_tree_shading")
            or mat.get("unreal_tree_master_variant")
            or ""
        ),
        instance_profile=instance_profile,
    )


def _material_json_entry(mat, slot_index, texture_map):
    master_preset = master_preset_for_material(mat)
    generated_name = str(mat.get("unreal_generated_material_name", "") or "").strip()
    existing_path = str(mat.get("unreal_existing_material_instance", "") or "").strip()
    raw_manage = mat.get("unreal_manage_existing_material_instance", False)
    if isinstance(raw_manage, str):
        raw_manage = {"true": True, "false": False, "0": False, "1": True,
                      "": False}.get(raw_manage.strip().casefold(), raw_manage)
    if (existing_path or mat.get("unreal_glass_material_path")) and raw_manage not in (False, True):
        raise ValueError(f"Invalid material ownership flag on {mat.name}")
    manage_existing = bool(raw_manage)
    glass_path = str(mat.get("unreal_glass_material_path", "") or "").strip()
    if glass_path:
        if not is_translucent_material(mat) or not re.fullmatch(
            r"/Game/(?:[A-Za-z0-9_]+/)+MI_[A-Za-z0-9_]+", glass_path
        ):
            raise ValueError(f"Material '{mat.name}' requires BLENDED and a Glass MI package path")
        if (master_preset or generated_name or mat.get("unreal_instance_profile")
                or mat.get("unreal_existing_material_instance")
                or manage_existing):
            raise ValueError(f"Material '{mat.name}' has conflicting Glass handoff settings")
        # The receiver assigns this existing instance without baking into it.
        # Keep translucency explicit so the mesh import also disables Nanite.
        return {
            "name": mat.name, "slot_name": mat.name, "slot_index": slot_index,
            "master_preset": "prop", "material_instance_path": glass_path,
            "create_if_missing": False, "manage_existing_material_instance": False,
            "material_instance_ownership": "external", "translucent": True,
            "textures": [], "layers": [],
        }
    if generated_name:
        if master_preset is not None:
            raise ValueError("Generated material alias is supported only for new prop materials")
        if clean_token(generated_name) != generated_name or not generated_name.startswith("M_"):
            raise ValueError(f"Invalid Unreal generated material name: {generated_name!r}")
    if master_preset == "gemstone":
        if existing_path:
            raise ValueError(f"Cannot auto-create a gemstone over an existing managed MI: {mat.name}")
        return {
            "name": mat.name, "slot_name": mat.name, "slot_index": slot_index,
            "master_preset": "gemstone", "translucent": False,
            "create_if_missing": True,
            "manage_existing_material_instance": False,
            "material_instance_ownership": "artist",
            "textures": [], "layers": [],
            "material_layer": material_layer_entry_for_material(mat, "gemstone"),
        }
    is_hair = master_preset == "hair"
    hair_bridge_contract = _hair_bridge_contract(mat) if is_hair else None
    tree_part = tree_part_for_material(mat) if master_preset == "tree" else None
    tree_shading = (
        tree_shading_for_material(mat, tree_part)
        if master_preset == "tree"
        else None
    )
    translucent = is_translucent_material(mat)
    instance_profile = ""
    speedtree_intent = None
    if master_preset == "tree":
        instance_profile = _unreal_instance_profile(mat)
        if instance_profile and translucent:
            raise ValueError(
                f"Material '{mat.name}' cannot combine a translucent handoff "
                "with unreal_instance_profile."
            )
        speedtree_intent = _speedtree_material_intent(
            mat,
            instance_profile=instance_profile,
        )
    if is_hair:
        textures = _hair_texture_json_entries(mat)
    elif master_preset == "tree":
        textures = _tree_texture_json_entries(mat, texture_map, tree_shading)
    else:
        textures = []
        for role, image in texture_map.get(mat, {}).items():
            textures.append(_texture_json_entry(role, image))
    entry = {
        "name": generated_name or mat.name,
        "slot_name": mat.name,
        "slot_index": slot_index,
        "translucent": translucent,
        "textures": textures,
        "layers": [] if is_hair else _material_layer_json_entries(
            mat,
            texture_map,
            master_preset=master_preset,
            tree_shading=tree_shading,
        ),
    }
    if master_preset:
        entry["master_preset"] = master_preset
        if master_preset == "fabric_twosided":
            entry["two_sided"] = True
            explicit = str(mat.get("unreal_backface_material", "") or "").strip()
            paired_name = explicit or (mat.name + "_back" if not mat.name.endswith("_back") else "")
            back = bpy.data.materials.get(paired_name) if paired_name else mat
            if explicit and back is None:
                raise ValueError(f"Missing backface material '{explicit}' for '{mat.name}'")
            back = back or mat
            source = texture_map.get(back, {})
            remap = _texture_param_map_for_material_layer_preset("fabric_twosided")
            front_keys = {k for k in remap if not k.startswith("Backface ")}
            back_textures = []
            seen = set()
            for role, image in source.items():
                layer_param = surface_layer_param_for_role(role)
                if layer_param in front_keys and layer_param not in seen:
                    seen.add(layer_param)
                    back_textures.append(_texture_json_entry(role, image, param="Backface " + layer_param))
            if not entry["layers"] or not back_textures:
                raise ValueError(f"FabricTwoSided texture handoff is empty for '{mat.name}'")
            entry["layers"][0]["textures"].extend(back_textures)
            entry["backface_material"] = back.name
        if master_preset == "tree":
            entry["tree_part"] = tree_part
            entry["tree_shading"] = tree_shading
            if speedtree_intent is not None:
                entry["speedtree_intent"] = speedtree_intent
            if instance_profile:
                entry["instance_profile"] = instance_profile
                entry["material_instance_mode"] = (
                    speedtree_intent.get("material_instance_mode")
                    if speedtree_intent is not None
                    else "create_or_reuse"
                )
        if master_preset == "hair":
            entry["material_instance_name"] = f"MI_{_material_instance_base_name(mat.name)}"
            entry["create_if_missing"] = True
            entry["hair_tool"] = _hair_tool_json(mat)
            if hair_bridge_contract:
                for key in (
                    "material_instance_path",
                    "create_if_missing",
                    "manage_existing_material_instance",
                    "material_instance_ownership",
                ):
                    if key in hair_bridge_contract:
                        entry[key] = hair_bridge_contract[key]
        material_layer = material_layer_entry_for_material(mat, master_preset)
        if material_layer:
            entry["material_layer"] = material_layer
    return entry
