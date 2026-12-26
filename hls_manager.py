#!/usr/bin/env python3
"""
FFmpeg HLS remuxing, live browser capture encoding, hardware encoder detection,
and media header/URL sanitization for Universal LAN Stream Caster.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

HW_ENCODER_CACHE: str | None = None
SAFE_MEDIA_HEADERS = {"referer", "origin", "user-agent", "accept", "accept-language"}
HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]+$")


def detect_hw_encoder() -> str:
    """Detect available hardware H.264 encoder across Linux, Raspberry Pi/ARM, macOS, and Windows."""
    global HW_ENCODER_CACHE
    if HW_ENCODER_CACHE is not None:
        return HW_ENCODER_CACHE
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        HW_ENCODER_CACHE = "libx264"
        return HW_ENCODER_CACHE
    try:
        out = subprocess.check_output(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        if sys.platform == "darwin":
            if "h264_videotoolbox" in out:
                HW_ENCODER_CACHE = "h264_videotoolbox"
            else:
                HW_ENCODER_CACHE = "libx264"
        elif sys.platform == "win32":
            if "h264_nvenc" in out:
                HW_ENCODER_CACHE = "h264_nvenc"
            elif "h264_amf" in out:
                HW_ENCODER_CACHE = "h264_amf"
            elif "h264_qsv" in out:
                HW_ENCODER_CACHE = "h264_qsv"
            else:
                HW_ENCODER_CACHE = "libx264"
        else:
            if "h264_nvenc" in out and Path("/dev/nvidia0").exists():
                HW_ENCODER_CACHE = "h264_nvenc"
            elif "h264_vaapi" in out and Path("/dev/dri/renderD128").exists():
                HW_ENCODER_CACHE = "h264_vaapi"
            elif "h264_qsv" in out and Path("/dev/dri/renderD128").exists():
                HW_ENCODER_CACHE = "h264_qsv"
            elif "h264_v4l2m2m" in out and Path("/dev/video11").exists():
                HW_ENCODER_CACHE = "h264_v4l2m2m"
            else:
                HW_ENCODER_CACHE = "libx264"
    except Exception:
        HW_ENCODER_CACHE = "libx264"
    return HW_ENCODER_CACHE



def sanitize_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    """Allowlist safe media headers and strip CR/LF to prevent header injection."""
    clean: dict[str, str] = {}
    if not isinstance(headers, dict):
        return clean
    for k, v in headers.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        k_clean = k.strip()
        if k_clean.lower() not in SAFE_MEDIA_HEADERS or not HEADER_NAME_RE.fullmatch(k_clean):
            continue
        v_clean = v.replace("\r", "").replace("\n", "").strip()
        if v_clean:
            clean[k_clean] = v_clean[:2048]
    return clean


def validate_http_url(url_str: str, label: str = "URL") -> str:
    url_str = url_str.strip()
    parsed = urllib.parse.urlparse(url_str)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Please enter a valid http:// or https:// {label}.")
    return url_str




def probe_media_codecs(input_path_or_url: str) -> tuple[str, str]:
    """Return (video_codec, audio_codec) via ffprobe, or ('', '') on failure."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return ("", "")
    try:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v", "error",
                "-show_entries", "stream=codec_type,codec_name",
                "-of", "json",
                "--",
                input_path_or_url,
            ],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if proc.returncode != 0:
            return ("", "")
        data = json.loads(proc.stdout)
        vcodec = ""
        acodec = ""
        for s in data.get("streams", []):
            if s.get("codec_type") == "video" and not vcodec:
                vcodec = (s.get("codec_name") or "").lower()
            elif s.get("codec_type") == "audio" and not acodec:
                acodec = (s.get("codec_name") or "").lower()
        return (vcodec, acodec)
    except Exception:
        return ("", "")


