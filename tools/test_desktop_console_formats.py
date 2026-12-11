# SPDX-License-Identifier: MIT
"""Synthetic tests of the console formats for PS4-only builds; no game file is read."""
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

import desktop_bootstrap
import desktop_console_formats as formats

ROOT = Path(__file__).resolve().parents[1]


def varint(n):
    out = bytearray()
    while True:
        byte = n & 127
        n >>= 7
        out.append(byte | (128 if n else 0))
        if not n:
            return bytes(out)


def field(number, value):
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    return varint(number << 3 | 2) + varint(len(value)) + value


def descriptor(fields, name="M"):
    """A FileDescriptorProto, package T, one message of (name, number, label, type[, sub, default])."""
    body = field(1, name.encode())
    for f in fields:
        raw = field(1, f[0].encode()) + field(3, f[1]) + field(4, f[2]) + field(5, f[3])
        if len(f) > 4 and f[4]:
            raw += field(6, f[4].encode())
        if len(f) > 5:
            raw += field(7, f[5].encode())
        body += field(2, raw)
    return field(1, b"t.proto") + field(2, b"T") + field(4, body)


class ConsoleFormatsTest(unittest.TestCase):
    def test_pins_cover_the_descriptor_inventory(self):
        import json
        inventory = json.loads((ROOT / "config/local_game_data.json").read_text())["descriptors"]
        self.assertEqual(set(formats.DESCRIPTORS), set(inventory))
        for name, (size, sha) in formats.DESCRIPTORS.items():
            self.assertEqual(len(bytes.fromhex(sha)), 32)
            if sha == inventory[name]["sha256"]:
                self.assertEqual(size, inventory[name]["length"])

    def test_staged_is_all_or_nothing(self):
        with TemporaryDirectory() as name:
            metadata = Path(name)
            (metadata / "UI").mkdir()
            self.assertIsNone(formats.staged(desktop_bootstrap.Assets(metadata)))
            (metadata / "console-formats").mkdir()
            (metadata / "console-formats/Account.desc").write_bytes(b"\x0a\x0dAccount.proto")
            with self.assertRaisesRegex(ValueError, "incomplete console formats|not the game's"):
                formats.staged(desktop_bootstrap.Assets(metadata))

    def test_descriptor_parser_reads_fields_and_defaults(self):
        messages, enums, defaults = formats.file_types(descriptor([("a", 1, 2, 17, "", "-1"), ("b", 2, 3, 11, ".T.M")]))
        self.assertEqual(messages["T.M"], {"a": (1, 2, 17, ""), "b": (2, 3, 11, "T.M")})
        self.assertEqual(defaults, {("T.M", "a"): "-1"})

    def test_attribute_map_follows_the_attribute(self):
        tables = {"hero_attribs": struct.pack("<4i", 0, 100, 80, 57),
                  "account_attribs": struct.pack("<2i", 21, 169)}
        self.assertEqual(formats.attribute_map({0x050: 57, 0x059: 169, 0x209: 169, 0x055: 3}, tables),
                         [(0x050, 80), (0x209, 21)])

    def test_upgrade_tables_map_by_name_and_fill_required_fields(self):
        desktop = formats.file_types(descriptor([("version", 100, 1, 13), ("gbid", 101, 1, 17, "", "-1")]))
        console = formats.file_types(descriptor([("gbid", 1, 2, 15), ("version", 2, 2, 13), ("new", 3, 2, 5)]))
        old, new = formats.SAVE_ROOTS, (("x.dat", "T.M"),)
        try:
            formats.SAVE_ROOTS = new
            order, fields, enums, flags, required = formats.upgrade_tables(desktop, console)
        finally:
            formats.SAVE_ROOTS = old
        self.assertEqual(order, ["T.M"])
        self.assertEqual([f[:7] for f in fields], [(0, 100, 13, 2, 13, -1, 0), (0, 101, 17, 1, 15, -1, 0)])
        self.assertEqual([r[:4] for r in required], [(0, 1, 15, -1), (0, 2, 13, 0), (0, 3, 5, 0)])

    def test_save_key_is_read_from_the_source(self):
        self.assertRegex(formats.save_key(ROOT), r"^0x[0-9a-f]{16}$")


if __name__ == "__main__":
    unittest.main()
