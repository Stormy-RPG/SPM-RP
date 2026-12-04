"""
Validate the SPM RP resource pack.

Usage:
    python tools/check_refs.py              full check
    python tools/check_refs.py --no-unused  skip "unused file" warnings

Errors (the pack is broken):
    - a .json / .mcmeta file does not parse
    - a file path has characters other than a-z 0-9 _ . - /
    - a reference points to a missing file (case-sensitive):
        item -> model, model -> parent model, model -> texture, RPT -> texture
    - the same name appears twice in one `select` (the second case never matches)

Warnings:
    - a model or texture that nothing references

References into the `minecraft` namespace that are not in the pack are
assumed to be vanilla and are not checked.

Exits with code 1 if there are errors.
"""

import json
import re
import sys
from pathlib import Path


PACK_ROOT = Path(__file__).resolve().parent.parent
ASSETS = PACK_ROOT / "assets"
VANILLA = "minecraft"
ALLOWED_PATH = re.compile(r"^[a-z0-9_.\-/]+$")


errors = []
warnings = []
used_models = set()
used_textures = set()


def short(path):
    return path.relative_to(PACK_ROOT).as_posix()


def add_error(file, message):
    errors.append(f"{short(file)}: {message}")


def add_warning(file, message):
    warnings.append(f"{short(file)}: {message}")


# --- Helpers ---------------------------------------------------------------

def read_json(file):
    try:
        return json.loads(file.read_text(encoding="utf-8-sig"))
    except Exception as e:
        add_error(file, f"invalid JSON: {e}")
        return None


def split_id(resource_id):
    """"mrp:item/apple" -> ("mrp", "item/apple"); "item/apple" -> ("minecraft", "item/apple")"""
    if ":" in resource_id:
        namespace, path = resource_id.split(":", 1)
        return namespace, path
    return VANILLA, resource_id


def model_file(resource_id):
    namespace, path = split_id(resource_id)
    return ASSETS / namespace / "models" / f"{path}.json"


def texture_file(resource_id):
    namespace, path = split_id(resource_id)
    return ASSETS / namespace / "textures" / f"{path}.png"


def exists_exact_case(file):
    # Windows ignores case in paths, the game (especially from a zip) does not,
    # so compare every path segment against the real directory listing.
    if not file.exists():
        return False
    current = ASSETS
    for part in file.relative_to(ASSETS).parts:
        if part not in [child.name for child in current.iterdir()]:
            return False
        current = current / part
    return True


def check_link(target, resource_id, source_file):
    namespace, _ = split_id(resource_id)
    if namespace == VANILLA and not target.exists():
        return  # vanilla asset
    if not exists_exact_case(target):
        add_error(source_file, f"missing '{resource_id}' (expected {short(target)})")


def use_model(resource_id, source_file):
    target = model_file(resource_id)
    used_models.add(target)
    check_link(target, resource_id, source_file)


def use_texture(resource_id, source_file):
    target = texture_file(resource_id)
    used_textures.add(target)
    check_link(target, resource_id, source_file)


# --- File names and metadata -----------------------------------------------

def check_file_names():
    for file in sorted(ASSETS.rglob("*")):
        if file.is_file() and not ALLOWED_PATH.match(file.relative_to(ASSETS).as_posix()):
            add_error(file, "invalid characters in path (only a-z 0-9 _ . - / allowed)")


def check_mcmeta_files():
    read_json(PACK_ROOT / "pack.mcmeta")
    for file in sorted(ASSETS.rglob("*.mcmeta")):
        read_json(file)


# --- Item definitions (assets/*/items) -------------------------------------

def check_item_files():
    for file in sorted(ASSETS.glob("*/items/**/*.json")):
        data = read_json(file)
        if data is not None:
            check_item_node(data.get("model"), file)


def check_item_node(node, file):
    """Walk the nested item model tree (select -> range_dispatch -> model ...)."""
    if isinstance(node, list):
        for child in node:
            check_item_node(child, file)
        return
    if not isinstance(node, dict):
        return

    node_type = node.get("type", "").replace("minecraft:", "")

    if node_type == "model" and isinstance(node.get("model"), str):
        use_model(node["model"], file)

    if node_type == "special" and isinstance(node.get("base"), str):
        use_model(node["base"], file)

    if node_type == "select" and isinstance(node.get("cases"), list):
        check_duplicate_names(node["cases"], file)

    for value in node.values():
        check_item_node(value, file)


def check_duplicate_names(cases, file):
    first_seen = {}  # value -> case number where it first appeared

    for case_number, case in enumerate(cases, start=1):
        values = case.get("when")
        if not isinstance(values, list):
            values = [values]

        for value in values:
            # `when` values can be objects (lore), so compare them as JSON text
            key = json.dumps(value, ensure_ascii=False, sort_keys=True)
            if key in first_seen:
                add_error(
                    file,
                    f"duplicate {key} in case #{case_number} "
                    f"(already in case #{first_seen[key]}, so it never matches here)",
                )
            else:
                first_seen[key] = case_number


# --- Models (assets/*/models) ----------------------------------------------

def check_model_files():
    for file in sorted(ASSETS.glob("*/models/**/*.json")):
        data = read_json(file)
        if data is None:
            continue

        parent = data.get("parent")
        if isinstance(parent, str) and not parent.startswith("builtin/"):
            use_model(parent, file)

        for texture_id in (data.get("textures") or {}).values():
            # "#layer0" points to another texture slot of the same model
            if isinstance(texture_id, str) and not texture_id.startswith("#"):
                use_texture(texture_id, file)


# --- RPT armor texture swaps (assets/*/rpt) --------------------------------

def check_rpt_files():
    for file in sorted(ASSETS.glob("*/rpt/**/*.json")):
        data = read_json(file)
        if data is not None:
            check_rpt_node(data, file)


def check_rpt_node(node, file):
    if isinstance(node, list):
        for child in node:
            check_rpt_node(child, file)
        return
    if not isinstance(node, dict):
        return

    # Unlike models, RPT gives the full path: "mrp:textures/entity/....png"
    if node.get("type") == "rpt:apply" and isinstance(node.get("value"), str):
        namespace, path = split_id(node["value"])
        target = ASSETS / namespace / path
        used_textures.add(target)
        if not exists_exact_case(target):
            add_error(file, f"missing texture '{node['value']}'")

    for value in node.values():
        check_rpt_node(value, file)


# --- Unused files ----------------------------------------------------------

def check_unused_files():
    # Files in the minecraft namespace replace vanilla assets, the game uses them directly.
    for file in sorted(ASSETS.glob("*/models/**/*.json")):
        if file.relative_to(ASSETS).parts[0] != VANILLA and file not in used_models:
            add_warning(file, "model is not referenced anywhere")

    for file in sorted(ASSETS.glob("*/textures/**/*.png")):
        if file.relative_to(ASSETS).parts[0] != VANILLA and file not in used_textures:
            add_warning(file, "texture is not referenced anywhere")


# --- Main ------------------------------------------------------------------

def main():
    check_file_names()
    check_mcmeta_files()
    check_item_files()
    check_model_files()
    check_rpt_files()
    if "--no-unused" not in sys.argv:
        check_unused_files()

    # "ERROR path: message" lines are parsed by the VS Code task (.vscode/tasks.json)
    for line in warnings:
        print(f"WARN  {line}")
    for line in errors:
        print(f"ERROR {line}")

    print(f"\n{len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
