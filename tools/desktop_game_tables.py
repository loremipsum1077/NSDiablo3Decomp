# SPDX-License-Identifier: MIT
"""Author the desktop gameplay tables; inputs are tracked enums and plain PS4 assets only."""
from __future__ import annotations

import hashlib
import json
import re
import struct
from collections import defaultdict
from pathlib import Path


def _enum(header, prefix):
    """Read explicit integral enumerators. Preserve aliases for named comparisons."""
    return {name: int(value, 0) for name, value in re.findall(
        rf"^\s*({prefix}[A-Z_0-9]+)\s*=\s*(-?(?:0x[\da-fA-F]+|\d+))\s*,",
        header.read_text(), re.M)}


def _varint(data, pos):
    total = 0
    for shift in range(0, 70, 7):
        if pos >= len(data):
            break
        value = data[pos]
        pos += 1
        if shift == 63 and value > 1:
            break
        total |= (value & 127) << shift
        if value < 128:
            return total, pos
    raise ValueError("incomplete or overflowing protobuf varint")


def _fields(data):
    """Yield only this message's fields; never descend into arbitrary byte strings."""
    pos = 0
    while pos < len(data):
        tag, pos = _varint(data, pos)
        field, wire = divmod(tag, 8)
        if field == 0 or field >= 1 << 29:
            raise ValueError("invalid protobuf field number")
        if wire == 0:
            value, pos = _varint(data, pos)
        elif wire in (1, 2, 5):
            if wire == 2:
                size, pos = _varint(data, pos)
            else:
                size = 8 if wire == 1 else 4
            if size > len(data) - pos:
                raise ValueError("truncated protobuf field")
            value, pos = data[pos:pos + size], pos + size
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        yield field, wire, value


def achievement_ids(data):
    # AchievementFile.criteria [3] -> start/advance/fail events [3,4,5] -> id [1].
    events = set()
    for field, wire, criterion in _fields(memoryview(data)):
        if (field, wire) != (3, 2):
            continue
        for child, kind, event in _fields(criterion):
            if child not in (3, 4, 5) or kind != 2:
                continue
            ids = [v for f, w, v in _fields(event) if f == 1 and w == 0]
            if len(ids) != 1 or ids[0] > 0x7fffffff:
                raise ValueError("PS4 criterion event missing a unique int32 ID")
            events.add(ids[0])
    if not events:
        raise ValueError("no criteria event IDs in achievement file")
    return events


# Achievement::gEvents category and operand per event ID, as the console executable's 135-row
# table holds them (AchievementDefines.h:492). The operand picks how DisplayStringFromEvent names a
# criterion (102 monster, 104 quest, 106 conversation/lore, 109 level area, ...); 0 shows no name.
# Plain enumeration numbers only: labels still come from the tracked enum.
_EVENT_ROWS = {
    1: (1, 303), 2: (1, 301), 4: (1, 301), 5: (1, 204), 6: (1, 204), 7: (1, 308),
    8: (1, 222), 9: (1, 304), 10: (1, 0), 11: (1, 0), 13: (1, 0), 14: (1, 0),
    15: (1, 217), 16: (1, 0), 17: (1, 204), 18: (1, 222), 19: (1, 0), 21: (1, 301),
    22: (1, 110), 25: (1, 309), 26: (1, 0), 27: (1, 301), 28: (1, 0), 29: (1, 0),
    30: (1, 0), 31: (1, 0), 32: (1, 0), 33: (1, 0), 34: (1, 0), 101: (2, 102),
    102: (2, 102), 103: (2, 102), 104: (2, 102), 105: (2, 102), 106: (2, 102), 108: (2, 108),
    109: (2, 102), 110: (2, 227), 111: (2, 102), 112: (2, 108), 200: (0, 2), 201: (3, 101),
    206: (3, 207), 207: (3, 0), 208: (3, 101), 209: (3, 101), 210: (3, 111), 211: (3, 207),
    212: (3, 207), 213: (3, 101), 215: (3, 101), 216: (3, 101), 217: (3, 101), 301: (8, 210),
    302: (8, 209), 304: (8, 226), 401: (5, 1), 403: (8, 1), 404: (5, 107), 405: (5, 219),
    406: (5, 104), 407: (5, 109), 408: (5, 109), 410: (5, 1003), 411: (5, 1), 412: (5, 104),
    413: (5, 104), 414: (5, 104), 415: (5, 104), 416: (5, 1), 417: (5, 230), 501: (6, 208),
    504: (6, 0), 505: (6, 101), 506: (6, 101), 507: (6, 208), 508: (6, 225), 509: (6, 225),
    510: (6, 101), 511: (6, 208), 512: (6, 0), 513: (6, 0), 514: (6, 208), 516: (6, 229),
    517: (6, 101), 518: (6, 207), 519: (6, 101), 520: (6, 101), 521: (6, 101), 522: (2, 102),
    523: (6, 0), 524: (6, 0), 525: (6, 0), 526: (6, 0), 527: (6, 0), 528: (6, 0),
    529: (6, 0), 530: (6, 0), 531: (6, 0), 550: (6, 0), 551: (6, 0), 601: (7, 106),
    602: (7, 102), 603: (7, 106), 604: (7, 106), 605: (7, 1004), 700: (9, 1), 701: (9, 0),
    702: (9, 0), 703: (9, 0), 704: (9, 103), 705: (9, 208), 710: (9, 0), 711: (9, 0),
    712: (9, 0), 713: (9, 0), 740: (9, 0), 741: (9, 0), 742: (9, 0), 743: (9, 0),
    744: (9, 0), 745: (9, 0), 760: (9, 101), 761: (9, 101), 762: (9, 101), 763: (9, 101),
    764: (9, 101), 765: (9, 101), 3001: (0, 218), 3002: (0, 302), 3003: (0, 0), 3100: (0, 0),
    3200: (0, 0), 3300: (0, 0), 9999: (0, 0),
}


