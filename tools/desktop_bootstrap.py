# SPDX-License-Identifier: MIT
"""Assemble desktop-generated files without consulting a console program or RomFS (except
tables and the console's message formats read from the player's own eboot.bin by SHA-256 and
staged beside the metadata: font-colors.bin, error-sounds.bin, actor-particles.bin and
console-formats/, see desktop_console_formats.py)."""
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import desktop_console_formats as console_formats

COMPONENTS = ("small", "tables", "sno", "lua", "attributes", "protobuf")
MARKER = ".desktop-v1"
# These legacy descriptors have no tracked caller or import in desktop v1.
RETIRED_PROTO_FAMILIES = frozenset({"Guild", "PartyMessage", "Settings"})


class Assets:
    """An explicit directory of accessible PS4 metadata, never a game dump search."""

    def __init__(self, directory):
        self.directory = directory.resolve()
        if not self.directory.is_dir():
            raise ValueError("the PS4 metadata directory does not exist")
        if any((self.directory / name).exists() for name in ("exefs", "romfs", "main.elf")):
            raise ValueError("no-switch bootstrap expects staged PS4 metadata only")
        self.files = {}
        for file in sorted(self.directory.rglob("*")):
            if not file.is_file():
                continue
            name = file.relative_to(self.directory).as_posix().lower()
            if name in self.files:
                raise ValueError(f"case-ambiguous PS4 metadata: {name}")
            if not file.resolve().is_relative_to(self.directory):
                raise ValueError(f"metadata path leaves its root: {name}")
            self.files[name] = file

    def names(self, prefix=""):
        prefix = prefix.replace("\\", "/").lower()
        return [name for name in self.files if name.startswith(prefix)]

    def read(self, path):
        name = path.replace("\\", "/").lower()
        if name not in self.files:
            raise ValueError(f"missing accessible PS4 metadata: {path}")
        return self.files[name].read_bytes()


def include_dir(root):
    return root / "src/X/Common/generated-game-data"


def binding_dir(root):
    return root / "src/X/Common/Protobuf"


def _component_outputs(root, assets, component, protoc, preview):
    if component == "small":
        from desktop_small_tables import generate, FONT_COLORS_FILE, ERROR_SOUNDS_FILE
        def staged(name):
            return assets.read(name) if name in assets.names() else None
        result = generate(root, assets.read("UI/GameHUDPC.ui"), staged(FONT_COLORS_FILE), staged(ERROR_SOUNDS_FILE))
    elif component == "tables":
        from desktop_game_tables import generate
        result = generate(root, assets, allow_partial=preview)
    elif component == "sno":
        import desktop_sno_calls
        if "coretoc.dat" not in assets.names() and preview:
            catalog = assets.read("archive-catalog.txt").decode("utf-8").splitlines()
            result = {"sno_calls.inc": desktop_sno_calls.generate_from_catalog(root, catalog)}
        else:
            result = {"sno_calls.inc": desktop_sno_calls.generate(root, assets.read("CoreTOC.dat"), allow_partial=preview)}
    elif component == "lua":
        from desktop_lua_tables import generate
        result = generate(root, allow_partial=preview)
    elif component == "attributes":
        formats = console_formats.staged(assets)
        if formats:
            result = console_formats.attribute_includes(formats["tables"])
        else:
            from desktop_save import attribute_includes
            result = attribute_includes(root)
    elif component == "protobuf":
        if not protoc:
            raise ValueError("protobuf requires the public protoc 2.6.0 compiler")
        formats = console_formats.staged(assets)
        if formats:
            bindings = console_formats.generate_bindings(root, formats["descriptors"], protoc)
        else:
            from desktop_save import generate_bindings
            bindings = generate_bindings(root, protoc)
        outputs = {}
        for path, content in bindings.items():
            path = Path(path)
            if path.parent != binding_dir(root) or not re.fullmatch(r"\w+\.pb\.(cc|h)", path.name):
                raise ValueError("protobuf generator returned an unexpected output path")
            outputs[path] = content
        if formats:
            # The tables the recomp's host converts desktop v1 saves with (private, like the rest).
            outputs[include_dir(root) / console_formats.UPGRADE_FILE] = \
                console_formats.upgrade_include(root, protoc, formats).encode()
        return outputs
    else:
        raise ValueError(f"unknown desktop component: {component}")
    if not all(re.fullmatch(r"\w+\.inc", name) for name in result):
        raise ValueError(f"{component} generator returned an invalid include name")
    return {include_dir(root) / name: data.encode() for name, data in result.items()}


