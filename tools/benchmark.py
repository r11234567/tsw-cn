"""Repeatable local and Colab calibration. Does not write translation memory."""
def tsw_bench_v10(
    workflow,
    client,
    model,
    slots=2,
    chars=1200,
    stations=96,
    general=48,
    folder='.',
    mock=False,
):
    """V10 calibration runner backed directly by tswloc.workflow, planner, rules_engine & run_parallel_batches."""
    import hashlib
    import json
    import time
    from collections import Counter
    from datetime import datetime
    from pathlib import Path
    from tswloc.llm_client import run_parallel_batches
    from tswloc.text_utils import mask_protected, normalize_zh_punctuation, unmask_protected

    if not (1 <= slots <= 8 and chars > 0 and min(stations, general) >= 0 and stations + general):
        raise ValueError('测速参数超出范围')
    plan = workflow.plan()
    dest = Path(folder) / ('tsw-' + ('mock-' if mock else '') + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    dest.mkdir(exist_ok=False, parents=True)

    def save(name, obj):
        (dest / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding='utf8')

    for stage, count in (('station', stations), ('general', general)):
        if not count:
            continue
        is_st = stage == 'station'
        ids = list(plan['station_queue'] if is_st else plan['individual_queue'])
        if not is_st:
            ids.sort(key=lambda k: hashlib.sha256(str(k).encode()).digest())
        ids = ids[:count]
        if not ids:
            continue
        sys_prompt = workflow.kb.render_prompt('station') if is_st else workflow.kb.render_role_system_prompt('general')
        max_rows = 20 if is_st else 10
        batches = []
        cur, cur_c = [], 0
        for wid in ids:
            src = plan['station_texts'][wid] if is_st else plan['item_meta'][wid]['source']
            if cur and (len(cur) >= max_rows or cur_c + len(src) > chars):
                batches.append(cur)
                cur, cur_c = [], 0
            cur.append(wid)
            cur_c += len(src)
        if cur:
            batches.append(cur)

        trace = []

        def _work(batch_ids):
            rows, saved_map = [], {}
            for pos, wid in enumerate(batch_ids):
                src = plan['station_texts'][wid] if is_st else plan['item_meta'][wid]['source']
                masked, saved = mask_protected(src)
                saved_map[wid] = saved
                refs = {} if is_st else plan['item_meta'][wid].get('references', {})
                rows.append({'id': pos, 'src': masked, **refs})
            t0 = time.perf_counter()
            if mock:
                outs = ['测试' for _ in batch_ids]
            else:
                outs = client.translate_batch(sys_prompt, rows)
            trace.append({'rows': len(batch_ids), 'sec': round(time.perf_counter() - t0, 4), 'status': 200})
            ok_map = {}
            for wid, raw_zh in zip(batch_ids, outs):
                src = plan['station_texts'][wid] if is_st else plan['item_meta'][wid]['source']
                zh = unmask_protected(raw_zh, saved_map[wid]) or raw_zh
                zh = normalize_zh_punctuation(src, zh)
                if mock or workflow.rules.is_acceptable_translation(src, zh, mode='station' if is_st else 'general'):
                    ok_map[wid] = zh
            return ok_map

        t_start = time.perf_counter()
        answers = {}
        for part in run_parallel_batches(batches, _work, max_workers=slots):
            answers.update(part)
        elapsed = max(0.001, time.perf_counter() - t_start)
        times = sorted(e['sec'] for e in trace) or [0.0]
        metrics = dict(
            stage=stage, mock=mock, model=model, slots=slots, chars=chars,
            n=len(ids), passed=len(answers), elapsed_s=round(elapsed, 2),
            passed_per_s=round(len(answers) / elapsed, 3),
            batches=len(batches), http=len(trace),
            calls_per_batch=round(len(trace) / max(1, len(batches)), 3),
            extra_requests=max(0, len(trace) - len(batches)),
            failed=len(ids) - len(answers),
            submitted_rows=sum(e['rows'] for e in trace),
            p95_s=times[max(0, (len(times) * 95 + 99) // 100 - 1)],
            finish=dict(Counter('stop' for _ in trace)),
            generated_tps=None,
            inputs_sha=hashlib.sha256(json.dumps(
                [plan['station_texts'][k] if is_st else plan['item_meta'][k]['source'] for k in ids],
                sort_keys=True, ensure_ascii=False,
            ).encode()).hexdigest(),
        )
        save(stage + '-http.json', trace)
        save(stage + '-summary.json', metrics)
        save(stage + '-samples.json', [
            {'work_id': k, 'src': plan['station_texts'][k] if is_st else plan['item_meta'][k]['source'], 'zh': answers.get(k)}
            for k in ids
        ])
    return dest


def best_profile(folders):
    """Compare only identical inputs and weights. Gate by completion, then useful throughput."""
    import json
    choices = []
    reference = None
    for folder in folders:
        rows = [json.loads(p.read_text(encoding='utf8')) for p in sorted(folder.glob('*-summary.json'))]
        if not rows or any(r['mock'] for r in rows):
            continue
        identity = [(r['model'], r['inputs_sha']) for r in rows]
        if reference is None:
            reference = identity
        if identity != reference or any(r['passed'] < 0.90*r['n'] for r in rows):
            continue
        succeeded = sum(r['passed'] for r in rows)
        seconds = sum(r['elapsed_s'] for r in rows)
        choices.append(dict(slots=rows[0]['slots'], chars=rows[0]['chars'], folder=str(folder),
                            passed_per_s=round(succeeded/max(0.001,seconds),3), model=rows[0]['model']))
    return max(choices,key=lambda c:c['passed_per_s'],default=None)


def sweep(runtime,data,url,model,capacity,profiles,folder,stations=96,general=48):
    import json
    folders = []
    for slots,chars in profiles:
        if slots<=capacity:
            folders.append(tsw_bench_v10(runtime['workflow'], runtime['client'], model,
                                         slots, chars, stations, general, folder=folder))
    best = best_profile(folders)
    (folder/'winner.json').write_text(json.dumps(best or {},indent=2),encoding='utf8')
    print('通过率至少 90% 的最快配置',best)
    return best


def l4_profiles(capacity):
    return [(n,1800) for n in sorted({n for n in (2,3,4,6,8,capacity) if n<=capacity})]