def achievements(root, assets):
    known = _enum(root / 'src/X/Common/Achievements/AchievementDefines.h', 'ACH_EVENT_')
    labels = {val: key.removeprefix('ACH_EVENT_') for key, val in known.items()}
    files = [name for name in assets.names() if name.replace('\\', '/').lower()
             .rsplit('/', 1)[-1] in ('d3.achievements.pb.bin.achu', 'd3.achievements_console.pb.bin.achu')]
    if not files:
        raise ValueError("PS4 achievement .achu files not found")
    ids = set(labels)
    for name in files:
        ids.update(achievement_ids(assets.read(name)))
    ids.discard(known['ACH_EVENT_NONE'])  # Invalid/sentinel, not an occurrence.
    out = []
    for i in sorted(ids):
        label = labels.get(i, f"EVENT_{i}")
        # Events the console table lacks keep no category or operand (no criterion name).
        category, operand = _EVENT_ROWS.get(i, (0, 0))
        out.append(f'    {{ {category}, {i}, {json.dumps(label.replace("_", " ").title())}, {operand} }},')
    return '\n'.join(out) + '\n'


# SerializeData offset and row stride from GameBalanceDefinition and its row types.
_BALANCE_LAYOUT = {
    'GB_ITEMTYPES': (1, 0x18, 0x60), 'GB_ITEMS': (2, 0x28, 0x320),
    'GB_HIRELINGS': (4, 0x158, 0x58), 'GB_HEROS': (7, 0x88, 0x108),
    'GB_MONSTER_AFFIXES': (18, 0xd8, 0x298),
}


def _span(data, offset):
    pos, size = struct.unpack_from('<II', data, offset)
    if pos > len(data) or size > len(data) - pos:
        raise ValueError("invalid serialized range in PS4 game balance file")
    return data[pos:pos + size]


def balance_names(data):
    if len(data) < 16 + 0x238 or struct.unpack_from('<II', data) != (0xdeadbeef, 2466):
        raise ValueError("not a PS4 game balance definition")
    body = memoryview(data)[16:]
    kind, = struct.unpack_from('<I', body, 12)
    for typ, (n, at, stride) in _BALANCE_LAYOUT.items():
        if kind != n:
            continue
        rows = _span(body, at)
        if len(rows) % stride:
            raise ValueError(f'unsupported {typ} entry size')
        for i in range(0, len(rows), stride):
            at, size = struct.unpack_from('<II', rows, i)
            if not size:  # Tombstone entries have no name.
                continue
            if at > len(body) or size > len(body) - at:
                raise ValueError('unbounded GBHeader name')
            raw = bytes(body[at:at+size])
            if raw[-1] or b'\0' in raw[:-1]:
                raise ValueError('unbounded GBHeader string')
            yield typ, raw[:-1].decode('ascii')