def _require_complete(root, outputs, formats="desktop-v1"):
    expected = json.loads((root / "config/local_game_data.json").read_text())
    includes = {include_dir(root) / name for name in expected["includes"] if name != "issuer_mapping.inc"}
    # The console's formats keep every family (the game's own bindings, as on Switch) and add
    # the save upgrade tables. Keep synchronized with NSD3Recomp cmake/Decomp.cmake.
    families = expected["descriptors"].keys()
    if formats == "console":
        includes.add(include_dir(root) / console_formats.UPGRADE_FILE)
    else:
        families -= RETIRED_PROTO_FAMILIES
    bindings = {binding_dir(root) / (name + ext) for name in families for ext in (".pb.cc", ".pb.h")}
    missing = (includes | bindings) - outputs.keys()
    extra = outputs.keys() - (includes | bindings)
    if missing or extra:
        raise ValueError(f"incomplete desktop inventory; missing: {', '.join(sorted(p.name for p in missing)) or '-'}; "
                         f"unexpected: {', '.join(sorted(p.name for p in extra)) or '-'}")
    if not all(isinstance(data, bytes) and data for data in outputs.values()):
        raise ValueError("desktop inventory contains an empty or invalid output")


def _write(root, outputs):
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix="desktop-bootstrap-") as scratch:
        for index, (target, data) in enumerate(outputs.items()):
            staged = Path(scratch) / str(index)
            staged.write_bytes(data)
            target.parent.mkdir(parents=True, exist_ok=True)
            staged.replace(target)


def run(root, metadata, protoc=None, preview=None, components=COMPONENTS):
    root = root.resolve()
    if preview is None:
        if tuple(components) != COMPONENTS:
            raise ValueError("component selection is only available in preview mode")
        if (root / "data/2.7.7/main.elf").exists() or (root / "game/2.7.7/exefs/main").exists():
            raise ValueError("use a fresh decomp worktree without Switch executable inputs")
        includes = include_dir(root)
        bindings = binding_dir(root)
        # Even an interrupted, unmarked install must not mix two profiles.
        if any(includes.glob("*.inc")) or any(bindings.glob("*.pb.*")):
            raise ValueError("use a fresh decomp worktree without previous generated game inputs")
    assets = Assets(metadata)
    outputs = {}
    for component in components:
        files = _component_outputs(root, assets, component, protoc, preview is not None)
        if files.keys() & outputs.keys():
            raise ValueError(f"{component} generated duplicate outputs")
        outputs.update(files)
    if preview is not None:
        preview = preview.resolve()
        if preview.exists() and (not preview.is_dir() or any(preview.iterdir())):
            raise ValueError("preview needs an empty private output directory")
        private = {preview / path.relative_to(root): data for path, data in outputs.items()}
        _write(preview, private)
        return len(private)

    formats = "console" if include_dir(root) / console_formats.UPGRADE_FILE in outputs else "desktop-v1"
    _require_complete(root, outputs, formats)
    marker = include_dir(root) / MARKER
    outputs[marker] = (json.dumps({
        "profile": "desktop-v1",
        # "console": the game's own message and save formats from the player's eboot.bin;
        # "desktop-v1": the renumbered desktop v1 schemas (a copy without the 2.7.7 update).
        "formats": formats,
        "files": {path.relative_to(root).as_posix(): hashlib.sha256(data).hexdigest()
                  for path, data in sorted(outputs.items())}
    }, indent=2) + "\n").encode()
    # The marker is last. A failed write can never advertise a complete profile.
    _write(root / "build", outputs)
    return len(outputs) - 1
