"""Build a 2-cell unattended full-translation Colab notebook (TSW7-Colab-Unattended-Full.ipynb).

Workflow (Runtime -> Run all):
- Cell 1: Fresh isolated config -> mount Google Drive -> load V9 input ZIP -> build dossiers -> start Qwen -> preview.
- Cell 2: Full translation -> auto-heal loop until remaining == 0 (or genuinely confirmed stubborn) ->
          Gemma 4 31B secondary review + Pass-2b long-prose polish -> final gap verification ->
          export .pak + archive to MyDrive/TSW7-LocStudio/releases/<prefix>-<timestamp>/ + browser download ->
          flush Drive & auto-unassign Colab runtime (both on success and after unrecoverable hard error).
"""
from __future__ import annotations

import json
from pathlib import Path
from textwrap import dedent

from build_notebook import load_sections

ROOT = Path(__file__).resolve().parent
NOTEBOOK_OUT = ROOT / 'TSW7-Colab-Unattended-Full.ipynb'


def _patch_config_for_unattended(cfg_src: str) -> str:
    replacements = [
        (
            "INPUT_ZIP = 'AUTO_LATEST'  # 'AUTO_LATEST' 或文件名（例如 'TSW7-Full-Input.zip'）",
            "INPUT_ZIP = 'TSW7-V9-Full-Input.zip'  # 无人值守全量输入包（位于 MyDrive/TSW7-LocStudio/inputs/）",
        ),
        (
            "RUN_TAG = ('studio-v9-ctx-' if CONTEXT_FIRST_MODE else 'studio-v8-') + (L4_QUANT if L4_PROFILE == 'quality' else L4_PROFILE)",
            "RUN_TAG = 'studio-v933-full-auto-Q5_K_M'  # 全新隔离批次名（断线重连后保持不变可无缝续跑）",
        ),
    ]
    out = cfg_src
    for old, new in replacements:
        if old not in out:
            raise ValueError(f'配置项未找到，无法生成无人值守 Notebook: {old}')
        out = out.replace(old, new, 1)

    unattended_knobs = dedent('''
    # --- 无人值守全自动流水线控制 ---
    UNATTENDED_MAX_HEAL_ROUNDS = 4         # 翻译补漏最多自动循环轮数
    UNATTENDED_MAX_RECOVERIES = 2          # 单阶段报错最多自动自愈重试次数
    UNATTENDED_STUBBORN_FALLBACK_MAX = 50  # 仅在连续两轮零进展确认顽固、且残留 <= 此上限时允许 fallback 打包
    UNATTENDED_BROWSER_DOWNLOAD = False    # 挂机模式默认关闭浏览器异步下载（避免与销毁 Runtime 竞争或断连卡住；成品已完整归档至 Drive）
    UNATTENDED_AUTO_UNASSIGN = True        # 跑完或最终硬报错后自动销毁 Colab Runtime（防空烧 CU）
    UNATTENDED_UNASSIGN_FLUSH_SEC = 15     # 销毁前等待 Drive 刷盘同步的秒数
    UNATTENDED_RELEASE_PREFIX = 'v933-full-auto'  # Drive 归档目录前缀: MyDrive/TSW7-LocStudio/releases/<前缀>-<时间戳>/
    ''').strip()
    return out + '\n\n' + unattended_knobs