def _gb_rule(slot):
    # Desktop aliases for semantic slots without a mechanical asset-name spelling.
    aliases = {
        'PLAYER_DEFAULT': 'Barbarian', 'ITEM_QUIVER': 'Quiver_001',
        'ITEM_D3_CE_WINGS': 'AngelWings_Blue', 'ITEM_HOTS_CE_WINGS': 'BugWings',
        'ITEM_X1_CE_PET': 'X1_SpectralHound_Skull_promo_01', 'ITEM_WOD_CE_FLAG': 'WoDFlag',
        'ITEM_X1_PREORDER_WINGS': 'x1_AngelWings_Imperius', 'ITEM_GEM_OF_EASE': 'Unique_Gem_003_x1',
        'UNK_30': 'Unique_Gem_003_x1_PTR', 'UNK_64': 'Crafting_Legendary_Primal_01',
        'UNK_65': 'SwarmRiftKey', 'UNK_94': 'GreaterLootRunKey',
        'ITEM_CRAFTING_NORMAL': 'Crafting_AssortedParts_01', 'COMMON_SCRAP': 'Crafting_AssortedParts_01',
        'ITEM_CRAFTING_MAGIC': 'Crafting_Magic_01', 'ITEM_CRAFTING_RARE': 'Crafting_Rare_01',
        'ITEM_DEATHS_BREATH': 'Crafting_Looted_Reagent_01', 'FORGOTTEN_SOUL': 'Crafting_Legendary_01',
        'CURRENCY_GOLD': 'Gold1', 'CURRENCY_BLOODSHARDS': 'HoradricRelic',
        'HQ_CURSED_REALM_DROPPED_REAGENT': 'px_DevilsHand_TestGlobe_Dropped',
    }
    if slot.startswith('PLAYER_'):
        kind = 'GB_HEROS'
    elif slot.startswith('HIRELING_'):
        kind = 'GB_HIRELINGS'
    elif slot.startswith('ITEMTYPE_'):
        kind = 'GB_ITEMTYPES'
    elif slot.startswith('MONSTER_AFFIX_'):
        kind = 'GB_MONSTER_AFFIXES'
    else:
        kind = 'GB_ITEMS'
    if slot in aliases:
        return kind, aliases[slot]
    for prefix, pattern in (('PORTRAIT_PARAGON_', 'Cosmetic_Portrait_Paragon_{}'),
                            ('ITEM_ACT_BOUNTY_REAGENT_', 'p2_ActBountyReagent_{:02d}'),
                            ('ITEM_STRANGLETHORN_', 'GreenHillsOfStranglethorn{:02d}'),
                            ('ITEM_BLACKROCK_LEDGER_', 'BlackRockLedger{:02d}')):
        if slot.startswith(prefix):
            return kind, pattern.format(int(slot[len(prefix):]))
    if slot.startswith('ITEM_GEM_CONVERT_'):
        return kind, 'p3_Gem_Convert_' + slot[17:].title()
    if slot.endswith('_MAX_RANK'):
        # ItemCrafting_GetGemTier has ten console tiers; use the expansion's top tier.
        return kind, 'x1_' + slot[5:-9].title() + '_10'
    for prefix in ('MONSTER_AFFIX_', 'ITEMTYPE_', 'HIRELING_', 'PLAYER_', 'CURRENCY_', 'ITEM_'):
        if slot.startswith(prefix):
            return kind, slot[len(prefix):]
    return kind, slot