class HlsRemuxManager:
    """Manages an on-the-fly ffmpeg HLS remux/transcode job for Roku playback."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._job_id: str | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._dir: Path | None = None
        self._log_fh: Any = None
        self._mode: str = ""
        self._encoder: str = ""
        self._started_at: float = 0.0

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            return {
                "active": running,
                "job_id": self._job_id if running else None,
                "mode": self._mode if running else "",
                "encoder": self._encoder if running else "",
                "elapsed_s": int(time.time() - self._started_at) if running and self._started_at else 0,
            }

    def stop_current(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
            except Exception:
                pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None
        if self._dir is not None:
            shutil.rmtree(self._dir, ignore_errors=True)
            self._dir = None
        self._job_id = None

    def _read_recent_log(self, out_dir: Path) -> str:
        log_path = out_dir / "ffmpeg.log"
        try:
            return log_path.read_text(encoding="utf-8", errors="ignore")[-1000:].strip()
        except OSError:
            return ""

    def get_file(self, job_id: str, filename: str) -> Path | None:
        if "/" in filename or "\\" in filename or ".." in filename:
            return None
        if not (filename.endswith(".m3u8") or filename.endswith(".ts")):
            return None
        with self._lock:
            if job_id != self._job_id or self._dir is None:
                return None
            target = (self._dir / filename).resolve()
            if target.parent != self._dir.resolve() or not target.is_file():
                return None
            return target

    def start_job(
        self,
        video_input: str,
        audio_input: str | None = None,
        headers: dict[str, str] | None = None,
        is_local: bool = False,
        use_hw_encode: bool = False,
        burn_subtitle_path: Path | None = None,
    ) -> str:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("ffmpeg is not installed on this machine, so remuxing is unavailable.")

        if not is_local:
            video_input = validate_http_url(video_input, "video stream URL")
            if audio_input:
                audio_input = validate_http_url(audio_input, "audio stream URL")

        vcodec, acodec = ("", "")
        if is_local:
            vcodec, acodec = probe_media_codecs(video_input)

        needs_reencode = bool(burn_subtitle_path) or not (
            vcodec in {"h264", "avc1"} or (not is_local and not vcodec)
        )
        hw = detect_hw_encoder() if (use_hw_encode and needs_reencode and not burn_subtitle_path) else "libx264"

        pre_args: list[str] = []
        if not needs_reencode:
            v_args = ["-c:v", "copy"]
            used_encoder = "copy"
        elif hw == "h264_vaapi":
            pre_args = ["-vaapi_device", "/dev/dri/renderD128"]
            v_args = ["-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", "23"]
            used_encoder = "h264_vaapi"
        elif hw == "h264_nvenc":
            v_args = ["-c:v", "h264_nvenc", "-preset", "p4", "-pix_fmt", "yuv420p"]
            used_encoder = "h264_nvenc"
        elif hw == "h264_qsv":
            v_args = ["-c:v", "h264_qsv", "-preset", "veryfast", "-pix_fmt", "nv12"]
            used_encoder = "h264_qsv"
        elif hw == "h264_videotoolbox":
            v_args = ["-c:v", "h264_videotoolbox", "-b:v", "5000k", "-pix_fmt", "yuv420p"]
            used_encoder = "h264_videotoolbox"
        elif hw == "h264_amf":
            v_args = ["-c:v", "h264_amf", "-quality", "speed", "-pix_fmt", "yuv420p"]
            used_encoder = "h264_amf"
        elif hw == "h264_v4l2m2m":
            v_args = ["-c:v", "h264_v4l2m2m", "-b:v", "4000k", "-num_output_buffers", "32", "-num_capture_buffers", "16", "-pix_fmt", "yuv420p"]
            used_encoder = "h264_v4l2m2m"
        else:
            v_args = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"]
            used_encoder = "libx264"

        if acodec == "aac":
            a_args = ["-c:a", "copy"]
        else:
            a_args = ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]

        clean_headers = sanitize_headers(headers) if not is_local else {}
        header_lines = "".join(f"{k}: {v}\r\n" for k, v in clean_headers.items())

        with self._lock:
            self._stop_locked()
            job_id = uuid.uuid4().hex[:10]
            out_dir = Path(tempfile.mkdtemp(prefix=f"roku_hls_{job_id}_"))
            playlist = out_dir / "index.m3u8"
            seg_pattern = str(out_dir / "seg_%05d.ts")
            log_fh = (out_dir / "ffmpeg.log").open("wb")

            if burn_subtitle_path and burn_subtitle_path.is_file():
                sub_copy = out_dir / ("sub" + burn_subtitle_path.suffix.lower())
                shutil.copyfile(burn_subtitle_path, sub_copy)
                v_args = ["-vf", f"subtitles={sub_copy.name}"] + v_args

            cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "warning", "-y"] + pre_args
            if header_lines:
                cmd += ["-headers", header_lines]
            cmd += ["-i", video_input]

            if audio_input:
                if header_lines:
                    cmd += ["-headers", header_lines]
                cmd += ["-i", audio_input, "-map", "0:v:0", "-map", "1:a:0"]
            else:
                cmd += ["-map", "0:v:0?", "-map", "0:a:0?"]

            cmd += (
                v_args
                + a_args
                + [
                    "-f", "hls",
                    "-hls_time", "4",
                    "-hls_list_size", "0",
                    "-hls_flags", "independent_segments",
                    "-hls_segment_filename", seg_pattern,
                    str(playlist),
                ]
            )

            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=log_fh, cwd=str(out_dir))
            self._job_id = job_id
            self._proc = proc
            self._dir = out_dir
            self._log_fh = log_fh
            self._mode = "local_hls" if is_local else "web_hls"
            self._encoder = used_encoder
            self._started_at = time.time()

        # Wait until ffmpeg writes the playlist + first segment so TV can start cleanly
        deadline = time.monotonic() + 14.0
        while time.monotonic() < deadline:
            if playlist.is_file() and any(out_dir.glob("seg_*.ts")):
                return job_id
            if proc.poll() is not None:
                err = self._read_recent_log(out_dir)
                self.stop_current()
                # If hardware encoder failed, retry cleanly once with software libx264
                if use_hw_encode and used_encoder != "libx264":
                    return self.start_job(
                        video_input=video_input,
                        audio_input=audio_input,
                        headers=headers,
                        is_local=is_local,
                        use_hw_encode=False,
                        burn_subtitle_path=burn_subtitle_path,
                    )
                raise RuntimeError(f"ffmpeg failed to remux stream: {err or 'unknown error'}")
            time.sleep(0.25)

        if playlist.is_file():
            return job_id

        self.stop_current()
        raise RuntimeError("Timed out waiting for ffmpeg to prepare HLS stream.")

    def start_live_capture(self, use_hw_encode: bool = False) -> str:
        """Start an ffmpeg job reading WebM chunks from stdin and writing live HLS."""
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("ffmpeg is not installed, so live tab/screen casting is unavailable.")

        hw = detect_hw_encoder() if use_hw_encode else "libx264"
        pre_args: list[str] = []
        if hw == "h264_vaapi":
            pre_args = ["-vaapi_device", "/dev/dri/renderD128"]
            v_args = ["-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", "25", "-g", "48"]
            used_encoder = "h264_vaapi"
        elif hw == "h264_nvenc":
            v_args = ["-c:v", "h264_nvenc", "-preset", "p2", "-tune", "ll", "-pix_fmt", "yuv420p", "-g", "48"]
            used_encoder = "h264_nvenc"
        elif hw == "h264_videotoolbox":
            v_args = ["-c:v", "h264_videotoolbox", "-realtime", "1", "-b:v", "4500k", "-pix_fmt", "yuv420p", "-g", "48"]
            used_encoder = "h264_videotoolbox"
        elif hw == "h264_amf":
            v_args = ["-c:v", "h264_amf", "-quality", "speed", "-usage", "ultralowlatency", "-pix_fmt", "yuv420p", "-g", "48"]
            used_encoder = "h264_amf"
        elif hw == "h264_v4l2m2m":
            v_args = ["-c:v", "h264_v4l2m2m", "-b:v", "3500k", "-pix_fmt", "yuv420p", "-g", "48"]
            used_encoder = "h264_v4l2m2m"
        else:
            v_args = [
                "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                "-pix_fmt", "yuv420p", "-g", "48", "-keyint_min", "48",
            ]
            used_encoder = "libx264"

        with self._lock:
            self._stop_locked()
            job_id = uuid.uuid4().hex[:10]
            out_dir = Path(tempfile.mkdtemp(prefix=f"roku_live_{job_id}_"))
            playlist = out_dir / "index.m3u8"
            seg_pattern = str(out_dir / "seg_%05d.ts")
            log_fh = (out_dir / "ffmpeg.log").open("wb")

            cmd = (
                [ffmpeg_bin, "-hide_banner", "-loglevel", "warning", "-y"]
                + pre_args
                + ["-fflags", "+genpts", "-i", "pipe:0"]
                + v_args
                + [
                    "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "44100",
                    "-f", "hls",
                    "-hls_time", "2",
                    "-hls_list_size", "6",
                    "-hls_flags", "delete_segments+independent_segments",
                    "-hls_segment_filename", seg_pattern,
                    str(playlist),
                ]
            )
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=log_fh,
            )
            self._job_id = job_id
            self._proc = proc
            self._dir = out_dir
            self._log_fh = log_fh
            self._mode = "live_capture"
            self._encoder = used_encoder
            self._started_at = time.time()
            return job_id

    def write_capture_chunk(self, job_id: str, chunk: bytes) -> bool:
        """Feed a WebM chunk into the active live capture ffmpeg job. Returns True when HLS is ready."""
        with self._lock:
            if job_id != self._job_id or self._proc is None or self._proc.stdin is None or self._dir is None:
                raise RuntimeError("Live capture session is not active.")
            if self._proc.poll() is not None:
                err = self._read_recent_log(self._dir)
                raise RuntimeError(f"ffmpeg live capture stopped: {err or 'process exited'}")
            try:
                self._proc.stdin.write(chunk)
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise RuntimeError(f"Could not write video chunk to ffmpeg: {exc}") from exc
            playlist = self._dir / "index.m3u8"
            return playlist.is_file() and any(self._dir.glob("seg_*.ts"))


