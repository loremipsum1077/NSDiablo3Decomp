# SPDX-License-Identifier: MIT
"""The console's own message and save formats for PS4-only builds.

The PS4 2.7.7 eboot.bin carries the same 24 protobuf FileDescriptorProtos and the same four
saved-attribute tables as the Switch's main.elf. NSD3Recomp's stage_desktop_metadata.py finds
them in the player's own eboot by the SHA-256 pins below and stages them as
console-formats/<Name>.desc and console-formats/<table>.bin. With them, a PS4-only build
compiles the console's bindings (as the Switch bootstrap does from main.elf) instead of the
renumbered desktop v1 schemas, so its saves and network messages are the console's.

Saves written by desktop v1 builds are converted once by the recomp's host
(src/desktop/save_upgrade.cpp). The tables it needs, desktop field -> console field, are
generated here into a private, ignored save_upgrade.inc, from the authored desktop schemas
and the staged descriptors. Only hashes and lengths live in the repository.
"""
import hashlib
from pathlib import Path
import re
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory

DIRECTORY = "console-formats"
VERSION = "2.7.7"

# name: (length, sha256) of each FileDescriptorProto, identical in the Switch 2.7.7 main.elf and
# the PS4 2.7.7 eboot.bin. Keep synchronized with NSD3Recomp tools/stage_desktop_metadata.py.
DESCRIPTORS = {
    "Account": (5933, "44283afbbee94a41cd6743c3508f466bab0150318e8447b3e15c5828bf801d75"),
    "AccountMigration": (4621, "3819150e118b2dd92b4d1cd7427318a5aaa7808932510b90f50da976eaee9684"),
    "Achievements": (863, "b09a5f72cdb62cc92dd1d6a6b74c3bb6a80ed1c425ea45c991a6a322c813779a"),
    "AchievementsStaticData": (1574, "b4a2b51db7c804bcb4adbaba0f5fb8bce18efcb1dde519822a10399f757b1b51"),
    "AttributeSerializer": (238, "ff7582e4bb95dc5c5f0a2b23fa752b8c8f1b8d31754fe87d85787ba49e338d5d"),
    "CS": (2517, "595ad46389bb728437a32c5bc000ec41e3d7f7f84e5496194cdfc10d509d69e8"),
    "ChallengeRifts": (435, "6fce2f6af12b77b57dc0bc7d4afd9e9d967499751859e2e9d18f9a44f4ca995f"),
    "Console": (1283, "1b19c3c7ec432367c1c6400a1417a4ad0f39aa2363c217c09de4b354733a0484"),
    "ConsoleMail": (669, "acd183a3475c8c6bf3e51d3cab4b868446b610b2851de7aeb6f26d079794487d"),
    "CosmeticItems": (271, "e4707e60c046b3cc7182d69aad6d6a3497ff270993b14aba48e65c3404e204b2"),
    "GameBalance": (189, "d0d69539adc434c7e21c1892b48638071cc1186a6bfe542dbbf733ec505a3ab7"),
    "GameMessage": (13047, "f3010b78b68e8cfa85805c34c5b548bb92f0d4cf89e3e041538d7986bcc227a0"),
    "Guild": (3409, "81c840167221cc6a4b926d31eb777358cf7e9b96ebb485f714d1b91bcd3dd2c2"),
    "Hero": (3066, "5c1970bb363e80756eb9847ffca4ff3233ba39eb86a37eac9927fc58c6b8ff16"),
    "HeroCommon": (1841, "d5562cf6e45443f3b46f09329351600cef383777c9472b5a5a97880f6ce53183"),
    "Hireling": (320, "f9ff3110e17a232b931d4230a4f120af44357f99d9290e6df4494c7ec97b5ae7"),
    "ItemCrafting": (557, "f37dcf7054fa871534410ade8c21d6b6030c6438efd413af0e5c90e0916a7c01"),
    "Items": (2628, "6457ca14d74228b2d82f2a0b9e82610458d593297baa12d51011b89744d08c61"),
    "Leaderboard": (3373, "1bf0931f380e38b61e98760217667e7972585d36be2a46ed3ec3c13814d22857"),
    "OnlineService": (1803, "b1386e5977878bd5a9193a873cb313adf9c2cb2ac38f5a3f1768a8f44254816f"),
    "PartyMessage": (754, "fff62d638243bda58ad80c1b25f5da0ed389a5b1c763cb7827dba1e00a58c5eb"),
    "Profile": (3781, "3234fe8aae66b84756ba08d4940c21c12a78a31feaf76ba30a56d88298017434"),
    "Quest": (497, "8dd921f6da4ffbfe9c9c488d55c301e543c2fc948ed0cdba80128bbe1ee61070"),
    "Settings": (7852, "e3bbbae2d259f54990b6153492c5b395df816947a9a688de7385ac71ade194f2"),
}