def gbids(root, assets):
    names = defaultdict(dict)
    # Only consume plain GameBalance assets. SNO-number and ordinary file names both work.
    for path in assets.names('gamebalance/'):
        if not path.lower().endswith('.gam'):
            continue
        for kind, name in balance_names(assets.read(path)):
            key = _normalize(name)
            names[kind].setdefault(key, set()).add(name)
    enums = _enum(root / 'src/X/Common/GlobalSNO.h', 'GLOBALGBID_')
    if sorted(i for i in enums.values() if i >= 0) != list(range(123)):
        raise ValueError('expected contiguous 2.7.7 global GBID slots')
    out = []
    for slot, ordinal in sorted(enums.items(), key=lambda r: r[1]):
        if ordinal < 0:
            continue
        kind, wanted = _gb_rule(slot.removeprefix('GLOBALGBID_'))
        options = names[kind].get(_normalize(wanted), set())
        if len(options) != 1:
            raise ValueError(f'{slot}: expected one {kind} balance row for {wanted}, found {len(options)}')
        name, = options
        if len(name) >= 64:
            raise ValueError(f'{slot} balance name too long')
        out.append(f'    {{ {slot}, {json.dumps(name)}, {kind} }},')
    return '\n'.join(out) + '\n'


def _normalize(s):
    return re.sub(r'[^a-z0-9]', '', s.lower())


# The console's own table (51 rows of attribute, parameter, global SNO, effect tag; little-
# endian <iiiI), when staged from the player's eboot.bin as actor-particles.bin, checked by this
# SHA-256; only the hash is kept here. The recipe below misses 7 of the console's effects and
# adds 7 it doesn't have.
CONSOLE_ACTOR_PARTICLES_SHA256 = '16e0aa39b752c183398562e7f8ecf03f46f9592b4d79c2f5ab5b34c9f8044410'
ACTOR_PARTICLES_FILE = 'actor-particles.bin'


def actor_particles(root, table=None):
    if table is not None:
        if len(table) != 51 * 16 or hashlib.sha256(table).hexdigest() != CONSOLE_ACTOR_PARTICLES_SHA256:
            raise ValueError('the staged actor particle table is not the console\'s')
        return ''.join(f'    {{ {a}, {p}, {s}, {t}u }},\n' for a, p, s, t in struct.iter_unpack('<iiiI', table))
    common = root / 'src/X/Common'
    attr = _enum(common / 'Attributes/FastAttribConstantsSwig.h', 'ATTRIBUTE_')
    buff = _enum(common / 'Attributes/FastAttribConstants.h', 'ABT_')
    tag = _enum(common / 'TagMaps/ActorTags.h', 'TAG_ACTOR_EFFECT_')
    sno = _enum(common / 'GlobalSNO.h', 'GLOBALSNO_')
    # Effects for persistent status flags. No raw build-specific IDs in the recipes.
    flags = {
        'COLD_AURA':'COLD_AURA', 'FIRE_AURA':'FIRE_AURA', 'POISON_AURA':'POISON_AURA',
        'LIGHTNING_AURA':'LIGHTNING_AURA', 'FEARED':'FEARED', 'CHARMED':'CHARMED',
        'STUNNED':'STUNNED', 'BLIND':'BLIND', 'STEALTHED':'STEALTHED', 'WEBBED':'WEBBED',
        'CHAMPION_GHOSTLY':'GHOSTLY', 'REINCARNATION_BUFF':'REINCARNATION_BUFF',
        'BUSY':'BUSY', 'NECROMANCER_CURSED':'CURSED', 'IS_PLAYER_DECOY':'CLONED',
        'RESURRECTED':'RESURRECTION', 'QUEST_MONSTER_EFFECT':'QUEST_MOB',
    }
    timed = {k:k for k in (
        'WEAKENED QUICKSAND_DEBUFF LIGHTNING_SHIELD LIGHTNING_SPEED STATIC_CHARGE INTENSIFY '
        'TAUNT SNAKEMAN_MELEE_STEALTH MAGHDA_SHIELD HOODEDNIGHTMARE_BONEARMOR '
        'SHRINE_DESECRATED SNAKEMAN_ELECTRIC_BURST ELECTRICEEL_ELECTRIC_BURST '
        'SANDMONSTER_SANDWALL SANDMONSTER_SANDPILE_SPAWN CORRUPT_ANGEL_UNHOLY_SHIELD '
        'POWERUP_ATTACK_SPEED POWERUP_INVULNERABILITY POWERUP_STEALTH').split()}
    timed.update({'ARCANEDOT':'ARCANE_DOT', 'LIGHTNINGDOT':'LIGHTNING_DOT',
                  'FRENZY_AFFIX':'MONSTERAFFIX_FRENZY', 'SUCCUBUS_BLOODSTAR':'SUCCUBUS_BLOODSTAR_DEBUFF',
                  'FALLEN_CHAMPION_LEADER_SHOUT_BUFF':'FALLEN_CHAMPION_LEADER_SHOUT'})
    # Look up the affected actor's effect tag, rather than unconditionally attaching a
    # particle from one class or monster. The destination slot is inactive if it has no tag.
    tagged_flags = {'CHILLED':'CHILLED_PARTICLE', 'SLOW':'SLOWED_EFFECTGROUP',
                    'FROZEN':'FROZEN_EFFECTGROUP', 'BURROWED':'BURROWED_EFFECTGROUP'}
    tagged_buffs = {'PLAGUED':'PLAGUED_EFFECTGROUP', 'BURNING':'BURNING_EFFECTGROUP',
                    'POISONED':'POISON_DOT_EFFECTGROUP', 'HOLYDOT':'HOLY_DOT_EFFECTGROUP',
                    'BURROWED':'BURROWED_EFFECTGROUP', 'PORTALMONSTER_BURROWED':'BURROWED_EFFECTGROUP'}

    def global_sno(name):
        for p in ('GLOBALSNO_EFFECTGROUP_', 'GLOBALSNO_EFFECT_GROUP_'):
            if p + name in sno:
                return sno[p + name]
        raise ValueError('missing global effect for ' + name)

    rows = []
    for recipe, timed_buff, uses_tag in ((flags, False, False), (timed, True, False),
                                         (tagged_flags, False, True), (tagged_buffs, True, True)):
        for state, effect in recipe.items():
            a = attr['ATTRIBUTE_' + ('BUFF_VISUAL_EFFECT' if timed_buff else state)]
            param = buff['ABT_' + state] if timed_buff else -1
            s = -1 if uses_tag else global_sno(effect)
            t = tag['TAG_ACTOR_EFFECT_' + effect] if uses_tag else 0xffffffff
            rows.append((a, param, s, t))
    if len(rows) != 51 or len({r[:2] for r in rows}) != 51:
        raise ValueError('expected 51 distinct appearance attribute keys')
    return ''.join(f'    {{ {a}, {p}, {s}, {t}u }},\n' for a,p,s,t in rows)


