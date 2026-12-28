"""UE4 .locres (v0-v3 read, v1/v2 write), .locmeta, and .uexp FText binary helpers.

Layer 1 (L1): depends only on Python stdlib.
"""
from __future__ import annotations

import collections
import re
import struct
import zlib
from pathlib import Path

MAGIC = bytes.fromhex('0e147475674a03fc4a15909dc3377f1b')
LOCMETA_MAGIC = bytes.fromhex('4fee4ca1684855836c4c46bd70da507c')
KEY_SLASH_ESC = '\x1f'
GUID = re.compile(rb'\x21\0\0\0([0-9A-Fa-f]{32})\0|\xdf\xff\xff\xff((?:[0-9A-Fa-f]\0){32})\0\0')


def uint(data: bytes, offset: int) -> int:
    return struct.unpack_from('<I', data, offset)[0]


def fstring(data: bytes, offset: int, max_units: int = 1_000_000) -> tuple[str, int]:
    size = struct.unpack_from('<i', data, offset)[0]
    if not size:
        return '', offset + 4
    if abs(size) > max_units:
        raise ValueError('invalid string length')
    width, encoding = (1, 'utf-8') if size > 0 else (2, 'utf-16-le')
    end = offset + 4 + abs(size) * width
    if end > len(data) or data[end - width:end] != bytes(width):
        raise ValueError('missing FString terminator')
    return data[offset + 4:end - width].decode(encoding), end


def read_bytes(b: bytes, label: str = '<bytes>') -> dict[str, tuple[int, str]]:
    version = b[16] if b.startswith(MAGIC) else 0
    if version not in (0, 1, 2, 3):
        raise ValueError(f'locres version {version}: {label}')
    offset = 0
    strings: list[str] = []
    if version:
        index = struct.unpack_from('<q', b, 17)[0]
        count = uint(b, index)
        index += 4
        for _ in range(count):
            string, index = fstring(b, index)
            strings.append(string)
            if version >= 2:
                index += 4
        offset = 29 if version >= 2 else 25
    namespaces = uint(b, offset)
    offset += 4
    entries: dict[str, tuple[int, str]] = {}
    for _ in range(namespaces):
        namespace, offset = fstring(b, offset + (4 if version >= 2 else 0))
        count = uint(b, offset)
        offset += 4
        for _ in range(count):
            key, offset = fstring(b, offset + (4 if version >= 2 else 0))
            safe_key = key.replace('/', KEY_SLASH_ESC) if '/' in key else key
            hash_value = uint(b, offset)
            offset += 4
            if version:
                localized = strings[uint(b, offset)]
                offset += 4
            else:
                localized, offset = fstring(b, offset)
            identity = f'{namespace}/{safe_key}'
            if identity in entries:
                raise ValueError(f'duplicate locres key {identity!r}: {label}')
            entries[identity] = (hash_value, localized)
    return entries


def read(path: str | Path) -> dict[str, tuple[int, str]]:
    p = Path(path)
    return read_bytes(p.read_bytes(), str(p))


def native_hash(source: str) -> int:
    """Compute Unreal FCrc::StrCrc32 over UTF-16 code units."""
    utf16 = source.encode('utf-16-le')
    wide = bytearray(len(utf16) * 2)
    wide[0::4], wide[1::4] = utf16[0::2], utf16[1::2]
    return zlib.crc32(wide)