# The saved-attribute tables (SavedAttribDef rows: saved id, attribute; "<ii"), the same pins.
ATTRIBUTE_TABLES = {
    "account_attribs": (23, "7de26e1ed87a973aec5b8a7e7ecf3daeb48ad0f6146cb6c9d336a1fb70ff270c"),
    "account_wide_attribs": (10, "623841f1d1fc66bbdb49612796d980744445b0eea7c6632f8b645be518c834b5"),
    "partition_attribs": (13, "1499a16678d6586de2a18f6a03e897ca2a58355767b8ae5d3f7ac16f69139651"),
    "hero_attribs": (27, "45ada685b591d664bf0a7310492232072aaf76d3a5b6f6b3f6bfde730f5b3a30"),
}

UPGRADE_FILE = "save_upgrade.inc"
# The save files GamerProfileNX64.cpp writes, and the message each holds.
SAVE_ROOTS = (("account.dat", "D3.Account.SavedDefinition"),
              ("profile.dat", "D3.Console.Profile"),
              ("heroes/*.dat", "D3.Hero.SavedDefinition"))
_KEY_SOURCE = "src/X/Client/Console/GamerProfileNX64.cpp"


def descriptor_path(name):
    return f"{DIRECTORY}/{name}.desc"


def table_path(name):
    return f"{DIRECTORY}/{name}.bin"


def staged(assets):
    """{"descriptors": {name: bytes}, "tables": {name: bytes}} when the player's eboot gave every
    pinned file, None when it gave none (a copy without the 2.7.7 update). Anything else, a
    partial or altered set, is refused rather than mixed with desktop v1."""
    present = set(assets.names(DIRECTORY + "/"))
    if not present:
        return None
    descriptors, tables = {}, {}
    for pins, path, out in ((DESCRIPTORS, descriptor_path, descriptors),
                            (ATTRIBUTE_TABLES, table_path, tables)):
        for name, (size, sha) in pins.items():
            if path(name).lower() not in present:
                raise ValueError(f"incomplete console formats: {path(name)} is missing; stage the metadata again")
            data = assets.read(path(name))
            if len(data) != (size * 8 if pins is ATTRIBUTE_TABLES else size) or hashlib.sha256(data).hexdigest() != sha:
                raise ValueError(f"{path(name)} is not the game's 2.7.7 table")
            out[name] = data
    known = {descriptor_path(n).lower() for n in DESCRIPTORS} | {table_path(n).lower() for n in ATTRIBUTE_TABLES}
    if present - known:
        raise ValueError(f"unexpected console format files: {', '.join(sorted(present - known))}")
    return {"descriptors": descriptors, "tables": tables}


# --- bindings -----------------------------------------------------------------------------

def _protoc(protoc):
    resolved = shutil.which(str(protoc)) if protoc else None
    if not resolved:
        raise ValueError("protobuf requires the public protoc 2.6.0 compiler")
    version = subprocess.check_output([resolved, "--version"], text=True).strip()
    if version != "libprotoc 2.6.0":
        raise ValueError(f"expected libprotoc 2.6.0, found {version}")
    return str(Path(resolved).resolve())