UNATTENDED_CELL2_RUNNER = dedent(r'''
# ==============================================================================
# 无人值守全自动闭环：翻译 -> 自动补漏 -> 二审+润色 -> 顽固项核验 -> 归档下载 -> 销毁 Runtime
# ==============================================================================
import traceback
from tqdm.auto import tqdm

_RUN_TS = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
_RELEASE_DIR = WORK_ROOT / 'releases' / f'{UNATTENDED_RELEASE_PREFIX}-{_RUN_TS}'
_RELEASE_DIR.mkdir(parents=True, exist_ok=True)
_RECOVERY_LOG: list[str] = []
_HARD_ERROR: BaseException | None = None
_FORCED_SLOTS_CAP: int | None = None
FORCED_REVIEW_SLOTS_CAP: int | None = None


def _log_event(msg: str):
    ts_str = datetime.now(timezone.utc).strftime('%H:%M:%S')
    line = f'[{ts_str} UTC] {msg}'
    _RECOVERY_LOG.append(line)
    print(line, flush=True)


def _remaining_ids(plan: dict) -> set[str]:
    out = {sid for sid in plan['selected_sids'] if sid not in plan['resolved_layers']}
    out.update(plan.get('isolated_extra_unresolved') or ())
    return out


def _count_remaining() -> tuple[int, int, dict]:
    _data = (STRINGS, DLC_TABLES, MOD_TABLES, OFFICIAL_MEM, GLOSSARY)
    plan = compute_work_plan(*_data, reuse_drive_tm=REUSE_DRIVE_TM, run_tag=RUN_TAG, session_id=SESSION_ID)
    rem_ids = _remaining_ids(plan)
    return len(rem_ids), len(plan['selected_sids']), plan


def _capture_snapshot() -> str:
    parts = []
    try:
        gpu = subprocess.run(
            ['nvidia-smi', '--query-gpu=name,memory.used,memory.total,utilization.gpu', '--format=csv,noheader'],
            capture_output=True, text=True, timeout=10,
        )
        if gpu.stdout.strip():
            parts.append('GPU: ' + gpu.stdout.strip())
    except Exception:
        pass
    log_cands = sorted(LOCAL_CACHE.glob('server-*.log'), key=lambda p: p.stat().st_mtime, reverse=True) if LOCAL_CACHE.is_dir() else []
    log_cands.extend([LOCAL_CACHE / 'llama_server.log', Path('/tmp/llama_server.log')])
    for log_cand in log_cands:
        if log_cand.is_file():
            try:
                tail = log_cand.read_text(encoding='utf-8', errors='replace').splitlines()[-60:]
                parts.append(f'--- {log_cand.name} (last 60 lines) ---\n' + '\n'.join(tail))
                break
            except Exception:
                pass
    return '\n'.join(parts)


def _repair_corrupt_jsonl_files() -> int:
    backup_dir = LIB_DIR / f'auto_recovery_{_RUN_TS}'
    repaired_lines = 0
    with _DRIVE_SYNC_LOCK:
        targets: list[Path] = []
        for base_p in (AI_TM_PATH, STATION_TM_PATH, TEMPLATE_TM_PATH, AI_REVIEW_DONE_PATH, AI_POLISH_DONE_PATH):
            targets.append(base_p)
            spool = _tm_spool_path(base_p)
            targets.append(spool)
            targets.append(spool.with_suffix(spool.suffix + '.flushing'))
        for p in targets:
            if not p.is_file():
                continue
            raw_bytes = p.read_bytes()
            good_lines: list[bytes] = []
            bad = 0
            for raw_line in raw_bytes.splitlines():
                if not raw_line.strip():
                    continue
                try:
                    txt = raw_line.decode('utf-8')
                    json.loads(txt)
                    good_lines.append(raw_line)
                except Exception:
                    bad += 1
            if bad > 0:
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, backup_dir / p.name)
                p.write_bytes((b'\n'.join(good_lines) + b'\n') if good_lines else b'')
                repaired_lines += bad
                _log_event(f'[自愈] 已在锁内备份并修复 {p.name}，剔除损坏行 {bad} 行（备份目录: {backup_dir.name}）')
    return repaired_lines


def _ask_model_diagnose(stage: str, exc_text: str, snapshot: str) -> tuple[str, str]:
    """Ask the running local LLM server to analyze a non-crash error and pick a safe recovery action."""
    srv = globals().get('server')
    if srv is None or srv.poll() is not None or not globals().get('base_url'):
        return ('ABORT', '本地推理服务未存活，跳过模型自诊断')
    prompt = (
        '你是自动化运维诊断器。以下是 TSW7 翻译流水线的报错现场，请判断最合理的恢复动作，'
        '仅输出合法 JSON：{"action": "RETRY_SAME"|"LOWER_SLOTS"|"REPAIR_JSONL"|"ABORT", "reason": "不超过40字中文原因"}。\n'
        f'阶段: {stage}\n'
        f'报错栈(截断):\n{exc_text[-1800:]}\n'
        f'环境快照:\n{snapshot[-1000:]}'
    )
    try:
        resp = requests.post(
            f'{base_url}/chat/completions',
            headers=headers,
            json={
                'model': globals().get('chosen') or MODEL,
                'messages': [
                    {'role': 'system', 'content': '只输出合法 JSON，不要任何解释。'},
                    {'role': 'user', 'content': prompt},
                ],
                'temperature': 0.0,
                'max_tokens': 160,
            },
            timeout=25,
        )
        if resp.ok:
            content = resp.json()['choices'][0]['message']['content']
            m = re.search(r'\{[^{}]*"action"[^{}]*\}', content)
            if m:
                parsed = json.loads(m.group(0))
                act = str(parsed.get('action', 'ABORT')).upper().strip()
                why = str(parsed.get('reason', '')).strip()
                if act in ('RETRY_SAME', 'LOWER_SLOTS', 'REPAIR_JSONL', 'ABORT'):
                    return (act, f'模型自诊断: {why}')
    except Exception as diag_e:
        return ('ABORT', f'模型自诊断调用失败: {diag_e}')
    return ('ABORT', '模型未返回可执行恢复指令')


def _decide_recovery(stage: str, exc: BaseException, exc_text: str) -> tuple[str, str]:
    low = exc_text.lower()
    if isinstance(exc, (UnicodeDecodeError, json.JSONDecodeError)) or 'unicodedecodeerror' in low:
        return ('REPAIR_JSONL', '检测到 JSONL 编码/截断损坏，执行自动备份与坏行剔除')
    if any(k in low for k in ('out of memory', 'cuda error', 'oom', 'ggml_backend_cuda', 'cudamalloc', 'failed to allocate')):
        return ('LOWER_SLOTS', '检测到显存不足/OOM，降低并发槽位并重启推理服务')
    if '看门狗熔断' in exc_text or 'stall' in low:
        return ('LOWER_SLOTS', '检测到并发看门狗熔断（长时间零进展），降低并发槽位并重启推理服务')
    if any(k in low for k in ('connectionerror', 'remotedisconnected', 'connection refused', 'broken pipe', 'server exited', 'poll()')):
        return ('LOWER_SLOTS', '检测到推理服务断连或异常退出，降并发重启服务后断点续跑')
    if any(k in low for k in ('429', 'too many requests', 'cas client error', 'file reconstruction error')):
        os.environ['HF_HUB_DISABLE_XET'] = '1'
        return ('RETRY_SAME', '检测到 HuggingFace CDN 429 限流/分片重建失败，已关闭 Xet 改用标准 HTTP 退避续传')
    if any(k in low for k in ('timeout', 'readtimeout', '502', '503', '504', 'temporarily unavailable')):
        return ('RETRY_SAME', '检测到临时超时/网关波动，重启服务后退避重试')
    return _ask_model_diagnose(stage, exc_text, _capture_snapshot())


def _apply_recovery(action: str):
    global PARALLEL_SLOTS, GEMMA_REVIEW_SLOTS, active_slots, chosen, _FORCED_SLOTS_CAP, FORCED_REVIEW_SLOTS_CAP
    if action == 'REPAIR_JSONL':
        _repair_corrupt_jsonl_files()
        stop_server()
        time.sleep(3)
    elif action == 'LOWER_SLOTS':
        cur_active = int(globals().get('active_slots') or _FORCED_SLOTS_CAP or PARALLEL_SLOTS)
        new_cap = max(1, cur_active // 2)
        stop_server()
        _FORCED_SLOTS_CAP = new_cap
        FORCED_REVIEW_SLOTS_CAP = new_cap
        PARALLEL_SLOTS = min(int(PARALLEL_SLOTS), new_cap)
        GEMMA_REVIEW_SLOTS = min(int(GEMMA_REVIEW_SLOTS), new_cap)
        active_slots = new_cap
        _log_event(f'[自愈] 已锁定并发上限为 {new_cap}（原 active_slots={cur_active}），重启服务生效')
        time.sleep(5)
    elif action == 'RETRY_SAME':
        stop_server()
        time.sleep(15)


def _run_stage_with_recovery(stage_name: str, fn):
    for attempt in range(UNATTENDED_MAX_RECOVERIES + 1):
        try:
            return fn()
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            exc_text = traceback.format_exc()
            _log_event(f'[报错] 阶段 {stage_name} 第 {attempt + 1} 次执行失败: {type(exc).__name__}: {exc}')
            if attempt >= UNATTENDED_MAX_RECOVERIES:
                _log_event(f'[终止] 阶段 {stage_name} 已达最大自愈次数 ({UNATTENDED_MAX_RECOVERIES})，转硬报错。')
                raise
            action, reason = _decide_recovery(stage_name, exc, exc_text)
            _log_event(f'[诊断] 动作={action} | 依据={reason}')
            if action == 'ABORT':
                _log_event(f'[终止] 诊断判定不可自动恢复，转硬报错。')
                raise
            _apply_recovery(action)


def _do_translate_pass():
    global chosen, active_slots
    if globals().get('serving_model') != MODEL or globals().get('server') is None or server.poll() is not None:
        chosen, active_slots = start_llama_server(MODEL, parallel_slots=_FORCED_SLOTS_CAP, reasoning_effort='off')
    reset_stop_signal()
    with InferenceMeter():
        return run_audit_and_repair(
            STRINGS, DLC_TABLES, MOD_TABLES, OFFICIAL_MEM, GLOSSARY,
            endpoint_url=base_url,
            model_name=chosen,
            req_headers=headers,
            active_slots=active_slots,
            bundle_mode=BUNDLE_MODE,
            reuse_drive_tm=REUSE_DRIVE_TM,
            run_tag=RUN_TAG,
            session_id=SESSION_ID,
            prune_stale=bool(globals().get('PRUNE_LIBRARY_TO_CURRENT', False)),
            tqdm_cls=tqdm,
        )


def _do_review_pass():
    _review_data = (STRINGS, DLC_TABLES, MOD_TABLES, OFFICIAL_MEM, GLOSSARY)
    try:
        return run_secondary_review(_review_data, tqdm)
    finally:
        stop_server()


try:
    _log_event(f'启动无人值守全量流程 | RUN_TAG={RUN_TAG} | 输入包={INPUT_FILE.name} | 归档目录={_RELEASE_DIR}')

    # --- 阶段 1：一译 + 自动补漏循环 ---
    _review_only_mode = bool(globals().get('REVIEW_ONLY', False))
    confirmed_stubborn = _review_only_mode
    stall_rounds = 0

    if _review_only_mode:
        rem_ro, total_ro, _ = _count_remaining()
        _log_event(f'[续审直通] REVIEW_ONLY=True，跳过一译与补漏（当前待补 {rem_ro:,} / {total_ro:,}），直接进入二审与打包。')
    else:
        for heal_round in range(1, UNATTENDED_MAX_HEAL_ROUNDS + 1):
            rem_before, total_sel, plan_before = _count_remaining()
            rem_ids_before = _remaining_ids(plan_before)
            _log_event(f'[一译/补漏 第 {heal_round}/{UNATTENDED_MAX_HEAL_ROUNDS} 轮] 当前待译/待补 {rem_before:,} / {total_sel:,}')
            if rem_before == 0:
                _log_event('[一译完成] 待补已清零，直接进入二审。')
                break
            _run_stage_with_recovery(f'translate_round_{heal_round}', _do_translate_pass)
            flush_jsonl_tm()
            rem_after, total_sel, plan_after = _count_remaining()
            rem_ids_after = _remaining_ids(plan_after)
            _log_event(f'[一译/补漏 第 {heal_round} 轮结束] 剩余待补 {rem_after:,} / {total_sel:,}')
            if rem_after == 0:
                _log_event('[一译完成] 所有条目已全部补齐。')
                break
            if rem_ids_after == rem_ids_before:
                confirmed_stubborn = True
                _log_event(f'[顽固早停] 本轮对完全相同的 {rem_after:,} 条零进展，立即确认顽固并停止继续空转烧 CU。')
                break
            if rem_after >= rem_before:
                stall_rounds += 1
                _log_event(f'[补漏停滞] 连续停滞第 {stall_rounds} 轮（剩余 {rem_after:,} 条无减少）')
                if stall_rounds >= 2:
                    confirmed_stubborn = True
                    _log_event(f'[确认顽固] 连续 2 轮零进展，确认剩余 {rem_after:,} 条为顽固失败项，停止继续空转补漏。')
                    break
            else:
                stall_rounds = 0

    # --- 阶段 2：Gemma 4 31B 异构二审 + Pass-2b 长段去翻译腔润色 ---
    _log_event('[二审/润色] 开始执行 Gemma 4 31B 高危审校与长段叙事润色...')
    _run_stage_with_recovery('secondary_review', _do_review_pass)
    flush_jsonl_tm()

    # --- 阶段 3：审后终检，若出现新缺口再补一轮并复审 ---
    rem_final, total_sel, _ = _count_remaining()
    _log_event(f'[审后终检] 原文 {total_sel:,} 条，剩余待补 {rem_final:,} 条。')
    if rem_final > 0 and not confirmed_stubborn:
        _log_event(f'[审后补漏] 发现 {rem_final:,} 条缺口，自动回补 1 轮并复审...')
        _run_stage_with_recovery('post_review_heal', _do_translate_pass)
        flush_jsonl_tm()
        _run_stage_with_recovery('post_review_recheck', _do_review_pass)
        flush_jsonl_tm()
        rem_after_post, _, _ = _count_remaining()
        if rem_after_post >= rem_final:
            confirmed_stubborn = True
        rem_final = rem_after_post
        _log_event(f'[审后补漏结束] 最终剩余待补 {rem_final:,} 条（确认顽固={confirmed_stubborn}）。')

    # --- 阶段 4：严格门禁判定（缺译数 + 必审合并台账双门禁，Fail-Closed，与可选润色解耦） ---
    _state_path = OUTPUT_DIR / 'mandatory_audit_state.json'
    _unres_path = OUTPUT_DIR / 'ai_review_unresolved.json'
    if not _state_path.is_file():
        if _unres_path.is_file():
            try:
                _loaded_unres = json.loads(_unres_path.read_text(encoding='utf-8'))
            except (OSError, ValueError) as exc:
                raise RuntimeError(f'必审未解决项文件 ai_review_unresolved.json 损坏，拒绝自动出包：{exc}') from exc
            if not isinstance(_loaded_unres, list):
                raise RuntimeError('必审未解决项文件 ai_review_unresolved.json 格式非法，拒绝自动出包！')
            if _loaded_unres:
                raise RuntimeError(
                    f'存在 {len(_loaded_unres)} 条必审硬缺陷尚未闭环（详见 ai_review_unresolved.json），拒绝自动出包！'
                )
        else:
            raise RuntimeError('缺少必审合并台账 mandatory_audit_state.json（审核阶段未正常落盘），Fail-Closed 拒绝自动出包！')
    else:
        try:
            _audit_state = json.loads(_state_path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f'必审合并台账 mandatory_audit_state.json 损坏，Fail-Closed 拒绝自动出包：{exc}') from exc
        if not isinstance(_audit_state, dict) or not isinstance(_audit_state.get('items'), dict):
            raise RuntimeError('必审合并台账 mandatory_audit_state.json 结构非法，Fail-Closed 拒绝自动出包！')
        _unres_items = _audit_state['items']
        _unres_cnt = int(_audit_state.get('unresolved_count', len(_unres_items)))
        if _unres_items or _unres_cnt > 0:
            _status_counts: dict[str, int] = {}
            for _it in _unres_items.values():
                _st = str(_it.get('status', 'unknown')) if isinstance(_it, dict) else 'unknown'
                _status_counts[_st] = _status_counts.get(_st, 0) + 1
            raise RuntimeError(
                f'存在 {max(len(_unres_items), _unres_cnt)} 条必审硬缺陷/无响应/顺序争议尚未闭环 '
                f'({_status_counts}，详见 mandatory_audit_state.json），拒绝自动出包！'
            )

    allow_partial_pack = False
    if rem_final == 0:
        _log_event('[门禁通过] 待补为 0 且必审项已全部闭环，执行严格全量打包。')
    elif confirmed_stubborn and rem_final <= UNATTENDED_STUBBORN_FALLBACK_MAX:
        allow_partial_pack = True
        _log_event(
            f'[门禁放行-顽固Fallback] 已确认剩余 {rem_final} 条为顽固项'
            f'（<= 上限 {UNATTENDED_STUBBORN_FALLBACK_MAX}），允许带 fallback.csv 打包导出。'
        )
    else:
        raise RuntimeError(
            f'最终仍有 {rem_final:,} 条未完成（confirmed_stubborn={confirmed_stubborn}, '
            f'fallback上限={UNATTENDED_STUBBORN_FALLBACK_MAX}），拒绝导出残缺包！'
        )

    # --- 阶段 5：打包导出 + 归档至 Google Drive releases/ + 触发浏览器下载 ---
    outputs = _run_stage_with_recovery(
        'pack_outputs',
        lambda: pack_outputs(
            STRINGS, DLC_TABLES, MOD_TABLES, OFFICIAL_MEM, GLOSSARY,
            allow_partial=allow_partial_pack,
            reuse_drive_tm=REUSE_DRIVE_TM,
            run_tag=RUN_TAG,
            session_id=SESSION_ID,
        ),
    )

    archived_files: list[str] = []
    _extra_audit_artifacts = [
        OUTPUT_DIR / 'stage1_stations_review.csv',
        OUTPUT_DIR / 'ai_review_proposals.csv',
        OUTPUT_DIR / 'ai_review_proposals.jsonl',
        OUTPUT_DIR / 'mandatory_audit_state.json',
        OUTPUT_DIR / 'ai_review_unresolved.json',
    ]
    for p in list(outputs) + [a for a in _extra_audit_artifacts if a.is_file()]:
        p = Path(p)
        if p.is_file():
            dst = _RELEASE_DIR / p.name
            shutil.copy2(p, dst)
            archived_files.append(f'{dst.name} ({dst.stat().st_size / (1024 * 1024):.2f} MB)')

    for aux_name in ('fallback.csv', 'ai_review_changes.csv', 'ai_review_arbiter.csv', 'ai_polish_changes.csv', 'failure_events.jsonl', 'term_research.csv'):
        aux_src = OUTPUT_DIR / aux_name
        if aux_src.is_file():
            shutil.copy2(aux_src, _RELEASE_DIR / aux_name)
            archived_files.append(aux_name)

    summary_md = '\n'.join([
        f'# TSW7 无人值守全量构建报告 ({_RUN_TS} UTC)',
        '',
        f'- **RUN_TAG**: `{RUN_TAG}`',
        f'- **输入包**: `{INPUT_FILE.name}`',
        f'- **原文总数**: {total_sel:,}',
        f'- **最终剩余待补**: {rem_final:,} (confirmed_stubborn={confirmed_stubborn}, fallback_used={allow_partial_pack})',
        f'- **归档目录**: `{_RELEASE_DIR}`',
        '',
        '## 归档文件',
        *[f'- `{item}`' for item in archived_files],
        '',
        '## 流水线事件日志',
        *[f'- {line}' for line in _RECOVERY_LOG],
        '',
    ])
    (_RELEASE_DIR / 'RUN_SUMMARY.md').write_text(summary_md, encoding='utf-8')
    _log_event(f'[归档完成] 已备份 {len(archived_files)} 个成品与报告至 {_RELEASE_DIR}')

    if IN_COLAB and UNATTENDED_BROWSER_DOWNLOAD:
        for p in outputs:
            try:
                files.download(str(p))
            except Exception as dl_e:
                _log_event(f'[下载提示] 浏览器下载 {Path(p).name} 未触发（可能已断连，不影响 Drive 归档）: {dl_e}')

except BaseException as exc:
    _HARD_ERROR = exc
    err_tb = traceback.format_exc()
    snap = _capture_snapshot()
    try:
        rem_err, total_err, _ = _count_remaining()
    except Exception:
        rem_err, total_err = -1, -1
    diag_md = '\n'.join([
        f'# TSW7 无人值守流水线硬报错诊断单 ({_RUN_TS} UTC)',
        '',
        f'- **RUN_TAG**: `{RUN_TAG}`',
        f'- **输入包**: `{INPUT_FILE.name}`',
        f'- **异常类型**: `{type(exc).__name__}: {exc}`',
        f'- **中断时进度**: 剩余待补 `{rem_err}` / 总计 `{total_err}`（已保存进度可直接用同一 `RUN_TAG` 断点续跑）',
        '',
        '## 完整 Traceback',
        '```text',
        err_tb.strip(),
        '```',
        '',
        '## 环境与服务端快照',
        '```text',
        snap.strip() or '(无快照)',
        '```',
        '',
        '## 恢复尝试日志',
        *[f'- {line}' for line in _RECOVERY_LOG],
        '',
    ])
    try:
        diag_path = _RELEASE_DIR / 'ERROR_DIAGNOSIS.md'
        diag_path.write_text(diag_md, encoding='utf-8')
        shutil.copy2(diag_path, OUTPUT_DIR / f'ERROR_DIAGNOSIS_{RUN_TAG}_{_RUN_TS}.md')
        print(f'\n[硬报错] 已写入完整诊断单: {diag_path}\n', flush=True)
    except Exception as w_e:
        print(f'[硬报错] 诊断单写入失败: {w_e}', flush=True)
    raise
finally:
    try:
        stop_server()
    except Exception:
        pass
    try:
        flush_jsonl_tm()
    except Exception:
        pass
    if IN_COLAB and UNATTENDED_AUTO_UNASSIGN and not isinstance(_HARD_ERROR, KeyboardInterrupt):
        _status_txt = '成功完成' if _HARD_ERROR is None else f'硬报错终止 ({type(_HARD_ERROR).__name__})'
        print(f'\n[收尾] 状态: {_status_txt}。等待 {UNATTENDED_UNASSIGN_FLUSH_SEC} 秒确保 Google Drive 刷盘同步...', flush=True)
        try:
            os.sync()
        except Exception:
            pass
        time.sleep(UNATTENDED_UNASSIGN_FLUSH_SEC)
        try:
            if SAVE_TO_DRIVE and drive is not None:
                drive.flush_and_unmount()
        except Exception as um_e:
            print(f'[收尾] drive.flush_and_unmount 提示: {um_e}', flush=True)
        try:
            from google.colab import runtime as _colab_runtime
            print('[收尾] 正在自动销毁 Colab Runtime（释放 GPU / 停止计费）...', flush=True)
            _colab_runtime.unassign()
        except Exception as rt_e:
            print(f'[收尾] runtime.unassign() 调用失败: {rt_e}', flush=True)
    elif isinstance(_HARD_ERROR, KeyboardInterrupt):
        print('\n[收尾] 检测到手动中断，已保存进度并保留当前 Runtime。', flush=True)
''').strip()


