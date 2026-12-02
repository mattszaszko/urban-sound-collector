"""CLI entry point for the Urban IoT live INMP441 edge collector."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import List, TextIO

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from core.audio_constants import (
    CAPTURE_CHUNK_SAMPLES,
    CAPTURE_SAMPLE_RATE,
    CAPTURE_STARTUP_DISCARD_SECONDS,
)
from core.audio_writer import (
    DEFAULT_AUDIO_FORMAT,
    audio_suffix,
    normalize_audio_format,
    open_audio_writer,
)
from core.capture_alsa import AlsAudioCapture
from core.clap_capture import DynamicClapCapture
from core.clap_event_buffer import ChunkTelemetry
from core.clap_trigger import (
    CLAP_STATUS_GATED,
    CLAP_STATUS_PENDING,
    CLAP_STATUS_SCHEDULED,
    CLAP_STATUS_SKIPPED,
    CLAP_STATUS_TRIGGERED,
    ClapTriggerState,
    evaluate_arm,
    load_trigger_config,
)
from core.classifier_clap import ClapClassifier
from core.classifier_dasm import DasmClassifier
from core.classifier_tflite import (
    DEFAULT_MODEL_PATH,
    MODEL_VERSION,
    YamnetTFLiteClassifier,
)
from core.dasm_capture import FixedDasmCapture
from core.events import build_noise_event, new_recording_id, utc_now_iso
from core.host_identity import default_device_id
from core.label_summary import LabelSummary
from core.loudness import DEFAULT_CALIB_OFFSET, LoudnessEngine
from core.pcm import int32_frames_to_float32
from core.spectrum import SpectrumEngine
from core.yamnet_preprocess import (
    DEFAULT_AMBIENT_GAIN_MARGIN_DB,
    DEFAULT_AMBIENT_PERCENTILE,
    DEFAULT_AMBIENT_WINDOW_CHUNKS,
    DEFAULT_EFFECTIVE_SLACK_DB,
    DEFAULT_GAIN_SMOOTH_CHUNKS,
    DEFAULT_GATE_DELTA_DB,
    DEFAULT_GATE_DELTA_MIN_DBFS,
    DEFAULT_GATE_RELEASE_CHUNKS,
    DEFAULT_GATE_SENSITIVITY_DB,
    DEFAULT_GATE_SUBWINDOW_MS,
    DEFAULT_HPF_HZ,
    DEFAULT_MAX_GAIN_CEILING_DB,
    DEFAULT_MAX_GAIN_MIN_DB,
    DEFAULT_TARGET_DBFS,
    YamnetPreprocessor,
    silence_predictions,
)

DEFAULT_ALSA_DEVICE = "plughw:3,0"
DEFAULT_LOG_DIR = Path("logs")

logger = logging.getLogger("urban_sound_collector")


def parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description=(
            "Urban IoT edge collector: capture INMP441 audio via ALSA, "
            "compute A-weighted loudness, classify with YAMNet TFLite, "
            "analyse spectrum (Z + A 1/3-octave), and emit JSONL events."
        )
    )
    parser.add_argument(
        "--device-id",
        type=str,
        default=default_device_id(),
        help=f"Logical device id for events (default: {default_device_id()})",
    )
    parser.add_argument(
        "--alsa-device",
        type=str,
        default=DEFAULT_ALSA_DEVICE,
        help=f"ALSA capture device (default: {DEFAULT_ALSA_DEVICE})",
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "pyalsa", "arecord"),
        default="auto",
        help="ALSA capture backend (default: auto).",
    )
    parser.add_argument(
        "--calib-offset",
        type=float,
        default=DEFAULT_CALIB_OFFSET,
        help=f"Relative dBA calibration offset (default: {DEFAULT_CALIB_OFFSET})",
    )
    parser.add_argument(
        "--model-path",
        type=Path,
        default=DEFAULT_MODEL_PATH,
        help=f"Path to yamnet.tflite (default: {DEFAULT_MODEL_PATH})",
    )
    parser.add_argument(
        "--yamnet-hpf-hz",
        type=float,
        default=DEFAULT_HPF_HZ,
        help=f"YAMNet high-pass cutoff in Hz (default: {DEFAULT_HPF_HZ}).",
    )
    parser.add_argument(
        "--yamnet-target-dbfs",
        type=float,
        default=DEFAULT_TARGET_DBFS,
        help=(
            "YAMNet RMS normalization target in dBFS "
            f"(default: {DEFAULT_TARGET_DBFS})."
        ),
    )
    parser.add_argument(
        "--yamnet-gate-sensitivity-db",
        type=float,
        default=DEFAULT_GATE_SENSITIVITY_DB,
        help=(
            "Silence gate open offset above L90 ambient floor in dB "
            f"(default: {DEFAULT_GATE_SENSITIVITY_DB})."
        ),
    )
    parser.add_argument(
        "--yamnet-gate-ambient-chunks",
        type=int,
        default=DEFAULT_AMBIENT_WINDOW_CHUNKS,
        help=(
            "Rolling window size for L90 ambient floor in chunks "
            f"(default: {DEFAULT_AMBIENT_WINDOW_CHUNKS}, ~5 min)."
        ),
    )
    parser.add_argument(
        "--yamnet-gate-percentile",
        type=float,
        default=DEFAULT_AMBIENT_PERCENTILE,
        help=(
            "Percentile for ambient noise floor (L90 = 10th percentile; "
            f"default: {DEFAULT_AMBIENT_PERCENTILE})."
        ),
    )
    parser.add_argument(
        "--yamnet-gate-delta-db",
        type=float,
        default=DEFAULT_GATE_DELTA_DB,
        help=(
            "Force gate open when peak sub-window RMS jumps by this many dB "
            f"vs previous chunk (default: {DEFAULT_GATE_DELTA_DB}; 0 disables)."
        ),
    )
    parser.add_argument(
        "--yamnet-gate-delta-min-dbfs",
        type=float,
        default=DEFAULT_GATE_DELTA_MIN_DBFS,
        help=(
            "Minimum gate_level_dbfs required for a ΔRMS force-open "
            f"(default: {DEFAULT_GATE_DELTA_MIN_DBFS})."
        ),
    )
    parser.add_argument(
        "--yamnet-gate-subwindow-ms",
        type=float,
        default=DEFAULT_GATE_SUBWINDOW_MS,
        help=(
            "Sub-window length in ms for peak RMS gate level "
            f"(default: {DEFAULT_GATE_SUBWINDOW_MS}; 0 = full-chunk RMS)."
        ),
    )
    parser.add_argument(
        "--yamnet-gate-release-chunks",
        type=int,
        default=DEFAULT_GATE_RELEASE_CHUNKS,
        help=(
            "Close gate after this many consecutive chunks below open "
            f"(default: {DEFAULT_GATE_RELEASE_CHUNKS})."
        ),
    )
    parser.add_argument(
        "--yamnet-ambient-gain-margin-db",
        type=float,
        default=DEFAULT_AMBIENT_GAIN_MARGIN_DB,
        help=(
            "L90-tied AGC: max_gain = target - floor - margin (dB) "
            f"(default: {DEFAULT_AMBIENT_GAIN_MARGIN_DB})."
        ),
    )
    parser.add_argument(
        "--yamnet-effective-slack-db",
        type=float,
        default=DEFAULT_EFFECTIVE_SLACK_DB,
        help=(
            "Require gate_level + max_gain >= target - slack before YAMNet "
            f"(default: {DEFAULT_EFFECTIVE_SLACK_DB})."
        ),
    )
    parser.add_argument(
        "--yamnet-max-gain-min-db",
        type=float,
        default=DEFAULT_MAX_GAIN_MIN_DB,
        help=(
            "Minimum dynamic AGC boost cap in dB "
            f"(default: {DEFAULT_MAX_GAIN_MIN_DB})."
        ),
    )
    parser.add_argument(
        "--yamnet-max-gain-ceiling-db",
        type=float,
        default=DEFAULT_MAX_GAIN_CEILING_DB,
        help=(
            "Hard ceiling on dynamic AGC boost in dB "
            f"(default: {DEFAULT_MAX_GAIN_CEILING_DB})."
        ),
    )
    parser.add_argument(
        "--yamnet-gain-smooth-chunks",
        type=int,
        default=DEFAULT_GAIN_SMOOTH_CHUNKS,
        help=(
            "Chunks over which to smooth YAMNet normalization gain "
            f"(default: {DEFAULT_GAIN_SMOOTH_CHUNKS})."
        ),
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=None,
        help=(
            "Write JSONL events to this file (one JSON object per line). "
            "Each line is flushed and fsync'd so a crash keeps prior chunks."
        ),
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=DEFAULT_LOG_DIR,
        help=f"Directory for per-run log files (default: {DEFAULT_LOG_DIR})",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Do not print JSON events to stdout (use with --output).",
    )
    parser.add_argument(
        "--no-spectrum",
        action="store_true",
        help="Disable Branch C spectral analysis (1/3-octave Z + A summaries).",
    )
    parser.add_argument(
        "--enable-clap",
        action="store_true",
        help=(
            "Enable event-driven CLAP zero-shot with dynamic energy slicing "
            "(HPF + peak-norm + repeatpad before ONNX; requires rebuilt prompt embeddings). "
            "Mutually exclusive with --enable-dasm."
        ),
    )
    parser.add_argument(
        "--enable-dasm",
        action="store_true",
        help=(
            "Enable event-driven DASM open-vocab SED with a fixed ±5 s window "
            "(shared Heavy ML triggers; ORT FP32 + baked query vectors). "
            "Mutually exclusive with --enable-clap."
        ),
    )
    parser.add_argument(
        "--record-audio",
        action="store_true",
        help=(
            "Write ungained mono 16-bit PCM audio @ capture rate alongside the "
            "JSONL (default path: same stem as -o; format from --audio-format)."
        ),
    )
    parser.add_argument(
        "--audio-format",
        choices=("flac", "wav"),
        default=DEFAULT_AUDIO_FORMAT,
        help=(
            "Lossless audio container when --record-audio is set "
            f"(default: {DEFAULT_AUDIO_FORMAT}). FLAC is smaller than WAV."
        ),
    )
    parser.add_argument(
        "--audio-path",
        type=Path,
        default=None,
        help="Explicit audio output path (implies --record-audio).",
    )
    parser.add_argument(
        "--record-wav",
        action="store_true",
        help="Deprecated alias for --record-audio --audio-format wav.",
    )
    parser.add_argument(
        "--wav-path",
        type=Path,
        default=None,
        help="Deprecated alias for --audio-path (forces WAV when used alone).",
    )
    return parser.parse_args(argv)


def default_output_path(device_id: str, recording_id: str) -> Path:
    """Build a default JSONL path under recordings/."""
    safe_device = device_id.replace("/", "-").replace(" ", "_")
    return Path("recordings") / f"{safe_device}_{recording_id}.jsonl"


def default_log_path(log_dir: Path, device_id: str, recording_id: str) -> Path:
    """Build a unique per-recording log path (never overwrite previous files)."""
    safe_device = device_id.replace("/", "-").replace(" ", "_")
    return log_dir / f"{safe_device}_{recording_id}.log"


def setup_logging(log_path: Path) -> None:
    """Log to stderr and a durable per-recording file under logs/."""
    log_path.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )
    # Force UTC timestamps in the log file.
    formatter.converter = __import__("time").gmtime

    file_handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(formatter)
    stderr_handler.setLevel(logging.INFO)

    root.addHandler(file_handler)
    root.addHandler(stderr_handler)


# Forcing every line to the SD card (~86,000 times a day) wears it out. Lines are
# still flushed to the OS immediately (the web UI sees them live, and they survive
# a crash of this process); only a power cut can lose up to this many seconds.
DEFAULT_FSYNC_INTERVAL_S = 5.0


def _fsync_interval_from_env() -> float:
    """Seconds between forced disk writes (``USC_FSYNC_INTERVAL_S``, 0 = every line)."""
    raw = os.environ.get("USC_FSYNC_INTERVAL_S", "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_FSYNC_INTERVAL_S
    except ValueError:
        return DEFAULT_FSYNC_INTERVAL_S


class JsonlWriter:
    """Append JSONL: flush every line, ``fsync`` at most every few seconds.

    Also keeps a running label summary (``<name>.labels.json``) for the web UI's
    label settings page, refreshed every ``SUMMARY_EVERY`` events and on close.
    """

    SUMMARY_EVERY = 300

    def __init__(self, path: Path, *, fsync_interval_s: float | None = None) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle: TextIO = self.path.open("a", encoding="utf-8")
        self.labels = LabelSummary()
        self._since_summary = 0
        self.fsync_interval_s = (
            _fsync_interval_from_env()
            if fsync_interval_s is None
            else max(0.0, float(fsync_interval_s))
        )
        self._last_fsync = time.monotonic()

    def observe(self, event: dict) -> None:
        self.labels.add_event(event)
        self._since_summary += 1
        if self._since_summary >= self.SUMMARY_EVERY:
            self._write_summary(self.handle.tell())

    def _write_summary(self, source_size: int | None = None) -> None:
        self._since_summary = 0
        try:
            self.labels.write(self.path, source_size=source_size)
        except OSError as exc:
            logging.getLogger(__name__).warning("Label summary write failed: %s", exc)

    def write_line(self, line: str) -> None:
        self.handle.write(line + "\n")
        self.handle.flush()
        now = time.monotonic()
        if now - self._last_fsync >= self.fsync_interval_s:
            os.fsync(self.handle.fileno())
            self._last_fsync = now

    def close(self) -> None:
        try:
            self.handle.flush()
            os.fsync(self.handle.fileno())
        except OSError:
            pass
        self.handle.close()
        self._write_summary()


def emit_event(
    event: dict,
    *,
    stdout: bool,
    writer: JsonlWriter | None,
) -> None:
    """Print one JSON event to stdout and/or append to a JSONL file.

    File writes flush + fsync so each chunk survives a hard crash/power loss
    (at the cost of more SD-card wear).
    """
    line = json.dumps(event, ensure_ascii=False)
    if stdout:
        print(line, flush=True)
    if writer is not None:
        writer.write_line(line)
        writer.observe(event)


def stream_live(
    *,
    classifier: YamnetTFLiteClassifier,
    device_id: str,
    recording_id: str,
    alsa_device: str,
    backend: str,
    calib_offset: float,
    yamnet_preprocessor: YamnetPreprocessor,
    output_path: Path,
    print_stdout: bool,
    enable_spectrum: bool = True,
    enable_clap: bool = False,
    clap_classifier: ClapClassifier | None = None,
    enable_dasm: bool = False,
    dasm_classifier: DasmClassifier | None = None,
    audio_path: Path | None = None,
    audio_format: str = DEFAULT_AUDIO_FORMAT,
) -> int:
    """Capture audio, run triple-branch analysis, emit JSONL events.

    Branch A: A-weighted loudness at 48 kHz (ungained).
    Branch B: YAMNet TFLite at 16 kHz (dynamic HPF + RMS normalize).
    Branch C: Z- and A-weighted 1/3-octave spectrum at 48 kHz (ungained).
    Optional CLAP: dynamic energy slice after YAMNet wake (lookback onset,
    settle/max-duration offset, then repeatpad to 10 s CLAP input; same HPF
    as Branch B, then peak-norm; no RMS AGC).
    Optional DASM: fixed ±5 s window after the same shared YAMNet arm rules;
    ORT multilabel spans (exclusive with CLAP).
    Optional audio: ungained mono 16-bit PCM @ capture rate (FLAC or WAV).
    Startup: discard the first ~2 s of PCM (mic/ALSA settle pop) before
    any branch, audio file, or JSONL processing.

    Returns:
        Number of events written.
    """
    if enable_clap and enable_dasm:
        raise ValueError("enable_clap and enable_dasm are mutually exclusive")
    chunk_index = 0
    events_written = 0
    gated_chunks = 0
    clap_triggers = 0
    clap_skips = 0
    dasm_triggers = 0
    dasm_skips = 0
    startup_discard_samples_left = int(
        round(CAPTURE_SAMPLE_RATE * CAPTURE_STARTUP_DISCARD_SECONDS)
    )
    capture: AlsAudioCapture | None = None
    writer: JsonlWriter | None = None
    audio_writer = None
    resolved_audio_format = normalize_audio_format(audio_format)

    loudness = LoudnessEngine(
        sample_rate=float(CAPTURE_SAMPLE_RATE),
        calib_offset=calib_offset,
    )
    spectrum_engine: SpectrumEngine | None = None
    if enable_spectrum:
        spectrum_engine = SpectrumEngine(sample_rate=float(CAPTURE_SAMPLE_RATE))

    heavy_state = ClapTriggerState()
    heavy_config = None
    clap_job: DynamicClapCapture | None = None
    dasm_job: FixedDasmCapture | None = None
    if enable_clap:
        if clap_classifier is None:
            raise ValueError("enable_clap requires a ClapClassifier instance")
        heavy_config = load_trigger_config()
        clap_job = DynamicClapCapture(
            sample_rate=int(CAPTURE_SAMPLE_RATE),
            lookback_seconds=float(heavy_config.lookback_seconds),
            pre_onset_pad_ms=float(heavy_config.pre_onset_pad_ms),
            end_settle_chunks=int(heavy_config.end_settle_chunks),
            max_event_seconds=float(heavy_config.max_event_seconds),
            onset_dba_margin_db=float(heavy_config.onset_dba_margin_db),
            peak_decay_db=float(heavy_config.peak_decay_db),
        )
        logger.info(
            "CLAP enabled: dynamic_energy lookback=%ss pad=%sms settle=%s "
            "max_event=%ss margin_db=%s peak_decay_db=%s cooldown=%ss "
            "dba_threshold=%s trigger_labels=%s ambiguous_labels=%s",
            heavy_config.lookback_seconds,
            heavy_config.pre_onset_pad_ms,
            heavy_config.end_settle_chunks,
            heavy_config.max_event_seconds,
            heavy_config.onset_dba_margin_db,
            heavy_config.peak_decay_db,
            heavy_config.cooldown_seconds,
            heavy_config.dba_threshold,
            len(heavy_config.trigger_labels),
            len(heavy_config.ambiguous_labels),
        )
    if enable_dasm:
        if dasm_classifier is None:
            raise ValueError("enable_dasm requires a DasmClassifier instance")
        heavy_config = load_trigger_config()
        win = dasm_classifier.window
        dasm_job = FixedDasmCapture(
            sample_rate=int(CAPTURE_SAMPLE_RATE),
            pre_roll_s=float(win.pre_roll_s),
            post_roll_s=float(win.post_roll_s),
        )
        logger.info(
            "DASM enabled: fixed_pm pre=%ss post=%ss cooldown=%ss "
            "dba_threshold=%s trigger_labels=%s ambiguous_labels=%s",
            win.pre_roll_s,
            win.post_roll_s,
            heavy_config.cooldown_seconds,
            heavy_config.dba_threshold,
            len(heavy_config.trigger_labels),
            len(heavy_config.ambiguous_labels),
        )

    logger.info(
        "Opening INMP441 stream: device_id=%s, recording_id=%s, alsa=%s, backend=%s, "
        "rate=%s Hz, format=S32_LE, chunk_samples=%s, calib_offset=%s, "
        "yamnet_hpf_hz=%s, yamnet_hpf_order=%s, yamnet_target_dbfs=%s, "
        "yamnet_ambient_gain_margin_db=%s, yamnet_effective_slack_db=%s, "
        "yamnet_max_gain_min_db=%s, yamnet_max_gain_ceiling_db=%s, "
        "yamnet_gate_mode=dynamic_l90, "
        "yamnet_gate_sensitivity_db=%s, yamnet_gate_release_chunks=%s, "
        "yamnet_gate_ambient_chunks=%s, yamnet_gate_percentile=%s, "
        "yamnet_gate_delta_db=%s, yamnet_gate_delta_min_dbfs=%s, "
        "yamnet_gate_subwindow_ms=%s, yamnet_gain_smooth_chunks=%s, "
        "startup_discard_s=%s, model=%s, spectrum=%s",
        device_id,
        recording_id,
        alsa_device,
        backend,
        CAPTURE_SAMPLE_RATE,
        CAPTURE_CHUNK_SAMPLES,
        calib_offset,
        yamnet_preprocessor.hpf_hz,
        yamnet_preprocessor.hpf_order,
        yamnet_preprocessor.target_dbfs,
        yamnet_preprocessor.ambient_gain_margin_db,
        yamnet_preprocessor.effective_slack_db,
        yamnet_preprocessor.max_gain_min_db,
        yamnet_preprocessor.max_gain_ceiling_db,
        yamnet_preprocessor.gate_sensitivity_db,
        yamnet_preprocessor.gate_release_chunks,
        yamnet_preprocessor.ambient_window_chunks,
        yamnet_preprocessor.ambient_percentile,
        yamnet_preprocessor.gate_delta_db,
        yamnet_preprocessor.gate_delta_min_dbfs,
        yamnet_preprocessor.gate_subwindow_ms,
        yamnet_preprocessor.gain_smooth_chunks,
        CAPTURE_STARTUP_DISCARD_SECONDS,
        MODEL_VERSION,
        enable_spectrum,
    )
    logger.info("Recording JSONL to: %s", output_path.resolve())
    if audio_path is not None:
        logger.info(
            "Recording %s audio to: %s",
            resolved_audio_format.upper(),
            audio_path.resolve(),
        )
    if print_stdout:
        logger.info("Streaming JSON to stdout. Press Ctrl+C to stop.")
    else:
        logger.info("JSON stdout disabled (--quiet). Press Ctrl+C to stop.")

    try:
        writer = JsonlWriter(output_path)
        if audio_path is not None:
            audio_writer = open_audio_writer(
                audio_path,
                audio_format=resolved_audio_format,
                sample_rate=int(CAPTURE_SAMPLE_RATE),
            )
        capture = AlsAudioCapture(
            alsa_device,
            CAPTURE_CHUNK_SAMPLES,
            backend=backend,
        )

        for raw_chunk in capture.iter_chunks():
            # Discard leading PCM so the mic/ALSA power-on pop never reaches
            # loudness, audio file, HPF state, CLAP ring, or JSONL.
            if startup_discard_samples_left > 0:
                take = min(int(raw_chunk.size), startup_discard_samples_left)
                startup_discard_samples_left -= take
                if startup_discard_samples_left > 0:
                    continue
                logger.info(
                    "Discarded first %.1fs of capture (mic startup settle).",
                    CAPTURE_STARTUP_DISCARD_SECONDS,
                )
                # If this chunk still has samples after the discard window,
                # drop the whole chunk anyway so branches always see full
                # ~0.975 s frames.
                continue

            if events_written == 0:
                logger.info("First audio chunk received; pipeline is live.")
            pcm = int32_frames_to_float32(raw_chunk)

            # Branch A — human loudness @ capture rate (no classifier gain).
            metrics = loudness.analyse(pcm)

            # Branch C — Z- and A-weighted spectrum @ capture rate (no gain).
            spectrum = (
                spectrum_engine.analyse(pcm) if spectrum_engine is not None else None
            )

            # Branch B — YAMNet @ 16 kHz (HPF, dynamic normalize, silence gate).
            try:
                prep = yamnet_preprocessor.prepare(pcm)
                if prep.gated:
                    predictions = silence_predictions()
                    gated_chunks += 1
                else:
                    predictions = classifier.predict(prep.waveform_16k)
            except (ValueError, RuntimeError) as exc:
                logger.warning("Chunk %s classification failed: %s", chunk_index, exc)
                chunk_index += 1
                continue

            # Write audio only for chunks that produce a JSONL event (keeps Inspect sync).
            if audio_writer is not None:
                audio_writer.write_float32(pcm)

            clap_payload = None
            event_created_at = utc_now_iso()
            if (
                enable_clap
                and clap_classifier is not None
                and heavy_config is not None
                and clap_job is not None
            ):
                top_label = predictions[0]["label"] if predictions else "n/a"
                dba_spl = float(metrics["dBA_spl"])
                created_at = event_created_at
                prep_meta = prep.metadata or {}
                if "gate_open" in prep_meta:
                    gate_open = bool(prep_meta["gate_open"])
                else:
                    gate_open = not bool(prep.gated)
                telem = ChunkTelemetry(
                    gate_open=gate_open,
                    dba_spl=dba_spl,
                    raw_rms_dbfs=(
                        float(prep_meta["raw_rms_dbfs"])
                        if prep_meta.get("raw_rms_dbfs") is not None
                        else None
                    ),
                    ambient_noise_floor_dbfs=(
                        float(prep_meta["ambient_noise_floor_dbfs"])
                        if prep_meta.get("ambient_noise_floor_dbfs") is not None
                        else None
                    ),
                    chunk_index=chunk_index,
                )
                # Always update lookback; extends active capture when armed.
                clap_job.feed(pcm, telem)

                if clap_job.active:
                    if clap_job.ready:
                        try:
                            clap_result = clap_classifier.predict(clap_job.waveform())
                            link = dict(clap_job.meta)
                            clap_payload = {
                                "clap_status": CLAP_STATUS_TRIGGERED,
                                "clap_predictions": clap_result.predictions,
                                "clap_top_label": clap_result.top_label,
                                "clap_top_confidence": clap_result.top_confidence,
                                "clap_model_name": clap_result.model_name,
                                "clap_model_version": clap_result.model_version,
                                "clap_meta": {
                                    **link,
                                    "window": "dynamic_energy",
                                    "window_seconds": link.get("event_seconds"),
                                    "inference_ms": clap_result.inference_ms,
                                    "cooldown_seconds": heavy_config.cooldown_seconds,
                                },
                            }
                            clap_triggers += 1
                            logger.info(
                                "CLAP triggered reason=%s top=%s ms=%s "
                                "trigger_chunk=%s event_s=%s capped=%s",
                                link.get("trigger_reason"),
                                clap_result.top_label,
                                clap_result.inference_ms,
                                link.get("trigger_chunk_index"),
                                link.get("event_seconds"),
                                link.get("capped"),
                            )
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("CLAP inference failed: %s", exc)
                            clap_payload = {
                                "clap_status": CLAP_STATUS_SKIPPED,
                                "clap_predictions": [],
                                "clap_top_label": None,
                                "clap_top_confidence": None,
                                "clap_meta": {
                                    **dict(clap_job.meta),
                                    "trigger_reason": f"error:{exc}",
                                },
                            }
                            clap_skips += 1
                        clap_job.clear()
                    else:
                        clap_payload = {
                            "clap_status": CLAP_STATUS_PENDING,
                            "clap_predictions": [],
                            "clap_top_label": None,
                            "clap_top_confidence": None,
                            "clap_meta": {
                                **dict(clap_job.meta),
                                "window": "dynamic_energy",
                                "captured_seconds": round(
                                    clap_job.captured_samples
                                    / float(CAPTURE_SAMPLE_RATE),
                                    2,
                                ),
                            },
                        }
                else:
                    should_arm, status, reason = evaluate_arm(
                        gated=bool(prep.gated),
                        top_label=str(top_label),
                        dba_spl=dba_spl,
                        preroll_ready=clap_job.warm,
                        capture_active=False,
                        config=heavy_config,
                        state=heavy_state,
                    )
                    if should_arm:
                        clap_job.arm(
                            {
                                "trigger_chunk_index": chunk_index,
                                "trigger_created_at": created_at,
                                "trigger_reason": reason,
                                "trigger_yamnet_label": str(top_label),
                                "trigger_dBA_spl": dba_spl,
                            }
                        )
                        heavy_state.last_arm_monotonic = time.monotonic()
                        if clap_job.ready:
                            # Seed already hit max duration (rare) — infer now.
                            try:
                                clap_result = clap_classifier.predict(
                                    clap_job.waveform()
                                )
                                link = dict(clap_job.meta)
                                clap_payload = {
                                    "clap_status": CLAP_STATUS_TRIGGERED,
                                    "clap_predictions": clap_result.predictions,
                                    "clap_top_label": clap_result.top_label,
                                    "clap_top_confidence": clap_result.top_confidence,
                                    "clap_model_name": clap_result.model_name,
                                    "clap_model_version": clap_result.model_version,
                                    "clap_meta": {
                                        **link,
                                        "window": "dynamic_energy",
                                        "window_seconds": link.get("event_seconds"),
                                        "inference_ms": clap_result.inference_ms,
                                        "cooldown_seconds": heavy_config.cooldown_seconds,
                                    },
                                }
                                clap_triggers += 1
                            except Exception as exc:  # noqa: BLE001
                                logger.warning("CLAP inference failed: %s", exc)
                                clap_payload = {
                                    "clap_status": CLAP_STATUS_SKIPPED,
                                    "clap_predictions": [],
                                    "clap_top_label": None,
                                    "clap_top_confidence": None,
                                    "clap_meta": {
                                        **dict(clap_job.meta),
                                        "trigger_reason": f"error:{exc}",
                                    },
                                }
                                clap_skips += 1
                            clap_job.clear()
                        else:
                            clap_payload = {
                                "clap_status": CLAP_STATUS_SCHEDULED,
                                "clap_predictions": [],
                                "clap_top_label": None,
                                "clap_top_confidence": None,
                                "clap_meta": {
                                    **dict(clap_job.meta),
                                    "window": "dynamic_energy",
                                },
                            }
                            logger.info(
                                "CLAP scheduled reason=%s chunk=%s "
                                "(dynamic slice onset=%s)",
                                reason,
                                chunk_index,
                                clap_job.meta.get("t_start_reason"),
                            )
                    else:
                        clap_payload = {
                            "clap_status": status,
                            "clap_predictions": [],
                            "clap_top_label": None,
                            "clap_top_confidence": None,
                            "clap_meta": {"trigger_reason": reason},
                        }
                        if status in {CLAP_STATUS_SKIPPED, CLAP_STATUS_GATED}:
                            clap_skips += 1

            dasm_payload = None
            if (
                enable_dasm
                and dasm_classifier is not None
                and heavy_config is not None
                and dasm_job is not None
            ):
                top_label = predictions[0]["label"] if predictions else "n/a"
                dba_spl = float(metrics["dBA_spl"])
                created_at = event_created_at
                prep_meta = prep.metadata or {}
                if "gate_open" in prep_meta:
                    gate_open = bool(prep_meta["gate_open"])
                else:
                    gate_open = not bool(prep.gated)
                telem = ChunkTelemetry(
                    gate_open=gate_open,
                    dba_spl=dba_spl,
                    raw_rms_dbfs=(
                        float(prep_meta["raw_rms_dbfs"])
                        if prep_meta.get("raw_rms_dbfs") is not None
                        else None
                    ),
                    ambient_noise_floor_dbfs=(
                        float(prep_meta["ambient_noise_floor_dbfs"])
                        if prep_meta.get("ambient_noise_floor_dbfs") is not None
                        else None
                    ),
                    chunk_index=chunk_index,
                )
                dasm_job.feed(pcm, telem)

                if dasm_job.active:
                    if dasm_job.ready:
                        try:
                            dasm_result = dasm_classifier.predict(dasm_job.waveform())
                            link = dict(dasm_job.meta)
                            event_s = float(link.get("event_seconds") or dasm_job.event_seconds)
                            dasm_payload = {
                                "status": CLAP_STATUS_TRIGGERED,
                                "window_start_utc": link.get("trigger_created_at"),
                                "window_end_utc": created_at,
                                "event_seconds": event_s,
                                "labels": dasm_result.labels,
                                "top_label": dasm_result.top_label,
                                "top_confidence": dasm_result.top_confidence,
                                "model_name": dasm_result.model_name,
                                "model_version": dasm_result.model_version,
                                "inference_ms": dasm_result.inference_ms,
                                "trigger_reason": link.get("trigger_reason"),
                                "trigger_yamnet_label": link.get("trigger_yamnet_label"),
                                "trigger_chunk_index": link.get("trigger_chunk_index"),
                                "mel": dasm_result.mel_meta,
                            }
                            dasm_triggers += 1
                            logger.info(
                                "DASM triggered reason=%s top=%s conf=%.3f ms=%s "
                                "trigger_chunk=%s event_s=%s labels=%s",
                                link.get("trigger_reason"),
                                dasm_result.top_label,
                                float(dasm_result.top_confidence or 0.0),
                                dasm_result.inference_ms,
                                link.get("trigger_chunk_index"),
                                event_s,
                                len(dasm_result.labels),
                            )
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("DASM inference failed: %s", exc)
                            dasm_payload = {
                                "status": CLAP_STATUS_SKIPPED,
                                "labels": [],
                                "trigger_reason": f"error:{exc}",
                            }
                            dasm_skips += 1
                        dasm_job.clear()
                    else:
                        dasm_payload = {
                            "status": CLAP_STATUS_PENDING,
                            "labels": [],
                            "event_seconds": dasm_job.event_seconds,
                            "trigger_reason": dasm_job.meta.get("trigger_reason"),
                            "post_collected": dasm_job.post_collected_samples,
                        }
                else:
                    should_arm, status, reason = evaluate_arm(
                        gated=bool(prep.gated),
                        top_label=str(top_label),
                        dba_spl=dba_spl,
                        preroll_ready=dasm_job.warm,
                        capture_active=False,
                        config=heavy_config,
                        state=heavy_state,
                    )
                    if should_arm:
                        dasm_job.arm(
                            {
                                "trigger_chunk_index": chunk_index,
                                "trigger_created_at": created_at,
                                "trigger_reason": reason,
                                "trigger_yamnet_label": str(top_label),
                                "trigger_dBA_spl": dba_spl,
                            }
                        )
                        heavy_state.last_arm_monotonic = time.monotonic()
                        dasm_payload = {
                            "status": CLAP_STATUS_SCHEDULED,
                            "labels": [],
                            "event_seconds": dasm_job.event_seconds,
                            "trigger_reason": reason,
                            "window": "fixed_pm",
                        }
                        logger.info(
                            "DASM scheduled reason=%s chunk=%s (fixed ±%ss)",
                            reason,
                            chunk_index,
                            dasm_job.pre_roll_s,
                        )
                    else:
                        dasm_payload = {
                            "status": status,
                            "labels": [],
                            "trigger_reason": reason,
                        }
                        if status in {CLAP_STATUS_SKIPPED, CLAP_STATUS_GATED}:
                            dasm_skips += 1

            result = build_noise_event(
                device_id=device_id,
                chunk_index=chunk_index,
                recording_id=recording_id,
                rms_unweighted=metrics["rms_unweighted"],
                rms_a_weighted=metrics["rms_a_weighted"],
                dba_spl=metrics["dBA_spl"],
                laf_max_db=metrics.get("LAFmax_dB"),
                predictions=predictions,
                spectrum=spectrum,
                yamnet_preprocess=prep.metadata,
                clap=clap_payload,
                dasm=dasm_payload,
                created_at=event_created_at,
            )
            emit_event(
                result,
                stdout=print_stdout,
                writer=writer,
            )
            events_written += 1
            chunk_index += 1

            # Heartbeat every ~60 chunks (~1 min) so logs show progress.
            if events_written % 60 == 0:
                logger.info(
                    "Progress: %s event(s) written (chunk_index=%s, top=%s, "
                    "gated=%s/%s, clap_triggers=%s, clap_skips=%s, "
                    "dasm_triggers=%s, dasm_skips=%s, file=%s)",
                    events_written,
                    chunk_index - 1,
                    result.get("top_label"),
                    gated_chunks,
                    events_written,
                    clap_triggers,
                    clap_skips,
                    dasm_triggers,
                    dasm_skips,
                    writer.path.name,
                )

    except KeyboardInterrupt:
        logger.info("Stopping capture (KeyboardInterrupt).")
    finally:
        if capture is not None:
            capture.close()
            logger.info("Audio stream closed.")
        if audio_writer is not None:
            audio_final = audio_writer.path
            audio_writer.close()
            logger.info(
                "Closed %s recording: %s",
                resolved_audio_format.upper(),
                audio_final.resolve(),
            )
        if writer is not None:
            final_path = writer.path
            writer.close()
            logger.info(
                "Wrote %s event(s); last file %s",
                events_written,
                final_path.resolve(),
            )

    return events_written


def main(argv: List[str] | None = None) -> int:
    """Run live INMP441 capture with loudness + YAMNet classification.

    Returns:
        Process exit code (0 on success, non-zero on failure).
    """
    args = parse_args(argv)
    recording_id = new_recording_id()
    output_path = args.output or default_output_path(args.device_id, recording_id)
    log_path = default_log_path(args.log_dir, args.device_id, recording_id)
    print_stdout = not args.quiet

    setup_logging(log_path)
    logger.info("Logging to: %s", log_path.resolve())

    # Web UI stop sends SIGTERM; convert to KeyboardInterrupt so finally: closes FLAC/WAV.
    def _stop_handler(signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _stop_handler)
    except (ValueError, OSError):
        pass

    logger.info("Loading YAMNet TFLite from %s ...", args.model_path)
    try:
        classifier = YamnetTFLiteClassifier(model_path=args.model_path)
    except (FileNotFoundError, RuntimeError) as exc:
        logger.error("%s", exc)
        return 1

    try:
        yamnet_preprocessor = YamnetPreprocessor(
            sample_rate=float(CAPTURE_SAMPLE_RATE),
            hpf_hz=args.yamnet_hpf_hz,
            target_dbfs=args.yamnet_target_dbfs,
            ambient_gain_margin_db=args.yamnet_ambient_gain_margin_db,
            effective_slack_db=args.yamnet_effective_slack_db,
            max_gain_min_db=args.yamnet_max_gain_min_db,
            max_gain_ceiling_db=args.yamnet_max_gain_ceiling_db,
            gain_smooth_chunks=max(1, args.yamnet_gain_smooth_chunks),
            ambient_window_chunks=max(1, args.yamnet_gate_ambient_chunks),
            gate_sensitivity_db=args.yamnet_gate_sensitivity_db,
            ambient_percentile=args.yamnet_gate_percentile,
            gate_delta_db=args.yamnet_gate_delta_db,
            gate_delta_min_dbfs=args.yamnet_gate_delta_min_dbfs,
            gate_subwindow_ms=args.yamnet_gate_subwindow_ms,
            gate_release_chunks=max(1, args.yamnet_gate_release_chunks),
        )
        if args.enable_clap and args.enable_dasm:
            logger.error("--enable-clap and --enable-dasm are mutually exclusive")
            return 2

        clap_classifier = None
        if args.enable_clap:
            try:
                clap_classifier = ClapClassifier(hpf_hz=args.yamnet_hpf_hz)
            except (FileNotFoundError, RuntimeError, ValueError) as exc:
                logger.error("CLAP unavailable: %s", exc)
                return 1

        dasm_classifier = None
        if args.enable_dasm:
            try:
                dasm_classifier = DasmClassifier(hpf_hz=args.yamnet_hpf_hz)
            except (FileNotFoundError, RuntimeError, ValueError) as exc:
                logger.error("DASM unavailable: %s", exc)
                return 1

        audio_path: Path | None = None
        audio_format = normalize_audio_format(args.audio_format)
        if args.record_wav and not args.record_audio and args.audio_path is None:
            # Legacy flag alone → WAV for backward compatibility.
            audio_format = "wav"
        if args.audio_path is not None:
            audio_path = args.audio_path
        elif args.wav_path is not None:
            audio_path = args.wav_path
            audio_format = "wav"
        elif args.record_audio or args.record_wav:
            audio_path = Path(output_path).with_suffix(audio_suffix(audio_format))

        events_written = stream_live(
            classifier=classifier,
            device_id=args.device_id,
            recording_id=recording_id,
            alsa_device=args.alsa_device,
            backend=args.backend,
            calib_offset=args.calib_offset,
            yamnet_preprocessor=yamnet_preprocessor,
            output_path=output_path,
            print_stdout=print_stdout,
            enable_spectrum=not args.no_spectrum,
            enable_clap=bool(args.enable_clap),
            clap_classifier=clap_classifier,
            enable_dasm=bool(args.enable_dasm),
            dasm_classifier=dasm_classifier,
            audio_path=audio_path,
            audio_format=audio_format,
        )
    except ValueError as exc:
        logger.error("%s", exc)
        return 2
    except Exception as exc:  # noqa: BLE001 — surface device/open errors cleanly
        logger.exception("Fatal error: %s", exc)
        return 1

    if events_written == 0:
        logger.warning("No events were recorded.")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
