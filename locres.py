import collections
import re
import struct
import zlib
from pathlib import Path

MAGIC = bytes.fromhex('0e147475674a03fc4a15909dc3377f1b')
LOCMETA_MAGIC = bytes.fromhex('4fee4ca1684855836c4c46bd70da507c')
GUID = re.compile(rb'\x21\0\0\0([0-9A-Fa-f]{32})\0|\xdf\xff\xff\xff((?:[0-9A-Fa-f]\0){32})\0\0')


def uint(data: bytes, offset: int) -> int:
    return struct.unpack_from('<I', data, offset)[0]


def fstring(data: bytes, offset: int, max_units: int = 1_000_000):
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
    strings = []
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
            if '/' in key:
                raise ValueError(f'cannot serialize a slash in a locres key: {label}')
            hash_value = uint(b, offset)
            offset += 4
            if version:
                localized = strings[uint(b, offset)]
                offset += 4
            else:
                localized, offset = fstring(b, offset)
            identity = f'{namespace}/{key}'
            if identity in entries:
                raise ValueError(f'duplicate locres key {identity!r}: {label}')
            entries[identity] = (hash_value, localized)
    return entries


def read(path) -> dict[str, tuple[int, str]]:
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


def save(path, rows: dict[str, tuple[int, str]]) -> None:
    namespaces = collections.defaultdict(dict)
    table: dict[str, int] = {}
    for identity, (hash_value, text) in sorted(rows.items()):
        namespace, key = identity.rsplit('/', 1)
        if text not in table:
            table[text] = len(table)
        namespaces[namespace][key] = (hash_value, table[text])
    body = bytearray(struct.pack('<I', len(namespaces)))
    for namespace, entries in namespaces.items():
        body.extend(serialize_string(namespace))
        body.extend(struct.pack('<I', len(entries)))
        for key, (hash_value, index) in entries.items():
            body.extend(serialize_string(key))
            body.extend(struct.pack('<II', hash_value, index))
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


def save_locmeta(path, target_name: str, native_culture: str = 'en') -> None:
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