def generate_bindings(root, descriptors, protoc):
    """The console's bindings, made as tools/bootstrap_protobuf.py makes 2.7.7's: rendered,
    compiled with protoc 2.6.0 and adapted. A header keeps its 2.6.2 layout checks only when its
    descriptor is unchanged from 2.6.2 (config/local_game_data.json pins 2.6.2's)."""
    import json
    from bootstrap_game_data import adapt
    from bootstrap_protobuf import SOURCE_DIRS
    from game_proto import schema
    root = Path(root)
    protoc = _protoc(protoc)
    baseline = json.loads((root / "config/local_game_data.json").read_text())["descriptors"]
    if set(baseline) != set(DESCRIPTORS):
        raise ValueError("the descriptor inventory changed; update desktop_console_formats.DESCRIPTORS")
    outputs = {}
    with TemporaryDirectory() as name:
        stage = Path(name)
        for family, data in descriptors.items():
            (stage / f"{family}.proto").write_text(schema(data))
        subprocess.run([protoc, "-I.", "--cpp_out=.", *[f"{n}.proto" for n in sorted(descriptors)]],
                       cwd=stage, check=True)
        for family, data in sorted(descriptors.items()):
            unchanged = hashlib.sha256(data).hexdigest() == baseline[family]["sha256"]
            for ext in ("cc", "h"):
                target = root / "src/X/Common/Protobuf" / f"{family}.pb.{ext}"
                text = adapt(target, (stage / target.name).read_text(), SOURCE_DIRS[VERSION],
                             layout_checks=unchanged)
                outputs[target] = text.encode()
    return outputs


def attribute_includes(tables):
    """The four SavedAttribDef includes, rendered as the Switch bootstrap renders them."""
    out = {}
    for name, data in tables.items():
        rows = struct.iter_unpack("<ii", data)
        out[f"{name}.inc"] = "".join(f"    {{ {a}, {b} }},\n" for a, b in rows)
    return out


# --- descriptors as data ----------------------------------------------------------------------

def _varint(data, pos):
    value = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return value, pos


def _fields(data):
    """[(number, value)] of a message: varints as ints, length-delimited as bytes."""
    out, pos = [], 0
    while pos < len(data):
        tag, pos = _varint(data, pos)
        number, wire = tag >> 3, tag & 7
        if wire == 0:
            value, pos = _varint(data, pos)
        elif wire == 1:
            value, pos = data[pos:pos + 8], pos + 8
        elif wire == 2:
            size, pos = _varint(data, pos)
            value, pos = data[pos:pos + size], pos + size
        elif wire == 5:
            value, pos = data[pos:pos + 4], pos + 4
        else:
            raise ValueError(f"unsupported descriptor wire type {wire}")
        out.append((number, value))
    return out


# FieldDescriptorProto.Type
TYPE_NAMES = {1: "double", 2: "float", 3: "int64", 4: "uint64", 5: "int32", 6: "fixed64",
              7: "fixed32", 8: "bool", 9: "string", 10: "group", 11: "message", 12: "bytes",
              13: "uint32", 14: "enum", 15: "sfixed32", 16: "sfixed64", 17: "sint32", 18: "sint64"}


