"""CLAP and DASM configuration APIs."""


from __future__ import annotations

import json
import logging
import subprocess

from fastapi import APIRouter, Request
from fastapi.responses import (
    JSONResponse,
)

from web import config
from web.guards import _require_admin_for_clap_write, _require_auth_json
from web.recordings import _query_flag

logger = logging.getLogger("noiserisk.web")
router = APIRouter()


@router.get("/api/clap/prompts")
async def api_clap_prompts_get(request: Request):
    denied = _require_auth_json(request)
    if denied:
        return denied
    from core.clap_onnx import onnx_ready_status
    from core.clap_prompts import embedding_sync_status, load_prompt_pairs

    pairs = load_prompt_pairs(config.CLAP_PROMPTS_PATH) if config.CLAP_PROMPTS_PATH.exists() else []
    sync = embedding_sync_status(pairs, prompts_path=config.CLAP_PROMPTS_PATH)
    return JSONResponse(
        {
            "ok": True,
            "prompts": [{"label": p.label, "prompt": p.prompt} for p in pairs],
            "sync": sync,
            "onnx": onnx_ready_status(),
        }
    )


@router.put("/api/clap/prompts")
async def api_clap_prompts_put(request: Request):
    denied = _require_admin_for_clap_write(request)
    if denied:
        return denied
    from core.clap_prompts import ClapPromptPair, save_prompt_pairs

    body = await request.json()
    raw = body.get("prompts", [])
    try:
        pairs = [
            ClapPromptPair(label=str(x["label"]).strip(), prompt=str(x["prompt"]).strip())
            for x in raw
        ]
        save_prompt_pairs(pairs, config.CLAP_PROMPTS_PATH)
    except (KeyError, TypeError, ValueError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "count": len(pairs)})


@router.post("/api/clap/embeddings/rebuild")
async def api_clap_embeddings_rebuild(request: Request):
    denied = _require_admin_for_clap_write(request)
    if denied:
        return denied
    from core.classifier_clap import rebuild_text_embeddings

    try:
        result = rebuild_text_embeddings(prompts_path=config.CLAP_PROMPTS_PATH)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse(result)


@router.get("/api/clap/triggers")
async def api_clap_triggers_get(request: Request):
    denied = _require_auth_json(request)
    if denied:
        return denied
    from core.clap_trigger import load_trigger_config

    cfg = load_trigger_config(config.CLAP_TRIGGERS_PATH)
    return JSONResponse(
        {
            "ok": True,
            "cooldown_seconds": cfg.cooldown_seconds,
            "dba_threshold": cfg.dba_threshold,
            "lookback_seconds": cfg.lookback_seconds,
            "pre_onset_pad_ms": cfg.pre_onset_pad_ms,
            "end_settle_chunks": cfg.end_settle_chunks,
            "max_event_seconds": cfg.max_event_seconds,
            "onset_dba_margin_db": cfg.onset_dba_margin_db,
            "peak_decay_db": cfg.peak_decay_db,
            "trigger_labels": cfg.trigger_labels,
            "ambiguous_labels": cfg.ambiguous_labels,
        }
    )


@router.put("/api/clap/triggers")
async def api_clap_triggers_put(request: Request):
    denied = _require_admin_for_clap_write(request)
    if denied:
        return denied
    from core.clap_trigger import ClapTriggerConfig, save_trigger_config

    body = await request.json()
    try:
        cfg = ClapTriggerConfig(
            cooldown_seconds=float(body.get("cooldown_seconds", 5)),
            dba_threshold=float(body.get("dba_threshold", 55)),
            lookback_seconds=float(body.get("lookback_seconds", 4)),
            pre_onset_pad_ms=float(body.get("pre_onset_pad_ms", 150)),
            end_settle_chunks=int(body.get("end_settle_chunks", 2)),
            max_event_seconds=float(body.get("max_event_seconds", 5)),
            onset_dba_margin_db=float(body.get("onset_dba_margin_db", 3)),
            peak_decay_db=float(body.get("peak_decay_db", 5)),
            trigger_labels=list(body.get("trigger_labels", [])),
            ambiguous_labels=list(body.get("ambiguous_labels", [])),
        )
        save_trigger_config(cfg, config.CLAP_TRIGGERS_PATH)
    except (TypeError, ValueError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True})


@router.get("/api/clap/yamnet-catalog")
async def api_yamnet_catalog(request: Request):
    denied = _require_auth_json(request)
    if denied:
        return denied
    if not config.YAMNET_CATALOG_PATH.exists():
        return JSONResponse(
            {"ok": False, "error": "catalog missing; run sync script"},
            status_code=404,
        )
    data = json.loads(config.YAMNET_CATALOG_PATH.read_text(encoding="utf-8"))
    return JSONResponse({"ok": True, **data})