def serialize_string(text: str) -> bytes:
    if not text:
        return bytes(4)
    if text.isascii():
        return struct.pack('<i', len(text) + 1) + text.encode('ascii') + b'\0'
    data = text.encode('utf-16-le') + b'\0\0'
    return struct.pack('<i', -(len(data) // 2)) + data


def save(path: str | Path, rows: dict[str, tuple[int, str]], *, version: int = 2) -> None:
    """Serialize .locres (v1 or v2 Optimized_CRC32) and verify round-trip."""
    if version not in (1, 2):
        raise ValueError(f'unsupported locres save version: {version}')
    namespaces: dict[str, dict[str, tuple[int, int]]] = collections.defaultdict(dict)
    table: dict[str, int] = {}
    ref_counts: collections.Counter[str] = collections.Counter()
    total_entries = 0
    for identity, (hash_value, text) in sorted(rows.items()):
        namespace, raw_key = identity.rsplit('/', 1)
        key = raw_key.replace(KEY_SLASH_ESC, '/') if KEY_SLASH_ESC in raw_key else raw_key
        if text not in table:
            table[text] = len(table)
        ref_counts[text] += 1
        namespaces[namespace][key] = (hash_value, table[text])
        total_entries += 1
    body = bytearray(struct.pack('<I', len(namespaces)))
    for namespace, entries in namespaces.items():
        if version >= 2:
            body.extend(struct.pack('<I', native_hash(namespace)))
        body.extend(serialize_string(namespace))
        body.extend(struct.pack('<I', len(entries)))
        for key, (hash_value, index) in entries.items():
            if version >= 2:
                body.extend(struct.pack('<I', native_hash(key)))
            body.extend(serialize_string(key))
            body.extend(struct.pack('<II', hash_value, index))
    if version >= 2:
        header = MAGIC + b'\x02' + struct.pack('<qI', 29 + len(body), total_entries)
        strings = struct.pack('<I', len(table)) + b''.join(
            serialize_string(s) + struct.pack('<i', ref_counts[s]) for s in table
        )
    else:
        header = MAGIC + b'\x01' + struct.pack('<q', 25 + len(body))
        strings = struct.pack('<I', len(table)) + b''.join(map(serialize_string, table))
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(header + body + strings)
    if read(target) != rows:
        raise ValueError(f'locres round-trip mismatch: {target}')


def build_locmeta_bytes(target_name: str, native_culture: str = 'en') -> bytes:
    """Serialize a version-0 UE4 .locmeta header pointing at `<native_culture>/<target_name>.locres`."""
    return (
        LOCMETA_MAGIC
        + b'\x00'
        + serialize_string(native_culture)
        + serialize_string(f'{native_culture}/{target_name}.locres')
    )


def save_locmeta(path: str | Path, target_name: str, native_culture: str = 'en') -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(build_locmeta_bytes(target_name, native_culture))


def asset_text(data: bytes):
    """Yield (namespace/key, source) for serialized Base FText with GUID keys in .uexp data."""
    for match in GUID.finditer(data):
        start = match.start()
        candidates = []
        for back in range(4, min(512, start - 5) + 1):
            at = start - back
            size = struct.unpack_from('<i', data, at)[0]
            if at + 4 + (size if size >= 0 else -size * 2) != start or data[at - 1] != 0:
                continue
            flags = uint(data, at - 5)
            if flags & ~31 or flags & 2:
                continue
            try:
                namespace, end = fstring(data, at, 507)
            except (UnicodeError, ValueError, struct.error):
                continue
            if end == start and all(ch.isprintable() for ch in namespace):
                candidates.append(namespace)
        if len(set(candidates)) != 1:
            continue
        try:
            source, _ = fstring(data, match.end(), 20_000)
        except (UnicodeError, ValueError, struct.error):
            continue
        if not source or not all(ch.isprintable() or ch in '\n\r\t' for ch in source):
            continue
        key = match[1].decode('ascii') if match[1] else match[2].decode('utf-16-le')
        yield f'{candidates[0]}/{key}', source


def patch_culture_invariant_ftext(
    uasset: bytes,
    uexp: bytes,
    old_ascii: str,
    new_text: str,
) -> tuple[bytes, bytes]:
    """Patch a unique CultureInvariant FText in a single-export UE4 .uasset/.uexp pair."""
    if not old_ascii.isascii() or not old_ascii:
        raise ValueError(f'old_ascii must be a non-empty ASCII string: {old_ascii!r}')
    if not uasset.startswith(b'\xc1\x83\x2a\x9e') or uexp[-4:] != b'\xc1\x83\x2a\x9e':
        raise ValueError('Invalid UE4 .uasset/.uexp package magic')

    cv_cnt = struct.unpack_from('<i', uasset, 20)[0]
    if cv_cnt < 0 or 24 + cv_cnt * 20 >= len(uasset):
        raise ValueError(f'Invalid CustomVersions count: {cv_cnt}')
    p = 24 + cv_cnt * 20
    total_hdr = struct.unpack_from('<i', uasset, p)[0]
    p += 4
    if total_hdr != len(uasset):
        raise ValueError(f'TotalHeaderSize mismatch: {total_hdr} != {len(uasset)}')
    _, p = fstring(uasset, p)
    p += 4
    _, name_off = struct.unpack_from('<ii', uasset, p)
    p += 8
    p += 8
    exp_cnt, exp_off = struct.unpack_from('<ii', uasset, p)
    if exp_cnt != 1 or exp_off <= 0 or exp_off >= len(uasset):
        raise ValueError(f'Unsupported ExportCount={exp_cnt} or ExportOffset={exp_off}')

    old_serial = struct.pack('<qq', len(uexp) - 4, len(uasset))
    if uasset.count(old_serial, exp_off) != 1:
        raise ValueError('Could not uniquely locate Export[0] SerialSize/SerialOffset in .uasset')
    serial_size_off = uasset.index(old_serial, exp_off)

    old_bulk = struct.pack('<q', len(uasset) + len(uexp) - 4)
    if uasset[:name_off].count(old_bulk) != 1:
        raise ValueError('Could not uniquely locate BulkDataStartOffset in .uasset')
    bulk_off_pos = uasset[:name_off].index(old_bulk)

    old_fstr = struct.pack('<i', len(old_ascii) + 1) + old_ascii.encode('ascii') + b'\x00'
    needle = b'\x02\x00\x00\x00\xff\x01\x00\x00\x00' + old_fstr
    if uexp.count(needle) != 1:
        raise ValueError(f'CultureInvariant FText {old_ascii!r} occurrence count={uexp.count(needle)} (expected 1)')
    ftext_off = uexp.index(needle)
    prop_size_off = ftext_off - 9
    if prop_size_off < 0:
        raise ValueError('Invalid FPropertyTag offset')
    if struct.unpack_from('<i', uexp, prop_size_off)[0] != len(needle) or uexp[ftext_off - 5:ftext_off] != b'\x00' * 5:
        raise ValueError('Unexpected FPropertyTag layout before CultureInvariant FText')

    new_fstr = serialize_string(new_text)
    delta = len(new_fstr) - len(old_fstr)
    new_uexp = bytearray(uexp[:ftext_off + 9] + new_fstr + uexp[ftext_off + 9 + len(old_fstr):])
    struct.pack_into('<i', new_uexp, prop_size_off, len(needle) + delta)

    new_uasset = bytearray(uasset)
    struct.pack_into('<q', new_uasset, serial_size_off, len(new_uexp) - 4)
    struct.pack_into('<q', new_uasset, bulk_off_pos, len(uasset) + len(new_uexp) - 4)
    return bytes(new_uasset), bytes(new_uexp)