def file_types(raw):
    """({message full name: {field name: (number, label, type, type name)}},
        {enum full name: {value name: number}} in declaration order,
        {(message, field): default value text}) of one FileDescriptorProto."""
    top = _fields(raw)
    package = next((v.decode() for n, v in top if n == 2), "")
    messages, enums, defaults = {}, {}, {}

    def enum(prefix, data):
        items = _fields(data)
        name = next(v.decode() for n, v in items if n == 1)
        values = {}
        for n, v in items:
            if n == 2:
                value = dict((k, x) for k, x in _fields(v) if k in (1, 2))
                number = value.get(2, 0)
                values[value[1].decode()] = number - (1 << 64) if number >= 1 << 63 else number
        enums[f"{prefix}.{name}"] = values

    def message(prefix, data):
        items = _fields(data)
        full = f"{prefix}.{next(v.decode() for n, v in items if n == 1)}"
        fields = {}
        for n, v in items:
            if n == 2:
                f = dict((k, x) for k, x in _fields(v) if k in (1, 3, 4, 5, 6, 7))
                fields[f[1].decode()] = (f[3], f[4], f[5], f[6].decode().lstrip(".") if 6 in f else "")
                if 7 in f:
                    defaults[(full, f[1].decode())] = f[7].decode()
            elif n == 3:
                message(full, v)
            elif n == 4:
                enum(full, v)
        messages[full] = fields

    for n, v in top:
        if n == 4:
            message(package, v)
        elif n == 5:
            enum(package, v)
    return messages, enums, defaults


def _merge(raws):
    messages, enums, defaults = {}, {}, {}
    for raw in raws:
        m, e, d = file_types(raw)
        messages.update(m)
        enums.update(e)
        defaults.update(d)
    return messages, enums, defaults


def desktop_types(root, protoc):
    """The authored desktop v1 schemas, compiled to descriptors by protoc."""
    from desktop_save import SCHEMA_DIR
    schema_dir = (Path(root) / SCHEMA_DIR).resolve()
    protoc = _protoc(protoc)
    with TemporaryDirectory() as name:
        out = Path(name) / "set.bin"
        subprocess.run([protoc, "-I.", f"--descriptor_set_out={out}",
                        *[p.name for p in sorted(schema_dir.glob("*.proto"))]], cwd=schema_dir, check=True)
        files = [v for n, v in _fields(out.read_bytes()) if n == 1]
    return _merge(files)


# --- the save upgrade tables -------------------------------------------------------------------

# A field whose console name differs: (message, desktop name) -> console name.
RENAMED = {
    ("D3.Hero.SavedQuestList", "saved_quest"): "saved_quests",
    ("D3.Hero.LegendaryPowers", "powers"): "gbid_legendary_powers",
}
# Desktop fields with no console counterpart, dropped.
# AccountPartition.gold_id_deprecated is an ItemId in desktop v1 but an EntityId on the console;
# nothing reads it.
DROPPED = {("D3.Account.DeliveredAchievementReward", "id"),
           ("D3.Account.AccountPartition", "gold_id_deprecated")}
# Bit fields whose bits are an enum's values (desktop and console number the enum differently).
FLAG_FIELDS = {("D3.Account.Digest", "flags"): "D3.Account.Digest.Flags"}
ATTRIBUTE_KEY = ("D3.AttributeSerializer.SavedAttribute", "key")

SCALAR = {"double", "float", "int64", "uint64", "int32", "fixed64", "fixed32", "bool", "uint32",
          "enum", "sfixed32", "sfixed64", "sint32", "sint64"}


def _lookup(fields, name):
    folded = {k.lower(): k for k in fields}
    return folded.get(name.lower())


