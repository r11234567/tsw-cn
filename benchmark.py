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
                rows.append({'id': pos, 'src': masked})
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


def tsw_bench(runtime, data, url, model, slots=2, chars=1200, stations=96, general=48,
              use_de=None, folder='.', mock=False):
    if isinstance(runtime, dict) and runtime.get('workflow') is not None:
        return tsw_bench_v10(
            runtime['workflow'], runtime['client'], model,
            slots=slots, chars=chars, stations=stations, general=general,
            folder=folder, mock=mock,
        )
    import json, tempfile, time, types, threading, hashlib, subprocess
    from pathlib import Path
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from urllib.parse import urlparse
    from collections import Counter
    from datetime import datetime
    import requests
    if urlparse(url).hostname not in ('127.0.0.1','localhost','::1'):
        raise ValueError('测速只允许本地服务')
    if not (1<=slots<=8 and chars>0 and min(stations,general)>=0 and stations+general):
        raise ValueError("测速参数超出范围")
    strings,dlc,mods,official,glossary=data
    env=runtime.copy()
    if use_de is None:
        use_de=runtime.get('USE_GERMAN_REF',False)
    env['USE_GERMAN_REF']=use_de
    for k,v in list(env.items()):
        if isinstance(v,types.FunctionType) and v.__globals__ is runtime and not v.__closure__:
            env[k]=types.FunctionType(v.__code__,env,v.__name__,v.__defaults__,v.__closure__)
            env[k].__kwdefaults__=v.__kwdefaults__
    # Build fresh without reading/writing live TM or incorporating Drive manual edits.
    env.update(load_jsonl_tm=lambda *a:({},{},{}),load_manual_overrides=lambda *a:{},
               TERM_OVERRIDES={},DICTIONARIES_DIR=None,IN_COLAB=False,USE_TEMPLATE_COMPRESSION=False)
    with tempfile.TemporaryDirectory() as td:
        env['CURATED_OVERRIDES_PATH']=Path(td)/'seed.json'
        env['MANUAL_CSV']=Path(td)/'manual.csv'
        env['API_CLIENT']=None
        plan=env['compute_work_plan'](*data,scope='all',reuse_drive_tm=False,reuse_official_tm=True,
            use_glossary_exact=True,force_retranslate_paks=[],use_imported_paks=False)
    trace=[]
    local=threading.local()
    active_sessions=[]
    sess_lock=threading.Lock()
    class Meter:
        def post(self,*args,**kwargs):
            if not hasattr(local,'session'):
                local.session=requests.Session()
                with sess_lock:
                    active_sessions.append(local.session)
            event=dict(rows=len(json.loads(kwargs['json']['messages'][1]['content'])))
            start=time.perf_counter()
            try:
                if mock:
                    response=requests.Response()
                    response.status_code=200
                    rows=[dict(id=i,zh='测试') for i in range(event['rows'])]
                    response._content=json.dumps(dict(choices=[dict(message=dict(content=json.dumps(dict(rows=rows))))])).encode()
                else:
                    kwargs.update(timeout=(5,120),allow_redirects=False)
                    response=local.session.post(*args,**kwargs)
                event['status']=response.status_code
                if response.ok:
                    body=response.json()
                    event.update(usage=body.get('usage'),timings=body.get('timings'),finish=body['choices'][0].get('finish_reason'))
                return response
            finally:
                event['sec']=round(time.perf_counter()-start,4)
                trace.append(event)
    env['_get_http_session']=Meter
    dest=Path(folder)/('tsw-'+('mock-' if mock else '')+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    dest.mkdir(exist_ok=False,parents=True)
    print('Results:',dest)
    gpu=[]
    def collect():
        try:
            while not stop.is_set():
                val=subprocess.check_output(['nvidia-smi','--query-gpu=utilization.gpu,utilization.memory,memory.used,power.draw','--format=csv,noheader,nounits'],timeout=4,text=True)
                gpu.append([round(time.perf_counter()-start,2),val.strip().splitlines()[0]])
                stop.wait(2)
        except Exception as exc:
            print('GPU monitoring unavailable:',exc)
    def save(name,obj):
        (dest/name).write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf8')
    for stage,count in [('station',stations),('general',general)]:
        if not count: continue
        st=stage=='station'
        ids=plan['station_queue' if st else 'individual_queue'][:]
        if not st: ids.sort(key=lambda k:hashlib.sha256(k.encode()).digest())
        ids=ids[:count]
        if not ids: continue
        prompt=env['SYSTEM_STATION' if st else 'SYSTEM_GENERAL']
        def source(k):
            return plan['station_texts'][k] if st else strings[plan['item_meta'][k][0]]['s']
        def build(k,pos):
            s=source(k)
            if not st:
                return env['general_row'](plan,strings,k,pos)
            reg,pak,ctx=plan['station_scopes'][k]
            masked,saved=env['mask_protected'](s)
            row=dict(id=pos,ctx=ctx,src=masked)
            terms=plan['match_terms_for'](masked,reg,pak)
            if terms: row['terms']=terms
            return row,saved
        def validate(k,zh,saved):
            z=env['unmask_protected'](zh,saved)
            if not z:return None
            z=env['normalize_zh_punctuation'](source(k),z)
            return z if not env['_blocked_pair'](source(k),z) and env['is_acceptable_translation'](source(k),z,mode=stage) else None
        batches=list(env['make_batches'](ids,build,env.get('STATION_BATCH_ROWS',20) if st else env.get('BATCH_ROWS',10),max_chars=chars))
        def run(batch):
            return env['translate_with_bisect'](batch,build,validate,prompt,url,model,{},
                   feedback_fn=lambda k,z:env['describe_defects'](source(k),z))
        if not mock:
            env['llm_translate_batch']([build(ids[0],0)[0]],prompt,url,model,{})
        trace.clear()
        gpu.clear()
        stop=threading.Event()
        start=time.perf_counter()
        m=threading.Thread(target=collect,daemon=True)
        if not mock:m.start()
        answers={}
        interrupted=False
        pool=ThreadPoolExecutor(max_workers=slots)
        futs={}
        try:
            q=iter(batches)
            while True:
                while len(futs)<slots:
                    b=next(q,None)
                    if b is None: break
                    futs[pool.submit(run,b)]=True
                if not futs: break
                done=next(as_completed(futs))
                del futs[done]
                answers.update(done.result())
        except BaseException:
            interrupted=True
            for f in futs: f.cancel()
            with sess_lock:
                for s in list(active_sessions):
                    try: s.close()
                    except Exception: pass
                active_sessions.clear()
            raise
        finally:
            pool.shutdown(wait=not interrupted, cancel_futures=True)
            with sess_lock:
                for s in list(active_sessions):
                    try: s.close()
                    except Exception: pass
                active_sessions.clear()
            elapsed=time.perf_counter()-start
            stop.set()
            if not mock:m.join(timeout=5)
            save(stage+'-http.json',trace)
            save(stage+'-gpu.json',gpu)
        times=sorted(e['sec'] for e in trace)
        toks=[(e.get('usage') or {}).get('completion_tokens') for e in trace]
        metrics=dict(stage=stage,mock=mock,model=model,slots=slots,chars=chars,de=use_de,
            n=len(ids),passed=len(answers),elapsed_s=round(elapsed,2),passed_per_s=round(len(answers)/elapsed,3),
            batches=len(batches),http=len(trace),calls_per_batch=round(len(trace)/len(batches),3),
            extra_requests=max(0,len(trace)-len(batches)),failed=len(ids)-len(answers),
            submitted_rows=sum(e['rows'] for e in trace),p95_s=times[max(0,(len(times)*95+99)//100-1)],
            finish=dict(Counter(str(e.get('finish')) for e in trace)),
            generated_tps=round(sum(toks)/elapsed,2) if all(isinstance(x,int) for x in toks) else None,
            inputs_sha=hashlib.sha256(json.dumps([build(k,0)[0] for k in ids],sort_keys=True).encode()).hexdigest())
        readings=[row.split(',') for _,row in gpu]
        if readings:
            try:
                metrics['peak_mib']=max(int(x[2]) for x in readings)
                metrics['gpu_percent']=round(sum(int(x[0]) for x in readings)/len(readings),1)
            except (IndexError,ValueError):
                pass
        save(stage+'-summary.json',metrics)
        save(stage+'-samples.json',[dict(work_id=k,src=source(k),zh=answers.get(k)) for k in ids])
        print(metrics,flush=True)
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
            folders.append(tsw_bench(runtime,data,url,model,slots,chars,stations,general,folder=folder))
    best = best_profile(folders)
    (folder/'winner.json').write_text(json.dumps(best or {},indent=2),encoding='utf8')
    print('通过率至少 90% 的最快配置',best)
    return best


def l4_profiles(capacity):
    return [(n,1800) for n in sorted({n for n in (2,3,4,6,8,capacity) if n<=capacity})]


def calibrate_l4(runtime, data):
    """Keep quality choice explicit. Rank concurrency only within each weight file."""
    import csv
    import hashlib
    import json
    import time
    from pathlib import Path
    compare = runtime['COMPARE_QUANTS']
    model = runtime['MODEL']
    if compare and model!='qwen3.8-27b':
        raise ValueError('跨量化比较仅支持 27B')
    selected = runtime['L4_QUANT']
    folder = runtime['OUTPUT_DIR']/'bench'
    folder.mkdir(parents=True,exist_ok=True)
    results = {}
    order = [q for q in ('Q4_K_M','Q5_K_M','Q5_K_XL') if q!=selected] if compare else []
    for q in order+[selected]:
        if compare:
            try:
                runtime['start_llama_server'](model,quant=q,strict_quant=True,
                    parallel_slots=8,reasoning_effort='off')
            except MemoryError:
                print(f'{q} 显存不足，已跳过，不用其他权重冒充该档。')
                results[q] = None
                continue
        slots = runtime['active_slots']
        result = sweep(runtime,data,runtime['base_url'],runtime['chosen'],slots,
                       l4_profiles(slots),folder,stations=192,general=96)
        results[q if compare else runtime['chosen']] = result
    report = folder/f'comparison-{time.time_ns()}.json'
    report.write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    quant_order = ('Q4_K_M','Q5_K_M','Q5_K_XL')
    runs = {}
    for q in quant_order:
        record = results.get(q)
        if not record or not record.get('folder'):
            continue
        sample_dir = Path(record['folder'])
        for stage in ('station','general'):
            path = sample_dir/f'{stage}-samples.json'
            if path.is_file():
                runs[q,stage] = {row.get('work_id'):row for row in json.loads(path.read_text(encoding='utf8'))}
    review_path = folder/'quant-review.csv'
    if runs:
        with review_path.open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.DictWriter(f,['stage','work_id','source','Q4_K_M','Q5_K_M','Q5_K_XL'])
            writer.writeheader()
            for stage in ('general','station'):
                quant_rows={q:r for (q,s),r in runs.items() if s==stage}
                common=set.intersection(*(set(r) for r in quant_rows.values())) if quant_rows else set()
                ids=sorted(common,
                           key=lambda wid:hashlib.sha256(wid.encode()).digest())[:48]
                for wid in ids:
                    records=[runs.get((q,stage),{}).get(wid,{}) for q in quant_order]
                    writer.writerow(dict(stage=stage,work_id=wid,source=records[0].get('src',''),
                                         **{q:records[i].get('zh','') for i,q in enumerate(quant_order)}))
        print('不同量化相同样本对照（逐条人工盲审）：',review_path)
    print('同样本测速结果',results,report)
    best = results[selected if compare else runtime['chosen']]
    if not best:
        raise RuntimeError('所选模型显存不足或通过率未达 90%，请检查日志并重选预设。')
    runtime.update(active_slots=best['slots'], MAX_BATCH_CHARS=best['chars'])
    (folder/'winner.json').write_text(json.dumps(best,indent=2),encoding='utf8')