def controller_map():
    # GameSwig BUTTON_* numbering is face, shoulders, triggers, D-pad, menu, clicks.
    # The host reports A, B, X, Y, two clicks, shoulders, triggers, +, -, L/U/R/D.
    # Host A is the action/confirm button (also Enter/Space); B cancels (Esc).
    # Both modes use one prompt per physical button. Icon spellings follow
    # ControllerSchemeDefinition's fallback and InputNX64's full-pad aliases.
    pads = (0, 1, 3, 2, 6, 7, 8, 9, 13, 15, 12, 14, 10, 11, 4, 5)
    icons = ('button2', 'button1', 'button3', 'button4', 'l1', 'r1', 'l2', 'r2',
             'up', 'down', 'left', 'right', 'plus', 'minus', 'l3', 'r3')
    output = []
    for mode in ('MAP_GAME', 'MAP_UI'):
        for action, bit in enumerate(pads):
            icon = icons[action]
            mask = 1 << bit
            output.append(f'    NPAD_JOY_FULL_MAP[{mode}][{action}] = '
                          f'{{ {{ {mask:#x} }}, {{ {mask:#x} }}, {action}, "{icon}", "{{icon:{icon}}}" }};')
    return '\n'.join(output) + '\n'


def generate(root, assets, *, allow_partial=False):
    """Omit genuinely unavailable files in preview; malformed supplied assets always fail."""
    staged = ACTOR_PARTICLES_FILE in assets.names()
    tables = {'actor_particles.inc': actor_particles(root, assets.read(ACTOR_PARTICLES_FILE) if staged else None),
              'button_maps.inc': controller_map()}
    if not allow_partial or any(name.lower().endswith('.achu') for name in assets.names()):
        tables['achievement_events.inc'] = achievements(root, assets)
    if not allow_partial or any(name.lower().endswith('.gam') for name in assets.names('gamebalance/')):
        tables['gbid_rows.inc'] = gbids(root, assets)
    return tables