def upgrade_tables(desktop, console):
    """(messages, fields, enum maps, flag maps, required fields) for the desktop -> console save upgrade,
    reachable from the save roots. Every desktop field must map or be listed as dropped."""
    d_msgs, d_enums, d_defaults = desktop
    c_msgs, c_enums, c_defaults = console
    order, todo = [], [root for _, root in SAVE_ROOTS]
    while todo:
        name = todo.pop(0)
        if name in order:
            continue
        if name not in d_msgs or name not in c_msgs:
            raise ValueError(f"save message {name} is missing from the desktop or console schema")
        order.append(name)
        for _, (_, _, kind, sub) in sorted(d_msgs[name].items(), key=lambda i: i[1][0]):
            if TYPE_NAMES[kind] == "message":
                todo.append(sub)
    index = {name: i for i, name in enumerate(order)}
    fields, enum_maps, flag_maps = [], [], []
    for name in order:
        for field, (number, label, kind, sub) in sorted(d_msgs[name].items(), key=lambda i: i[1][0]):
            if (name, field) in DROPPED:
                continue
            target = RENAMED.get((name, field)) or _lookup(c_msgs[name], field)
            if not target:
                raise ValueError(f"desktop field {name}.{field} has no console counterpart")
            c_number, c_label, c_kind, c_sub = c_msgs[name][target]
            d_type, c_type = TYPE_NAMES[kind], TYPE_NAMES[c_kind]
            if (label == 3) != (c_label == 3):
                raise ValueError(f"{name}.{field}: repeated in one schema only")
            special, extra = 0, -1
            if d_type == "message":
                if c_type != "message" or c_sub != sub:
                    raise ValueError(f"{name}.{field}: message type differs")
                extra = index[sub]
            elif d_type in ("string", "bytes"):
                if c_type not in ("string", "bytes", "message"):
                    raise ValueError(f"{name}.{field}: {d_type} -> {c_type}")
                # Bytes kept as an embedded message (AccountMigration's settings) pass through.
            elif d_type in SCALAR:
                if c_type not in SCALAR:
                    raise ValueError(f"{name}.{field}: {d_type} -> {c_type}")
                if (name, field) == ATTRIBUTE_KEY:
                    special = 1
                elif (name, field) in FLAG_FIELDS:
                    values = FLAG_FIELDS[(name, field)]
                    d_vals, c_vals = d_enums[values], c_enums[values]
                    if set(d_vals) - set(c_vals):
                        raise ValueError(f"{values}: desktop values the console lacks")
                    special, extra = 2, len(flag_maps)
                    flag_maps.append([(d_vals[v], c_vals[v]) for v in sorted(d_vals, key=d_vals.get)])
                elif d_type == "enum":
                    if c_type != "enum" or sub != c_sub:
                        raise ValueError(f"{name}.{field}: enum type differs")
                    d_vals, c_vals = d_enums[sub], c_enums[sub]
                    missing = set(d_vals) - set(c_vals)
                    if missing:
                        raise ValueError(f"{sub}: no console value for {', '.join(sorted(missing))}")
                    pairs = [(d_vals[v], c_vals[v]) for v in sorted(d_vals, key=d_vals.get)]
                    if any(a != b for a, b in pairs):
                        special, extra = 3, len(enum_maps)
                        enum_maps.append(pairs)
            else:
                raise ValueError(f"{name}.{field}: unsupported type {d_type}")
            fields.append((index[name], number, kind, c_number, c_kind, extra, special, f"{name}.{field}"))
    # Fields the console requires: a converted message that lacks one gets its default, or the
    # game's parser (ParseFromArray checks IsInitialized) would refuse the whole file.
    required = []
    for name in order:
        for field, (number, label, kind, sub) in sorted(c_msgs[name].items(), key=lambda i: i[1][0]):
            if label != 2:
                continue
            if TYPE_NAMES[kind] == "message":
                if sub not in index:
                    raise ValueError(f"required console field {name}.{field} has a message type desktop v1 lacks")
                required.append((index[name], number, kind, index[sub], f"{name}.{field}"))
            elif TYPE_NAMES[kind] in ("string", "bytes"):
                # Written empty even where the console declares a text default (Avenger's name):
                # desktop v1 always writes those that its saves hold.
                required.append((index[name], number, kind, -1, f"{name}.{field}"))
            elif TYPE_NAMES[kind] in SCALAR:
                # What a desktop v1 save without the field meant (its declared default) wins,
                # then the console's declared default, then zero.
                desktop_field = next((f for f in d_msgs[name] if (RENAMED.get((name, f)) or
                                      _lookup(c_msgs[name], f)) == field), None)
                default = d_defaults.get((name, desktop_field), c_defaults.get((name, field), "0"))
                if TYPE_NAMES[kind] == "enum":
                    # proto2: an enum's default is its first declared value.
                    values = c_enums[sub]
                    if default in values:
                        default = str(values[default])
                    elif default == "0" and (name, field) not in c_defaults:
                        default = str(next(iter(values.values())))
                elif TYPE_NAMES[kind] == "bool":
                    default = "1" if default == "true" else "0"
                if not re.fullmatch(r"-?\d+", default):
                    raise ValueError(f"required console field {name}.{field}: default {default!r}")
                required.append((index[name], number, kind, int(default), f"{name}.{field}"))
            else:
                raise ValueError(f"required console field {name}.{field}: unsupported type")
    return order, fields, enum_maps, flag_maps, required


