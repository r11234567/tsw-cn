"""Reproduce docs/dictionary-cleanup.md with an isolated, model-free plan."""
from __future__ import annotations

import argparse
import csv
import json
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from tswloc.workflow import TranslationWorkflow, WorkflowConfig


def write_table(path, columns, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)


def station_report(wf, plan, out):
    # Audit keys bypass dictionary locks intentionally. Count distinct endpoints per task.
    tasks = defaultdict(set)
    regions = defaultdict(Counter)
    keys = set()
    missing = {}
    for wid, m in plan['item_meta'].items():
        if m['is_audit_force'] or not (m.get('service_parts') or m.get('track_parts')):
            continue
        gaps = set(m['station_keys'].values()) - plan['locked_stations'].keys()
        if not gaps:
            continue
        keys.update(gaps)
        missing[wid] = set()
        for key in gaps:
            name = plan['station_texts'][key]
            missing[wid].add(name)
            tasks[name].add(wid)
            regions[name][plan['station_regions'][key]] += 1

    order = sorted(tasks, key=lambda s: (-len(tasks[s]), s))
    known = set(tasks).intersection(wf.glossary)
    extra = {s for s in order if s not in known}
    priority = [s for s in order if s in extra][:25]
    write_table(out / 'stations.csv', ['rank', 'name', 'references', 'regions', 'glossary', 'outside_top25'],
                ((i, s, len(tasks[s]), json.dumps(regions[s]), wf.glossary.get(s, ''), int(s in priority))
                 for i, s in enumerate(order, 1)))

    def impact(names):
        return dict(names=len(names), references=sum(len(tasks[s]) for s in names),
                    touched=sum(bool(gaps & names) for gaps in missing.values()),
                    all_gaps_covered=sum(gaps <= names for gaps in missing.values()))

    return dict(keys=len(keys), all_names=impact(set(order)), glossary=impact(known),
                outside=impact(extra), proposed=impact(known.union(priority)), top50=impact(set(order[:50])))


def short_text_report(wf, phrases, samples, out):
    # Keep rare trailing-space variants of a frequent label visible as distinct keys.
    totals = Counter()
    for source, counts in phrases.items():
        totals[source.strip()] += counts['tasks']
    selected = [s for s in phrases if totals[s.strip()] >= 10]
    # Resource keys are for manual lookup only. Never borrow a different table's evidence.
    by_sid = defaultdict(list)
    examples = defaultdict(list)
    for source in selected:
        for m in samples[source]:
            by_sid[m['sid']].append(m)

    def collect(pak, slot, entries):
        stem = Path(slot).stem
        for row in entries:
            if len(row) < 4 or row[3] not in by_sid:
                continue
            for m in by_sid[row[3]]:
                if m['pak'] != pak or (m['slot_stem'] and m['slot_stem'] != stem):
                    continue
                locators = examples[m['wid']]
                if len(locators) < 2:
                    locators.append([slot, row[0]])

    for slot, table in wf.dlc_tables.items():
        collect(table['pak'], slot, table['entries'])
    for pak, obj in wf.mod_tables.get('mods', {}).items():
        for slot, entries in obj.get('native_tables', {}).items():
            collect(pak, slot, entries)

    def rows():
        for s in sorted(selected, key=lambda s: (-totals[s.strip()], s)):
            c = phrases[s]
            review = [dict(pak=m['pak'], wid=m['wid'], module=m['module'], locations=examples[m['wid']])
                      for m in samples[s]]
            yield (s, len(s), c['tasks'], c['forced'], c['terms'], c['neighbors'], wf.glossary.get(s, ''),
                   c['ref'], c['shared_ref'], c['no_local_context'], json.dumps(review, ensure_ascii=False))

    write_table(out / 'short-text.csv',
                ['source', 'length', 'pending', 'forced', 'with_terms', 'neighbors', 'glossary',
                 'ref', 'shared_ref', 'no_local_context', 'review_examples'], rows())


