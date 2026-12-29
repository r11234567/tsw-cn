"""Evidence-backed route dossiers. External input is never injected without verification."""
from __future__ import annotations

import json
import re

from pathlib import Path
from typing import Any, Callable

import requests

from .kb_loader import KnowledgeBase
from .text_utils import safe_json_loads


SCHEMA = 3
_LANG = {'de_at': 'de', 'ch': 'de', 'jp': 'ja', 'fr': 'fr', 'cz': 'cs', 'nl': 'nl'}


def _clean(value, limit=800):
    if not isinstance(value, str):
        return ''
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]*>|\[/?INST\]', '', value)).strip()[:limit]


def _fetch_pages(queries: list[str], region: str) -> dict:
    """Batch exact titles and redirects, trying English for missing local titles."""
    evidence = {}
    for lang in dict.fromkeys((_LANG.get(region, 'en'), 'en')):
        missing = [q for q in queries if q not in evidence]
        if not missing:
            break
        origin = f'https://{lang}.wikipedia.org'
        for start in range(0, len(missing), 10):
            batch = missing[start:start + 10]
            try:
                response = requests.get(
                    origin + '/w/api.php', timeout=(4, 10), allow_redirects=False,
                    headers={'User-Agent': 'TSWLocStudio/10 (https://github.com/r11234567/tsw-cn)'},
                    params={'action': 'query', 'format': 'json', 'formatversion': 2, 'redirects': 1,
                            'prop': 'extracts|pageprops', 'exintro': 1, 'explaintext': 1, 'exlimit': len(batch),
                            'exchars': 1000, 'titles': '|'.join(batch)},
                )
                response.raise_for_status()
                result = response.json()['query']
                aliases = {r['from']: r['to'] for field in ('normalized', 'redirects')
                           for r in result.get(field, [])}
                pages = result['pages']
                if isinstance(pages, dict):
                    pages = pages.values()
                by_title = {p['title']: p for p in pages if p.get('ns', 0) == 0}
                for query in batch:
                    title = query
                    for _ in range(4):
                        title = aliases.get(title, title)
                    page = by_title.get(title) or {}
                    extract = _clean(page.get('extract'), 1000)
                    pid = page.get('pageid')
                    if (extract and type(pid) is int and pid > 0 and 'missing' not in page
                            and 'disambiguation' not in (page.get('pageprops') or {})):
                        evidence[query] = {'title': title, 'extract': extract, 'url': f'{origin}/?curid={pid}'}
            except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError):
                continue
    return evidence


def _trusted(data, pak=None):
    if (not isinstance(data, dict) or data.get('schema_version') != SCHEMA
            or (pak is not None and data.get('pak') != pak) or data.get('verified') is not True):
        return False
    sources = data.get('sources')
    terms = data.get('terms')
    return (isinstance(sources, dict) and bool(sources) and isinstance(terms, dict)
            and sources.keys() == terms.keys() and all(
                isinstance(page, dict) and _clean(page.get('extract')) and _clean(terms[key])
                and re.fullmatch(r'https://[a-z]+\.wikipedia\.org/\?curid=\d+', str(page.get('url', '')))
                for key, page in sources.items()))


def dossier_path(dossier_dir: Path, pak_name: str) -> Path:
    safe_name = ''.join(ch if ch.isalnum() or ch in '-_.' else '_' for ch in pak_name)
    return Path(dossier_dir) / f'{safe_name}.json'


def load_dossier(dossier_dir: Path, pak_name: str) -> dict[str, Any] | None:
    p = dossier_path(dossier_dir, pak_name)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return data if _trusted(data, pak_name) else None
    except (OSError, ValueError):
        return None


def format_dossier_block(dossier: dict[str, Any] | None) -> str:
    """Format a compact, verified dossier block for system prompt injection."""
    if not _trusted(dossier):
        return ''
    lines: list[str] = []
    if dossier.get('pak'):
        lines.append(f"【当前包背景档案：{dossier['pak']}】")
    if dossier.get('summary'):
        lines.append(f"简介：{dossier['summary']}")
    terms = dossier.get('terms')
    if isinstance(terms, dict) and terms:
        pairs = [f'{k} -> {v}' for k, v in list(terms.items())[:24] if k and v]
        if pairs:
            lines.append('推荐专名：' + '；'.join(pairs))
    notes = dossier.get('notes')
    if notes:
        lines.append(f'注意事项：{notes}')
    return '<wiki_context>\n' + '\n'.join(lines) + '\n</wiki_context>'


def build_dossier(
    pak_name: str,
    sample_strings: list[str],
    *,
    kb: KnowledgeBase,
    dossier_dir: Path,
    llm_call: Callable[[str, str], str] | None = None,
    force: bool = False,
    region: str = 'global',
) -> dict[str, Any]:
    out_path = dossier_path(dossier_dir, pak_name)
    if not force:
        existing = load_dossier(dossier_dir, pak_name)
        if existing:
            return existing
    dossier = {'schema_version': SCHEMA, 'pak': pak_name, 'verified': False,
               'summary': '', 'terms': {}, 'notes': '', 'sources': {}}
    if llm_call is None:
        return dossier

    def ask(prompt, **fields):
        payload = {'pak': pak_name, 'region': region, 'samples': sample_strings[:20], **fields}
        raw = llm_call(kb.render_prompt(prompt), json.dumps(payload, ensure_ascii=False))
        try:
            parsed = safe_json_loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}

    plan = ask('dossier_plan')
    queries = {}
    for name, limit in [('route_queries', 2), ('rolling_stock_queries', 3), ('term_queries', 6)]:
        group = plan.get(name)
        if isinstance(group, list):
            queries[name] = [q.strip() for q in group if isinstance(q, str) and 0 < len(q.strip()) <= 120
                             and not re.search(r'[|<>\x00-\x1f]|://', q)][:limit]
    dossier['queries'] = queries
    titles = list(dict.fromkeys(q for group in queries.values() for q in group))
    candidates = _fetch_pages(titles, region) if titles else {}
    if candidates:
        result = ask('dossier_verify', candidates=candidates)
        notes = result.get('verified_notes')
        if isinstance(notes, dict) and result.get('verified', True) is True:
            for query, page in candidates.items():
                note = notes.get(query)
                if not isinstance(note, dict) or note.get('usable') is not True:
                    continue
                summary = _clean(note.get('summary'), 300)
                if summary:
                    dossier['sources'][query] = page
                    dossier['terms'][query] = summary
            if dossier['sources']:
                dossier['summary'] = _clean(result.get('route_brief'))
                dossier['verified'] = True
    if not dossier['verified']:
        dossier['reason'] = 'no_evidence' if not candidates else 'no_approved_source'
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return dossier