def attribute_map(desktop_rows, tables):
    """[(desktop saved id, console saved id)]: a desktop row's attribute, at its console row.
    Hero rows (desktop 0x0xx) go to the console hero table, the others to its account table.
    Attributes the console does not save are left out (dropped on upgrade)."""
    hero = {b: a for a, b in struct.iter_unpack("<ii", tables["hero_attribs"])}
    account = {b: a for a, b in struct.iter_unpack("<ii", tables["account_attribs"])}
    out = []
    for key, attrib in sorted(desktop_rows.items()):
        console = (hero if key < 0x100 else account).get(attrib)
        if console is not None:
            out.append((key, console))
    return out


def desktop_attribute_rows(root):
    """{desktop saved id: attribute number} of desktop v1 (tools/desktop_save.py)."""
    from desktop_save import ACCOUNT, PARTITION, HERO
    enums = (Path(root) / "src/X/Common/Attributes/FastAttribConstantsSwig.h").read_text()
    numbers = {m.group(1): int(m.group(2)) for m in re.finditer(r"^\s*ATTRIBUTE_(\w+)\s*=\s*(\d+),", enums, re.M)}
    return {key: numbers[name] for rows in (ACCOUNT, PARTITION, HERO) for key, name in rows.items()}


def save_key(root):
    text = (Path(root) / _KEY_SOURCE).read_text()
    match = re.search(r"static const uint64 suEncryptionKey = (0x[0-9a-fA-F]+)ULL;", text)
    if not match:
        raise ValueError(f"the save obfuscation key is not in {_KEY_SOURCE}")
    return match.group(1)


def upgrade_include(root, protoc, staged_formats):
    console = _merge(staged_formats["descriptors"].values())
    desktop = desktop_types(root, protoc)
    order, fields, enum_maps, flag_maps, required = upgrade_tables(desktop, console)
    attribs = attribute_map(desktop_attribute_rows(root), staged_formats["tables"])
    lines = ["// Generated by NSDiablo3Decomp tools/desktop_console_formats.py from the player's own",
             "// eboot.bin and the desktop v1 schemas. Private: never commit.",
             f"D3_UPGRADE_KEY({save_key(root)}ULL)"]
    for file, message in SAVE_ROOTS:
        lines.append(f'D3_UPGRADE_ROOT("{file}", {order.index(message)})')
    for i, name in enumerate(order):
        lines.append(f'D3_UPGRADE_MESSAGE({i}, "{name}")')
    for msg, number, kind, c_number, c_kind, extra, special, name in fields:
        lines.append(f"D3_UPGRADE_FIELD({msg}, {number}, {kind}, {c_number}, {c_kind}, {extra}, {special})  // {name}")
    for msg, number, kind, sub, name in required:
        # sub: a message field's message, else a scalar field's default value.
        lines.append(f"D3_UPGRADE_REQUIRED({msg}, {number}, {kind}, {sub})  // {name}")
    for i, pairs in enumerate(enum_maps):
        lines.extend(f"D3_UPGRADE_ENUM({i}, {a}, {b})" for a, b in pairs)
    for i, pairs in enumerate(flag_maps):
        lines.extend(f"D3_UPGRADE_FLAG({i}, {a}, {b})" for a, b in pairs)
    lines.extend(f"D3_UPGRADE_ATTRIB({a:#05x}, {b})" for a, b in attribs)
    return "\n".join(lines) + "\n"
