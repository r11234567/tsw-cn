"""Thin backward-compatible facade delegating to tswloc.locres (single source of truth)."""
from tswloc.locres import (
    GUID,
    KEY_SLASH_ESC,
    LOCMETA_MAGIC,
    MAGIC,
    asset_text,
    build_locmeta_bytes,
    fstring,
    native_hash,
    patch_culture_invariant_ftext,
    read,
    read_bytes,
    save,
    save_locmeta,
    serialize_string,
    uint,
)

__all__ = [
    'GUID', 'KEY_SLASH_ESC', 'LOCMETA_MAGIC', 'MAGIC',
    'asset_text', 'build_locmeta_bytes', 'fstring', 'native_hash',
    'patch_culture_invariant_ftext', 'read', 'read_bytes', 'save',
    'save_locmeta', 'serialize_string', 'uint',
]
