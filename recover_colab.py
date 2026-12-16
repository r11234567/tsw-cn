"""One-shot recovery for an idle Studio notebook after a failed 5a readback."""


def recover_colab(ns, tb=None):
    import json
    import sys
    import uuid
    from datetime import datetime, timezone

    run, session = ns['RUN_TAG'], ns['SESSION_ID']
    sources = ns['STRINGS']
    frame = {}
    tb = (tb or ns.get('_tsw_saved_tb') or getattr(sys, 'last_traceback', None)
          or getattr(getattr(sys, 'last_exc', None), '__traceback__', None))
    while tb:
        f = tb.tb_frame
        if f.f_code is ns['execute_translation_plan'].__code__:
            loc = f.f_locals
            if (loc.get('strings') is sources and loc.get('run_tag') == run
                    and loc.get('session_id') == session and 'stage3_queue' in loc):
                frame = loc
                break
        tb = tb.tb_next

    plan = frame.get('plan', {})
    print('RUN_TAG', run, '|', '已找到本次 5a 内存结果' if frame else '未找到匹配的内存现场，仅使用文件')
    token = uuid.uuid4().hex
    backup = ns['AI_TM_PATH'].parent / ('recovery-' + token)
    backup.mkdir(parents=True)
    print('原始字节备份目录', backup)

    def verified_write(path, data):
        with path.open('xb') as out:
            out.write(data)
        if path.read_bytes() != data:
            raise IOError(f'写后校验失败，已停止恢复 {path}')

    def candidates(kind):
        if not frame:
            return
        if kind == 'AI':
            for wid in frame['stage3_queue']:
                sid, pak, _, _, key = plan['item_meta'][wid]
                zh = plan['resolved_scoped'].get((pak, sid))
                if zh:
                    yield dict(k=key, sid=sid, ctx=pak, s=sources[sid]['s'], zh=zh)
        elif kind == 'STATION':
            for key in plan['station_queue']:
                zh = plan['station_resolved'].get(key)
                if zh:
                    yield dict(k=key, s=plan['station_texts'][key], zh=zh)

    pending = []
    with ns['_DRIVE_SYNC_LOCK'], ns['_TM_LOCK']:
        for kind in ('AI', 'STATION', 'TEMPLATE', 'AI_REVIEW_DONE'):
            path = ns[kind + ('_PATH' if kind == 'AI_REVIEW_DONE' else '_TM_PATH')]
            spool = ns['_tm_spool_path'](path)
            keys = set()
            parts = []
            # Keep pending batches in their original order for the normal Studio flush.
            for p in (path, spool.with_suffix(spool.suffix + '.flushing'), spool):
                raw = p.read_bytes() if p.is_file() else None
                clean, bad = bytearray(), []
                if raw is not None:
                    verified_write(backup / p.name, raw)
                    if p.read_bytes() != raw:
                        raise IOError(f'文件内容不稳定，请确认没有其他写入 {p}')
                    for number, line in enumerate(raw.split(b'\n'), 1):
                        if not line.strip():
                            continue
                        try:
                            row = json.loads(line.decode('utf-8-sig'))
                            if not isinstance(row, dict) or not isinstance(row.get('k'), str):
                                raise ValueError()
                            encoded = json.dumps(row, ensure_ascii=False).encode('utf-8')
                        except (ValueError, RecursionError):
                            bad.append(number)
                            continue
                        if row.get('run') == run and isinstance(row.get('zh'), str) and row['zh'].strip():
                            keys.add(row['k'])
                        clean.extend(encoded + b'\n')
                if bad:
                    print(p.name, '隔离坏行', len(bad), '前十个行号', bad[:10])
                parts.append((p, raw, clean, bool(bad or (raw and not raw.endswith(b'\n')))))

            restored = 0
            for row in candidates(kind):
                if row['k'] in keys:
                    continue
                mode = 'station' if kind == 'STATION' else 'general'
                if (ns['_blocked_pair'](row['s'], row['zh'])
                        or not ns['is_acceptable_translation'](row['s'], row['zh'], mode=mode)):
                    continue
                row.update(run=run, sess=session, model=frame['model_name'], recovered=True,
                           ts=datetime.now(timezone.utc).isoformat(timespec='seconds'))
                parts[0][2].extend(json.dumps(row, ensure_ascii=False).encode('utf-8') + b'\n')
                keys.add(row['k'])
                restored += 1
            if kind != 'AI_REVIEW_DONE':
                print(path.name, '同批次有效键', len(keys), '其中内存补回', restored)
            for p, raw, clean, repair in parts:
                if not repair and not (p == path and restored):
                    continue
                if raw and not clean:
                    raise ValueError(f'{p} 整个文件无有效记录，已停止替换，请先查备份')
                tmp = p.with_name(p.name + '.' + token + '.tmp')
                verified_write(tmp, clean)
                pending.append((p, raw, tmp, clean))

        for p, raw, tmp, clean in pending:
            if (p.read_bytes() if p.is_file() else None) != raw:
                raise IOError(f'恢复期间文件有变化，停止替换 {p}')
            tmp.replace(p)
            if p.read_bytes() != clean:
                raise IOError(f'回读失败 {p}，原始备份在 {backup}')

    audit = ns['audit_current_state'](
        sources, ns['DLC_TABLES'], ns['MOD_TABLES'], ns['OFFICIAL_MEM'], ns['GLOSSARY'],
        run_tag=run, session_id=session, resume_current_run=ns['RESUME_CURRENT_RUN'],
        reuse_drive_tm=ns['REUSE_DRIVE_TM'], csv_out=ns['OUTPUT_DIR'] / 'audit_recovery.csv')
    result = audit['plan']
    print('恢复核对完成 | 待补总数', audit['unresolved_count'], '| 站名', len(result['station_queue']),
          '| 模板', len(result['tpl_queue']), '| 独立文本', len(result['individual_queue']))
    print('未启动推理。核对待补数量后再继续。')
    return dict(backup=backup, remaining=audit['unresolved_count'])


if 'AI_TM_PATH' in globals():
    tsw_recovery = recover_colab(globals())
