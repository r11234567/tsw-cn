#!/usr/bin/env python3
"""
零成本网页旗舰模型建库工作台 (glossary_workbench.py)

用法 1 — 从输入 ZIP 按 DLC 导出待查证的未知地名 / 车型 / 缩写清单，并生成可直接粘贴到网页旗舰模型的查证 Prompt：
    python glossary_workbench.py export --input output/TSW7-Clean-Input.zip --out-dir output/glossary_prompts [--dlc <DLC名>] [--limit 80]

用法 2 — 将网页旗舰模型核实后输出的 JSON 词典导入为 L3 单 DLC 专属词典：
    python glossary_workbench.py import --dlc Neckartalbahn --json path/to/neckartalbahn_terms.json
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from tools import text_ops

ROOT = Path(__file__).resolve().parents[1]
DICTIONARIES_DIR = ROOT / 'kb/dictionaries'

_SHORT_ACRONYM_RE = re.compile(r'\b(?:[A-Z]{2,6}|[A-Z](?:\.[A-Z]){1,3}\.?)\b')
_COMMON_UPPER_IGNORE = {
    'THE', 'AND', 'FOR', 'WITH', 'FROM', 'INTO', 'ONTO', 'YOUR', 'THIS', 'THAT',
    'WILL', 'HAVE', 'BEEN', 'ONLY', 'ALL', 'ANY', 'NOT', 'YES', 'NO', 'OK',
    'OFF', 'ON', 'UP', 'DOWN', 'LEFT', 'RIGHT', 'HIGH', 'LOW', 'AUTO', 'MANUAL',
    'PART', 'STOP', 'STOPS', 'TRAIN', 'TRACK', 'CAB', 'DOOR', 'DOORS', 'BRAKE',
    'OPEN', 'CLOSE', 'START', 'PRESS', 'HOLD', 'SET', 'USE', 'KM', 'MPH', 'KPH',
    'HUD', 'DLC', 'TSW', 'UI', 'AI', 'CPU', 'PC', 'USB',
}


def load_static_dictionaries(dict_dir: Path = DICTIONARIES_DIR) -> dict:
    """Load L1_global, L2_region/*.json, and L3_dlc/*.json from disk."""
    l1: dict[str, str] = {}
    l1_path = dict_dir / 'L1_global.json'
    if l1_path.is_file():
        l1 = _clean_kv(json.loads(l1_path.read_text(encoding='utf-8')))

    l2: dict[str, dict[str, str]] = {}
    l2_dir = dict_dir / 'L2_region'
    if l2_dir.is_dir():
        for p in sorted(l2_dir.glob('*.json')):
            l2[p.stem] = _clean_kv(json.loads(p.read_text(encoding='utf-8')))

    l3: dict[str, dict[str, str]] = {}
    l3_dir = dict_dir / 'L3_dlc'
    if l3_dir.is_dir():
        for p in sorted(l3_dir.glob('*.json')):
            l3[p.stem] = _clean_kv(json.loads(p.read_text(encoding='utf-8')))

    return {'L1': l1, 'L2': l2, 'L3': l3}


def _clean_kv(raw: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, str):
            ks, vs = k.strip(), v.strip().replace('"', '“')
            if ks and vs:
                out[ks] = vs
    return out


def extract_dlc_candidates(
    input_zip: Path,
    *,
    dlc_filter: list[str] | None = None,
    limit: int = 80,
    dict_dir: Path = DICTIONARIES_DIR,
) -> dict[str, dict]:
    """Extract top unknown stations, uppercase railway codes/nicknames, and region metadata per DLC."""
    with ZipFile(input_zip) as zf:
        strings = json.loads(zf.read('strings.json'))
        off_mem = json.loads(zf.read('official_memory.json'))
        zip_names = set(zf.namelist())
        zip_dicts = json.loads(zf.read('dictionaries.json')) if 'dictionaries.json' in zip_names else {}

    disk_dicts = load_static_dictionaries(dict_dir)
    l1 = {**zip_dicts.get('L1', {}), **disk_dicts['L1']}
    l2_all = {r: {**zip_dicts.get('L2', {}).get(r, {}), **disk_dicts['L2'].get(r, {})} for r in {'uk', 'de_at', 'us', 'cz', 'global'}}
    l3_all = dict(zip_dicts.get('L3', {}))
    for k, v in disk_dicts['L3'].items():
        l3_all[k] = {**l3_all.get(k, {}), **v}

    needles = {d.strip().lower() for d in (dlc_filter or []) if d.strip()}
    per_dlc: dict[str, list[str]] = {}
    for rec in strings.values():
        if 'dlc' not in rec.get('scopes', ()):
            continue
        for pak in rec.get('paks', ()):
            if needles and pak.lower() not in needles and not any(n in pak.lower() for n in needles):
                continue
            per_dlc.setdefault(pak, []).append(rec['s'])

    track_fn = getattr(text_ops, 'decompose_location_track', None)
    infer_fn = getattr(text_ops, 'infer_pak_region_context', None)

    results: dict[str, dict] = {}
    for pak, src_list in sorted(per_dlc.items()):
        region = infer_fn([pak])[0] if infer_fn else 'global'
        known_low = {k.lower() for k in l1} | {k.lower() for k in l2_all.get(region, {})} | {k.lower() for k in l3_all.get(pak, {})}
        known_low |= {rec['s'].lower() for sid, rec in strings.items() if sid in off_mem}

        stations: Counter[str] = Counter()
        acronyms: Counter[str] = Counter()
        short_titles: Counter[str] = Counter()

        for src in src_list:
            svc = text_ops.decompose_service(src)
            if svc:
                for ep in (svc['origin'], svc['destination']):
                    if ep.lower() not in known_low:
                        stations[ep] += 1
            elif track_fn:
                trk = track_fn(src)
                if trk:
                    for pl in trk.get('places', ()):
                        if pl.lower() not in known_low:
                            stations[pl] += 1

            for m in _SHORT_ACRONYM_RE.finditer(src):
                tok = m.group(0)
                if tok in _COMMON_UPPER_IGNORE or tok.lower() in known_low:
                    continue
                acronyms[tok] += 1

            s_strip = src.strip()
            if 4 <= len(s_strip) <= 48 and '\n' not in s_strip and not svc and s_strip.lower() not in known_low:
                if re.search(r'(?:Class\s+\d+|BR\s+\d+|\b[A-Z]{2,}\b)', s_strip):
                    short_titles[s_strip] += 1

        combined: list[str] = []
        seen_low: set[str] = set()
        for bucket in (stations.most_common(limit), acronyms.most_common(limit), short_titles.most_common(limit)):
            for term, _cnt in bucket:
                tl = term.lower()
                if tl not in seen_low and len(combined) < limit:
                    seen_low.add(tl)
                    combined.append(term)

        if combined:
            results[pak] = {
                'region': region,
                'stations': [t for t, _ in stations.most_common(min(40, limit))],
                'acronyms': [t for t, _ in acronyms.most_common(min(25, limit))],
                'terms': combined,
            }
    return results


def render_web_llm_prompt(dlc_name: str, info: dict) -> str:
    """Render a compact Markdown prompt ready to paste into any web-search-enabled flagship LLM."""
    region = info['region']
    terms_json = json.dumps(info['terms'], ensure_ascii=False, indent=2)
    return (
        f'# {dlc_name} ({region}) — 铁路专名/站名/绰号在线查证任务\n\n'
        f'你是一位精通英国/德国/奥地利/捷克/北美铁路的本地化专家。请联网核实《模拟火车世界 7》DLC **{dlc_name}** (地区: `{region}`) 的下列未收录英文专名，给出**规范简体中文 JSON 字典**。\n\n'
        '要求：\n'
        '1. **站名与地名**使用中国铁路标准音译/意译（不含多余“站”字后缀除非原词含 Station/Hbf，禁止英文括号注释）；\n'
        '2. **冷门货车/车厢/TOPS/UIC 代码或北美 7 字母车次代码**（如 `BFK`、`FKA`、`Roos`、`ZLPKLAC`、`HWATBAR`）或真实技术缩写（如 `PZB`、`AWS`），请**原样保留英文作为值**，严禁按字面瞎编中文；\n'
        '3. **车型绰号或地方双关梗**（如 `Goggles`、`Pacer`、`Marlow Donkey`、`AFREIGHT`）请结合实车或线路剧情给出准确中文；\n'
        '4. **只输出一个合法 JSON 对象** `{"原文": "译文", ...}`，不要解释性废话。\n\n'
        '待查证列表：\n```json\n'
        f'{terms_json}\n'
        '```\n'
    )


def export_prompts(
    input_zip: Path,
    out_dir: Path,
    *,
    dlc_filter: list[str] | None = None,
    limit: int = 80,
    dict_dir: Path = DICTIONARIES_DIR,
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cands = extract_dlc_candidates(input_zip, dlc_filter=dlc_filter, limit=limit, dict_dir=dict_dir)
    written: list[Path] = []
    for dlc_name, info in cands.items():
        p = out_dir / f'{dlc_name}.md'
        p.write_text(render_web_llm_prompt(dlc_name, info), encoding='utf-8')
        written.append(p)
    return written


def import_dlc_json(dlc_name: str, json_path: Path, *, dict_dir: Path = DICTIONARIES_DIR) -> tuple[Path, int, int]:
    """Validate and merge a web-LLM JSON dictionary into dictionaries/L3_dlc/<dlc_name>.json."""
    raw_text = json_path.read_text(encoding='utf-8-sig').strip()
    if raw_text.startswith('```'):
        raw_text = re.sub(r'^\s*```(?:json)?\s*\n?|\n?\s*```\s*$', '', raw_text, flags=re.I)
    parsed = _clean_kv(json.loads(raw_text))
    if not parsed:
        raise ValueError(f'JSON 文件 {json_path} 中没有有效词条。')
    l3_dir = dict_dir / 'L3_dlc'
    l3_dir.mkdir(parents=True, exist_ok=True)
    target = l3_dir / f'{dlc_name}.json'
    existing = _clean_kv(json.loads(target.read_text(encoding='utf-8'))) if target.is_file() else {}
    before_n = len(existing)
    existing.update(parsed)
    target.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return target, len(parsed), len(existing) - before_n


def main(argv=None):
    parser = argparse.ArgumentParser(description='TSW7 零成本网页旗舰模型词典查证工作台')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_exp = sub.add_parser('export', help='按 DLC 导出待查证专名与网页版查证 Prompt')
    p_exp.add_argument('--input', required=True, type=Path, help='extract_pack.py 生成的 ZIP 路径')
    p_exp.add_argument('--out-dir', default=ROOT / 'output' / 'glossary_prompts', type=Path, help='Prompt 输出目录')
    p_exp.add_argument('--dlc', nargs='*', help='可选：仅导出指定 DLC')
    p_exp.add_argument('--limit', type=int, default=80, help='每个 DLC 最多导出多少条未知词条（默认 80）')

    p_imp = sub.add_parser('import', help='将网页模型查证结果 JSON 合并入 dictionaries/L3_dlc/')
    p_imp.add_argument('--dlc', required=True, help='DLC 名称（如 Neckartalbahn）')
    p_imp.add_argument('--json', required=True, type=Path, help='网页模型返回的 JSON 文件路径')

    args = parser.parse_args(argv)
    if args.cmd == 'export':
        files = export_prompts(args.input, args.out_dir, dlc_filter=args.dlc, limit=args.limit)
        print(f'已生成 {len(files)} 个 DLC 的网页查证 Prompt -> {args.out_dir}')
        for f in files[:10]:
            print(f'  - {f.name}')
    elif args.cmd == 'import':
        target, imported_n, added_n = import_dlc_json(args.dlc, args.json)
        print(f'已导入 {imported_n} 条词条（净新增 {added_n} 条）-> {target}')


if __name__ == '__main__':
    main()
