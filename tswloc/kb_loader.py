"""Unified read-only loader for the external kb/ knowledge base.

Supports loading from either:
- a local directory (`kb_dir`), or
- an embedded `kb/` snapshot inside an input `ZipFile`.

While dictionary cleanup is deferred, missing `kb/dictionaries/*.json` files fall back
read-only to the legacy repository `dictionaries/` directory without modifying it.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zipfile import ZipFile

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent
_SLOT_RE = re.compile(r'\{\{([a-zA-Z0-9_:.-]+)\}\}')
_FLAG_MAP = {'I': re.I, 'M': re.M, 'S': re.S}


def compile_flags(flag_str: str = '') -> int:
    val = 0
    for ch in (flag_str or '').upper():
        if ch not in _FLAG_MAP:
            raise ValueError(f'Unknown regex flag: {ch!r}')
        val |= _FLAG_MAP[ch]
    return val


@dataclass
class KnowledgeBase:
    """In-memory snapshot of kb/ prompts, examples, rules, and policies."""

    root: Path | None
    prompts: dict[str, str] = field(default_factory=dict)
    examples: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    rules: dict[str, Any] = field(default_factory=dict)
    policies: dict[str, Any] = field(default_factory=dict)
    sha256: str = ''

    def load_examples(self, role: str, *, only_enabled: bool = True) -> list[dict[str, Any]]:
        rows = self.examples.get(role, [])
        if only_enabled:
            return [r for r in rows if r.get('enabled', True)]
        return list(rows)

    def format_examples_block(self, role: str) -> str:
        items = self.load_examples(role, only_enabled=True)
        if not items:
            return ''
        if role == 'lore':
            lines = []
            for idx, it in enumerate(items, 1):
                if it.get('bad_zh'):
                    lines.append(
                        f'翻译腔反例→润色正例{idx}：{it["src"]} ｜ 反例：{it["bad_zh"]} ｜ 正例：{it["zh"]}'
                    )
                else:
                    lines.append(f'范例：{it["src"]} -> {it["zh"]}')
            return '\n'.join(lines)
        pairs = [f'{it["src"]} -> {it["zh"]}' for it in items]
        return '范例：' + '；'.join(pairs) + '。'

    def render_prompt(self, name: str, **variables: str) -> str:
        """Render a Markdown prompt template with {{slot}} substitution."""
        if name not in self.prompts:
            raise KeyError(f'Prompt template not found in kb/prompts: {name!r}')
        text = self.prompts[name].strip()

        def _resolve(match: re.Match[str]) -> str:
            token = match.group(1)
            if token in variables:
                return variables[token]
            if token.startswith('examples:'):
                role = token.split(':', 1)[1]
                return self.format_examples_block(role)
            if token in self.prompts:
                return self.prompts[token].strip()
            return match.group(0)

        # Up to 2 passes allow nested slots (e.g. critic.md -> critic_checks.md).
        for _ in range(2):
            updated = _SLOT_RE.sub(_resolve, text)
            if updated == text:
                break
            text = updated
        return text.strip()

    def load_rules(self, *, stage: str | None = None, only_enabled: bool = True) -> list[dict[str, Any]]:
        """Return rule entries from all list-based rule files (hard_reject, p1_blockers, review_selectors, writeback_guard)."""
        out: list[dict[str, Any]] = []
        for rule_file in ('hard_reject', 'p1_blockers', 'review_selectors', 'writeback_guard'):
            payload = self.rules.get(rule_file)
            if not isinstance(payload, dict):
                continue
            for entry in payload.get('rules', ()):
                if only_enabled and not entry.get('enabled', True):
                    continue
                if stage is not None and stage not in (entry.get('stages') or ()):
                    continue
                out.append(entry)
        return out

    def load_dlc_selection(self) -> dict[str, Any]:
        return dict(self.policies.get('dlc_selection', {}))

    def get_post_normalize(self) -> dict[str, Any]:
        return dict(self.rules.get('post_normalize', {}))

    def get_stopwords(self) -> dict[str, Any]:
        return dict(self.rules.get('stopwords_and_safe', {}))

    def get_inherit_filters(self) -> dict[str, Any]:
        return dict(self.rules.get('inherit_filters', {}))

    def render_role_system_prompt(
        self,
        role: str,
        dossier_block: str = '',
        *,
        is_repair: bool = False,
    ) -> str:
        """Compose system prompt strictly from kb/prompts/core_rules.md + roles/<role>.md (+ optional dossier)."""
        key = f'roles/{role}' if f'roles/{role}' in self.prompts else 'roles/general'
        core = self.render_prompt('core_rules') if 'core_rules' in self.prompts else ''
        role_txt = self.render_prompt(key)
        parts = [p for p in (core, role_txt) if p]
        if dossier_block and dossier_block.strip():
            parts.append(dossier_block.strip())
        if is_repair:
            parts.append('【返修要求】当前为单条返修，请严格根据用户消息中的缺陷原因与参考译文修正，不得保留旧译错误。')
        return '\n\n'.join(parts).strip()

    def build_zip_snapshot_entries(self, prefix: str = 'kb/') -> list[tuple[str, bytes]]:
        """Return [(zip_path, raw_bytes), ...] for embedding this kb/ directory into an input ZIP."""
        if not self.root or not self.root.is_dir():
            raise ValueError('Cannot build ZIP snapshot without a local kb/ root directory')
        norm_prefix = prefix if prefix.endswith('/') else (prefix + '/')
        entries: list[tuple[str, bytes]] = []
        for p in sorted(self.root.rglob('*')):
            if p.is_file():
                rel = p.relative_to(self.root).as_posix()
                entries.append((f'{norm_prefix}{rel}', p.read_bytes()))
        return entries

    def load_raw_dictionaries(self, repo_root: Path | None = None) -> dict[str, Any]:
        """Read-only dictionary loader: prefers kb/dictionaries/, falls back to legacy repo dictionaries/."""
        base = repo_root or (self.root.parent if self.root else DEFAULT_REPO_ROOT)
        kb_dict = (self.root / 'dictionaries') if self.root else None
        use_kb = bool(kb_dict and (kb_dict / 'L1_global.json').is_file())
        ddir = kb_dict if use_kb else (base / 'dictionaries')

        l1_path = ddir / 'L1_global.json'
        l1 = json.loads(l1_path.read_text(encoding='utf-8-sig')) if l1_path.is_file() else {}
        l2 = {}
        l2_dir = ddir / 'L2_region'
        if l2_dir.is_dir():
            for p in sorted(l2_dir.glob('*.json')):
                l2[p.stem] = json.loads(p.read_text(encoding='utf-8-sig'))
        l3 = {}
        l3_dir = ddir / 'L3_dlc'
        if l3_dir.is_dir():
            for p in sorted(l3_dir.glob('*.json')):
                l3[p.stem] = json.loads(p.read_text(encoding='utf-8-sig'))
        routes_path = ddir / 'routes.json'
        routes = json.loads(routes_path.read_text(encoding='utf-8-sig')) if routes_path.is_file() else {}
        return {'source': str(ddir), 'L1': l1, 'L2': l2, 'L3': l3, 'routes': routes}


def _digest_items(items: list[tuple[str, bytes]]) -> str:
    h = hashlib.sha256()
    for rel, raw in sorted(items, key=lambda pair: pair[0]):
        h.update(rel.encode('utf-8'))
        h.update(b'\0')
        h.update(raw)
        h.update(b'\0')
    return h.hexdigest()


def _ingest_entry(kb: KnowledgeBase, rel: str, raw: bytes) -> None:
    rel_norm = rel.replace('\\', '/')
    if rel_norm.startswith('prompts/') and rel_norm.endswith('.md'):
        name = rel_norm[len('prompts/'):-3]
        kb.prompts[name] = raw.decode('utf-8-sig')
    elif rel_norm.startswith('examples/') and rel_norm.endswith('.json'):
        name = rel_norm[len('examples/'):-5]
        kb.examples[name] = json.loads(raw.decode('utf-8-sig'))
    elif rel_norm.startswith('rules/') and rel_norm.endswith('.json'):
        name = rel_norm[len('rules/'):-5]
        kb.rules[name] = json.loads(raw.decode('utf-8-sig'))
    elif rel_norm.startswith('policies/') and rel_norm.endswith('.json'):
        name = rel_norm[len('policies/'):-5]
        kb.policies[name] = json.loads(raw.decode('utf-8-sig'))


def load_kb(
    kb_dir: Path | None = None,
    *,
    zip_file: ZipFile | None = None,
    zip_prefix: str = 'kb/',
) -> KnowledgeBase:
    """Load the knowledge base from a local folder or a ZipFile snapshot."""
    digested: list[tuple[str, bytes]] = []
    if zip_file is not None:
        kb = KnowledgeBase(root=None)
        for info in zip_file.infolist():
            name = info.filename.replace('\\', '/')
            if info.is_dir() or not name.startswith(zip_prefix):
                continue
            rel = name[len(zip_prefix):]
            if not rel:
                continue
            raw = zip_file.read(info.filename)
            digested.append((rel, raw))
            _ingest_entry(kb, rel, raw)
        kb.sha256 = _digest_items(digested)
        return kb

    target = Path(kb_dir) if kb_dir is not None else (DEFAULT_REPO_ROOT / 'kb')
    if not target.is_dir():
        raise FileNotFoundError(f'kb directory not found: {target}')
    kb = KnowledgeBase(root=target)
    for p in sorted(target.rglob('*')):
        if not p.is_file():
            continue
        rel = p.relative_to(target).as_posix()
        raw = p.read_bytes()
        digested.append((rel, raw))
        _ingest_entry(kb, rel, raw)
    kb.sha256 = _digest_items(digested)
    return kb