@router.post("/api/clap/yamnet-catalog/sync")
async def api_yamnet_catalog_sync(request: Request):
    denied = _require_admin_for_clap_write(request)
    if denied:
        return denied
    script = config.REPO_ROOT / "scripts" / "sync_yamnet_label_catalog.py"
    # Prefer local CSV (always available); upstream optional via query.
    use_upstream = _query_flag(request, "upstream", default=False)
    cmd = [config.PYTHON, str(script)]
    if use_upstream:
        cmd.append("--from-upstream")
    try:
        completed = subprocess.run(
            cmd,
            cwd=str(config.REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
    if completed.returncode != 0:
        return JSONResponse(
            {
                "ok": False,
                "error": completed.stderr.strip() or completed.stdout.strip() or "sync failed",
            },
            status_code=500,
        )
    data = json.loads(config.YAMNET_CATALOG_PATH.read_text(encoding="utf-8"))
    return JSONResponse(
        {
            "ok": True,
            "label_count": len(data.get("labels", [])),
            "themes": data.get("themes", []),
            "synced_at": data.get("synced_at"),
            "log": completed.stdout.strip(),
        }
    )


# ---------------------------------------------------------------------------
# DASM config APIs (prompts + window + status)
# ---------------------------------------------------------------------------

@router.get("/api/dasm/prompts")
async def api_dasm_prompts_get(request: Request):
    denied = _require_auth_json(request)
    if denied:
        return denied
    from core.dasm_onnx import OPEN_VOCAB_SLOTS, onnx_ready_status
    from core.dasm_prompts import embedding_sync_status, load_prompt_pairs

    pairs = load_prompt_pairs(config.DASM_PROMPTS_PATH) if config.DASM_PROMPTS_PATH.exists() else []
    sync = embedding_sync_status(
        pairs,
        prompts_path=config.DASM_PROMPTS_PATH,
        embeddings_path=config.DASM_EMBEDDINGS_PATH,
    )
    return JSONResponse(
        {
            "ok": True,
            "prompts": [{"label": p.label, "prompt": p.prompt} for p in pairs],
            "open_vocab_slots": OPEN_VOCAB_SLOTS,
            "sync": sync,
            "onnx": onnx_ready_status(),
            "rebuild_hint": (
                "No in-app rebuild. On a PC with the Transformer4SED spike + MGA-CLAP, "
                "run: python scripts/bake_dasm_embeddings.py --spike-root <T4SED>, "
                "commit config/dasm_query_embeddings.npz, then git pull on the Pi. "
                f"ONNX must be exported with --n-extra {OPEN_VOCAB_SLOTS} (pad budget)."
            ),
        }
    )


@router.put("/api/dasm/prompts")
async def api_dasm_prompts_put(request: Request):
    denied = _require_admin_for_clap_write(request)
    if denied:
        return denied
    from core.dasm_prompts import DasmPromptPair, save_prompt_pairs

    body = await request.json()
    raw = body.get("prompts", [])
    try:
        pairs = [
            DasmPromptPair(
                label=str(x["label"]).strip(), prompt=str(x["prompt"]).strip()
            )
            for x in raw
        ]
        save_prompt_pairs(pairs, config.DASM_PROMPTS_PATH)
    except (KeyError, TypeError, ValueError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "count": len(pairs)})


@router.get("/api/dasm/window")
async def api_dasm_window_get(request: Request):
    denied = _require_auth_json(request)
    if denied:
        return denied
    from core.dasm_prompts import load_window_config

    cfg = load_window_config(config.DASM_WINDOW_PATH)
    return JSONResponse(
        {
            "ok": True,
            "pre_roll_s": cfg.pre_roll_s,
            "post_roll_s": cfg.post_roll_s,
            "frame_threshold": cfg.frame_threshold,
            "min_span_s": cfg.min_span_s,
            "frames_per_second": cfg.frames_per_second,
        }
    )


@router.put("/api/dasm/window")
async def api_dasm_window_put(request: Request):
    denied = _require_admin_for_clap_write(request)
    if denied:
        return denied
    from core.dasm_prompts import DasmWindowConfig, save_window_config

    body = await request.json()
    try:
        cfg = DasmWindowConfig(
            pre_roll_s=float(body.get("pre_roll_s", 5.0)),
            post_roll_s=float(body.get("post_roll_s", 5.0)),
            frame_threshold=float(body.get("frame_threshold", 0.35)),
            min_span_s=float(body.get("min_span_s", 0.15)),
            frames_per_second=float(body.get("frames_per_second", 50.0)),
        ).normalized()
        save_window_config(cfg, config.DASM_WINDOW_PATH)
    except (TypeError, ValueError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True})


@router.get("/api/dasm/status")
async def api_dasm_status(request: Request):
    denied = _require_auth_json(request)
    if denied:
        return denied
    from core.dasm_onnx import onnx_ready_status
    from core.dasm_prompts import embedding_sync_status, load_prompt_pairs

    pairs = load_prompt_pairs(config.DASM_PROMPTS_PATH) if config.DASM_PROMPTS_PATH.exists() else []
    return JSONResponse(
        {
            "ok": True,
            "onnx": onnx_ready_status(),
            "sync": embedding_sync_status(
                pairs,
                prompts_path=config.DASM_PROMPTS_PATH,
                embeddings_path=config.DASM_EMBEDDINGS_PATH,
            ),
        }
    )