def coverage_report(wf, plan, out):
    resolved = plan['resolved_layers']
    layers = wf.tiered_dicts
    raw = wf.kb.load_raw_dictionaries()['L1']
    packages = defaultdict(Counter)
    phrases = defaultdict(Counter)
    samples = defaultdict(list)
    terms = defaultdict(Counter)
    lore = Counter()
    violations = blockers = 0
    for wid, m in plan['item_meta'].items():
        src, pk = m['source'], m['pak']
        hits = plan['match_terms_for'](src, m['region'], pk)
        for term, zh in hits.items():
            if layers['L1'].get(term) == zh:
                terms[term][m['region']] += 1
                lore[term] += m['role'] == 'lore'
        station = bool(m.get('service_parts') or m.get('track_parts'))
        pkg = packages[pk]
        pkg['total'] += 1
        pkg['station'] += station
        pkg['forced_station'] += station and m['is_audit_force']
        pkg['cab_ui'] += m['role'] == 'cab_ui'
        if wid in resolved:
            pkg['resolved'] += 1
            zh = resolved[wid][1]
            blockers += bool(wf.rules.translation_blockers(src, zh, hits))
            violations += bool(wf.rules.find_glossary_violations(src, zh, hits))
        elif not station and len(src) <= 60:
            rec = phrases[src]
            rec['tasks'] += 1
            rec['forced'] += m['is_audit_force']
            rec['terms'] += bool(hits)
            refs = m['references']
            shared = refs.get('ref_scope') == 'shared'
            has_ref = bool(refs.get('ref') or refs.get('key_ref'))
            rec['neighbors'] += bool(refs.get('neighbors'))
            rec['ref'] += has_ref
            rec['shared_ref'] += has_ref and shared
            if not refs.get('neighbors') and (not has_ref or shared):
                rec['no_local_context'] += 1
                if len(samples[src]) < 3:
                    samples[src].append(m)

    write_table(out / 'packages.csv', ['pak', 'tasks', 'L3', 'resolved', 'station', 'forced_station', 'cab_ui'],
                ((pk, c['total'], len(layers['L3'].get(pk, {})), c['resolved'], c['station'],
                  c['forced_station'], c['cab_ui'])
                 for pk, c in sorted(packages.items(), key=lambda pair: (-pair[1]['total'], pair[0]))))
    short_text_report(wf, phrases, samples, out)
    write_table(out / 'L1.csv', ['term', 'zh', 'source', 'matched_tasks', 'regions', 'lore'],
                ((s, z, 'L1' if s in raw else 'TSV', sum(terms[s].values()), json.dumps(terms[s]), lore[s])
                 for s, z in sorted(layers['L1'].items())))
    return dict(resolved=Counter(layer for layer, _ in resolved.values()),
                blockers=blockers, glossary_warnings=violations)


def fixed_rows(wf):
    for slot, table in wf.dlc_tables.items():
        for entry in table['entries']:
            if entry[3] is not None or len(entry) < 5:
                continue
            key, source_hash, zh, _, src = entry[:5]
            for term, target in (('Parking Brake', '驻车制动'), ('Regulator', '节流阀')):
                if term.lower() in (src or '').lower() and target in (zh or ''):
                    yield term, table['pak'], slot, key, source_hash, src, zh, '', '', ''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input_zip', type=Path)
    parser.add_argument('out', type=Path, help='New report directory. Existing reviews will not be overwritten.')
    parser.add_argument('--kb-dir', type=Path, default=None, help='Optional local kb/ directory override before rebuilding ZIP')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as td:
        cfg = WorkflowConfig(Path(td), args.input_zip, 'coverage', Path('tools/repak.exe'),
                             kb_dir=args.kb_dir, reuse_drive_tm=False, reuse_official_tm=False)
        wf = TranslationWorkflow(cfg)
        plan = wf.plan()
        out = args.out
        out.mkdir(parents=True, exist_ok=False)
        summary = dict(input_sha=wf.input_sha, kb=wf.kb.sha256, strings=len(wf.strings),
                       tasks=len(plan['item_meta']), stations=station_report(wf, plan, out),
                       coverage=coverage_report(wf, plan, out))
        write_table(out / 'fixed.csv', ['term', 'pak', 'slot', 'key', 'source_hash', 'source', 'zh',
                                        'vehicle', 'decision_or_exception', 'readback'], fixed_rows(wf))
        report = json.dumps(summary, indent=2, ensure_ascii=False)
        (out / 'summary.json').write_text(report + '\n', encoding='utf-8')
        print(report)


if __name__ == '__main__':
    main()
