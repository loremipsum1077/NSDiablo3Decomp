"""Synthetic desktop save v1 tests; no installed game or console save required."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import desktop_save as v1

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / v1.SCHEMA_DIR


class Attribs(unittest.TestCase):
    def test_maps_are_disjoint_with_shared_aggregate_keys(self):
        rows = v1.attribute_includes(ROOT)
        whole = rows['account_attribs.inc'].splitlines()
        account = rows['account_wide_attribs.inc'].splitlines()
        partition = rows['partition_attribs.inc'].splitlines()
        hero = rows['hero_attribs.inc'].splitlines()
        self.assertEqual(whole, account + partition)
        self.assertEqual([len(x) for x in (whole, account, partition, hero)], [26, 11, 15, 37])
        # The first desktop v1 rows never change (saves made before issue 254 hold their keys);
        # issue 254 only appended keys.
        appended = {0x10b, 0x20e, 0x20f, *range(0x06b, 0x075)}
        def canonical(only_old):
            return ''.join(f'{k:03x}:{v}\n' for m in (v1.ACCOUNT, v1.PARTITION, v1.HERO)
                           for k, v in sorted(m.items()) if not (only_old and k in appended)).encode()
        self.assertEqual(hashlib.sha256(canonical(True)).hexdigest(),
                         '6be1e0df11b403983333c2f926b5f33fd715c0c64ff8d7748e62ed7800d862d5')
        self.assertEqual(hashlib.sha256(canonical(False)).hexdigest(), '78f467ff7026590c8585d1f6eca99f2871ff717da6fef9c1fb66255415fc1f45')
        old_keys = (set(v1.ACCOUNT) | set(v1.PARTITION) | set(v1.HERO)) - appended
        for k in appended:
            self.assertGreater(k, max(m for m in old_keys if m & 0xf00 == k & 0xf00))
        keys = set()
        for scope, lines in [(0x100, account), (0x200, partition), (0, hero)]:
            for line in lines:
                key = int(re.search(r'\{ (\d+),', line)[1])
                self.assertEqual(key & 0xf00, scope)
                self.assertNotIn(key, keys)
                keys.add(key)
                for param in (0, 1, 85, 0xfffff):
                    fast_key = (param << 12) | key
                    self.assertEqual((fast_key >> 12, fast_key & 0xfff), (param, key))
        self.assertEqual(v1.HERO[(-4016) & 0xfff], 'LEVEL')


class Schemas(unittest.TestCase):
    KNOWN = {'size'}   # blz::string's, not a message field

    def test_every_message_field_the_game_uses_is_in_the_schemas(self):
        """A copy without a recognised 2.7.7 eboot.bin is built with these schemas, so a field the
        game's source starts to use must be added here too, or that build doesn't compile."""
        fields = set()
        for path in SOURCE.glob('*.proto'):
            fields.update(name.lower() for name in re.findall(
                r'^\s*(?:optional|repeated|required)\s+\S+\s+(\w+)\s*=', path.read_text(), re.M))
        missing = {}
        for path in sorted((ROOT / 'src/X').rglob('*.cpp')):
            for name in re.findall(r'(?:\.|->)\s*(?:set|add|mutable|has|clear)_([a-z0-9_]+)\s*\(',
                                   path.read_text(errors='replace')):
                if name not in fields and 'has_' + name not in fields and name not in self.KNOWN:
                    missing.setdefault(name, path.relative_to(ROOT).as_posix())
        self.assertEqual(missing, {})


# Independently authored sample values. These records exercise the format; they
# are not a substitute for driving the actual desktop game's save manager.
FIXTURES = {
    'Hero': '''version: 1
digest { hero_name: "desktop fixture" hero_id { id_low: 4242 } level: 22 }
items { items { id { id_low: 123456 } item_slot: 7 generator { gb_handle { gbid: 500 } stack_size: 3 } } }
saved_data { active_skills { sno_skill: 1001 rune_type: 3 } sno_traits: 1002 }
saved_quest { sno_quest: 333 current_step_uid: 8 objective_state: 2 objective_state: 1 }
saved_attributes { attributes { key: 12378 value: 15 } }
''',
    'Account': '''version: 1
saved_attributes { attributes { key: 257 value: 2 } }
partitions {
  partition_id: 1 alt_level: 481
  currency_data { currency { id: 1 count: 9900000001 } }
  saved_attributes { attributes { key: 515 value: 481 } }
}
console_data {
  achievement_snapshot {
    achievement_snapshot { achievement_id: 9002 completion: 171717 }
    criteria_snapshot { criteria_id_32_and_flags_8: 1234 quantity_32: 8 }
  }
}
''',
}


def protoc_path():
    # When explicitly supplied, a missing/wrong compiler is a failure, not a skip.
    value = os.environ.get('D3_PROTOC')
    if value:
        return str(Path(value).resolve())
    candidates = [str(ROOT / 'build/game-tools/protoc-2.6.0'), shutil.which('protoc')]
    for path in candidates:
        if path and Path(path).is_file() and subprocess.check_output(
                [path, '--version'], text=True).strip() == 'libprotoc 2.6.0':
            return path
    raise unittest.SkipTest('set D3_PROTOC to the 2.6.0 compiler for the wire round-trip')


# Frozen, authored fixture digests, not console data or descriptor digests.
GOLDEN = {'Hero': '43dfe2d1a7c40dc42698f6038b1971be97e866b9eb0becf1cdaf33b0c97d8b75',
          'Account': 'ffd5a5e2f3ef87064ccce3ee6b31af6f7fed6773ddcf2149b2af1912015f136f'}


class Wire(unittest.TestCase):
    def test_protoc_compile_and_fresh_save_directory_round_trip(self):
        compiler = protoc_path()
        outputs = v1.generate_bindings(ROOT, compiler)
        schemas = list(SOURCE.glob('*.proto'))
        self.assertEqual(len(outputs), 2 * len(schemas))
        self.assertTrue(all(p.suffix in ('.cc', '.h') for p in outputs))
        with tempfile.TemporaryDirectory() as fresh:
            for name, fixture in FIXTURES.items():
                args = [compiler, '-I.', f'{name}.proto']
                msg = f'D3.{name}.SavedDefinition'
                def convert(how, data):
                    return subprocess.run(args + ['--' + how + '=' + msg], cwd=SOURCE,
                                          input=data, stdout=subprocess.PIPE, check=True).stdout
                with self.subTest(name):
                    path = Path(fresh, name)
                    path.write_bytes(convert('encode', fixture.encode()))
                    # Start a new process and parse bytes reopened from disk. Require
                    # that a full text -> wire -> text -> wire cycle keeps every value.
                    self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), GOLDEN[name])
                    restored = convert('decode', path.read_bytes())
                    self.assertEqual(convert('encode', restored), path.read_bytes())
                    for token in re.findall(r'"[^"]+"|(?<![\w])-?\d+\b', fixture):
                        self.assertIn(token.encode(), restored)


if __name__ == '__main__':
    unittest.main()