def build_unattended():
    rt = load_sections(ROOT / 'colab_runtime.py')
    bench = (ROOT / 'benchmark.py').read_text(encoding='utf-8')
    refs = (ROOT / 'reference_pass.py').read_text(encoding='utf-8')
    locres_core = (ROOT / 'locres.py').read_text(encoding='utf-8').split('\ndef asset_text(')[0].strip()
    text_ops_core = (ROOT / 'text_ops.py').read_text(encoding='utf-8').strip()

    prepare = dedent('''
    _data = (STRINGS, DLC_TABLES, MOD_TABLES, OFFICIAL_MEM, GLOSSARY)
    prepare_references(globals(), _data, online=WEB_LOOKUP and not REVIEW_ONLY, limit=WEB_LIMIT)
    print('预审清单', OUTPUT_DIR / 'term_research.csv', '官中例句', OUTPUT_DIR / 'official_examples.csv')
    ''').strip()

    calibrate = dedent('''
    if (CALIBRATE or COMPARE_QUANTS) and not REVIEW_ONLY:
        calibrate_l4(globals(), _data)
    ''').strip()

    cells = []

    def add(kind: str, source: str):
        content = dedent(source).strip() + '\n'
        cell = {
            'cell_type': kind,
            'id': f'cell-{len(cells) + 1:02d}',
            'metadata': {},
            'source': content.splitlines(keepends=True),
        }
        if kind == 'code':
            compile(content, cell['id'], 'exec')
            cell['execution_count'] = None
            cell['outputs'] = []
        cells.append(cell)

    add('markdown', '''
    # TSW7 简体中文工作台 · 无人值守全量自动版（点「全部运行」即可挂机）

    - **全新批次隔离**：默认 `RUN_TAG = 'studio-v933-full-auto-Q5_K_M'`，读取 `MyDrive/TSW7-LocStudio/inputs/TSW7-V9-Full-Input.zip`。
    - **Cell 1（初始化与试译）**：自动配置变量、挂载 Drive、加载输入包、构建单包术语档案、按 GPU 档位启动 `Qwen3.8-27B` 并执行试译自检。
    - **Cell 2（无人值守闭环）**：一译 → 自动补漏循环（直至待补为 0，或连续 2 轮零进展确认顽固）→ `Gemma 4 31B` 异构二审与 Pass-2b 长段润色 → 审后复检 → 导出 `.pak`（仅确认顽固且 `<= 50` 条时允许附 `fallback.csv`）→ 归档备份到 `MyDrive/TSW7-LocStudio/releases/v933-full-auto-<时间戳>/` 并触发下载 → **刷盘后自动销毁 Runtime**。
    - **报错自愈**：遇 OOM / 服务断连 / JSONL 坏行 / 超时自动诊断并重试（每阶段最多 2 次）；非崩溃异常会交由在线模型自诊断；若仍失败则写入 `ERROR_DIAGNOSIS.md` 到 Drive 后硬报错并销毁 Runtime，不空烧算力。
    ''')

    preview_guarded = (
        "if globals().get('REVIEW_ONLY'):\n"
        "    print('[续审直通] REVIEW_ONLY=True，跳过 Qwen 试译，Cell 2 将直接进入 Gemma 4 31B 三级二审与打包。')\n"
        "else:\n"
        + '\n'.join(('    ' + ln if ln.strip() else '') for ln in rt['preview'].splitlines())
    )
    cell1_code = '\n\n'.join([
        _patch_config_for_unattended(rt['config']),
        rt['load'],
        locres_core,
        text_ops_core,
        rt['engine'],
        refs,
        prepare,
        rt['backend'],
        bench,
        calibrate,
        preview_guarded,
    ])
    add('markdown', '## Cell 1：全自动初始化、挂载 Drive、启动模型并试译')
    add('code', cell1_code)

    cell2_code = '\n\n'.join([
        rt['pack_lib'],
        UNATTENDED_CELL2_RUNNER,
    ])
    add('markdown', '## Cell 2：无人值守闭环（翻译 → 自动补漏 → 二审润色 → 导出归档下载 → 销毁 Runtime）')
    add('code', cell2_code)

    notebook = {
        'cells': cells,
        'metadata': {
            'accelerator': 'GPU',
            'colab': {'provenance': [], 'gpuType': 'L4'},
            'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'},
            'language_info': {'name': 'python'},
        },
        'nbformat': 4,
        'nbformat_minor': 5,
    }
    NOTEBOOK_OUT.write_text(json.dumps(notebook, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f'Built unattended notebook: {NOTEBOOK_OUT} ({len(cells)} cells)')


if __name__ == '__main__':
    build_unattended()
