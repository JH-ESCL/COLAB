"""WebM → MP4 변환의 핵심 로직 (GUI 없이 테스트 가능).

ffmpeg 는 imageio-ffmpeg 가 함께 설치/번들한 실행 파일을 쓴다.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

APP_NAME = "WebM → MP4 변환기"
APP_VERSION = "1.0.0"

# 화질 이름 → (x264 CRF, preset). CRF 가 낮을수록 화질↑ 용량↑
QUALITIES = {
    "보통 (작은 용량)": (26, "fast"),
    "높음 (추천)": (21, "medium"),
    "최고 (큰 용량)": (17, "medium"),
}
DEFAULT_QUALITY = "높음 (추천)"

VIDEO_EXTS = (".webm", ".mkv", ".mov", ".avi", ".flv", ".ogv", ".m4v", ".mp4", ".wmv", ".ts")

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


class ConvertError(Exception):
    pass


class Cancelled(Exception):
    pass


def find_ffmpeg() -> str:
    """번들된 ffmpeg 경로. 없으면 PATH 에서 찾는다."""
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - 어떤 이유든 PATH 로 대체
        exe = shutil.which("ffmpeg")
        if exe:
            return exe
    raise ConvertError("ffmpeg 를 찾을 수 없어요.")


# ---------------------------------------------------------------- 정보 읽기
@dataclass
class MediaInfo:
    duration: Optional[float] = None  # 초
    vcodec: Optional[str] = None
    pix_fmt: Optional[str] = None
    full_range: bool = False
    width: Optional[int] = None
    height: Optional[int] = None
    acodec: Optional[str] = None
    raw: str = field(default="", repr=False)

    @property
    def has_video(self) -> bool:
        return self.vcodec is not None

    @property
    def has_audio(self) -> bool:
        return self.acodec is not None


_DUR_RE = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")
_VIDEO_RE = re.compile(r"Stream #\d+:\d+.*?: Video: (\w+)(?:[^,]*)?,\s*([^\s,(]+)(\([^)]*\))?")
_SIZE_RE = re.compile(r",\s*(\d{2,5})x(\d{2,5})[\s,\[]")
_AUDIO_RE = re.compile(r"Stream #\d+:\d+.*?: Audio: (\w+)")


def parse_info(text: str) -> MediaInfo:
    """`ffmpeg -i 파일` 의 출력(stderr)에서 길이·코덱 정보를 뽑는다."""
    info = MediaInfo(raw=text)
    m = _DUR_RE.search(text)
    if m:
        h, mi, s = m.groups()
        info.duration = int(h) * 3600 + int(mi) * 60 + float(s)
    for line in text.splitlines():
        if info.vcodec is None:
            vm = _VIDEO_RE.search(line)
            if vm and "attached pic" not in line:
                info.vcodec = vm.group(1)
                info.pix_fmt = vm.group(2)
                extra = vm.group(3) or ""
                info.full_range = bool(re.search(r"\bpc\b", extra)) or info.pix_fmt.startswith("yuvj")
                sm = _SIZE_RE.search(line)
                if sm:
                    info.width, info.height = int(sm.group(1)), int(sm.group(2))
                continue
        if info.acodec is None:
            am = _AUDIO_RE.search(line)
            if am:
                info.acodec = am.group(1)
    return info


def probe(ffmpeg: str, src: str | os.PathLike) -> MediaInfo:
    p = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(src)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        creationflags=_NO_WINDOW,
    )
    text = p.stderr.decode("utf-8", "replace")
    info = parse_info(text)
    if not info.has_video and not info.has_audio:
        raise ConvertError("동영상 파일로 읽을 수 없어요.")
    return info


def measure_duration(ffmpeg: str, src: str | os.PathLike) -> Optional[float]:
    """길이 정보가 없는 파일(브라우저 녹화 WebM 등)은 한 번 훑어서 길이를 잰다."""
    p = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", str(src),
         "-map", "0", "-c", "copy", "-f", "null", "-", "-progress", "pipe:1", "-nostats"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=_NO_WINDOW,
    )
    last = None
    for line in p.stdout.decode("ascii", "replace").splitlines():
        sec = parse_progress(line)
        if sec is not None:
            last = sec
    return last or None


# ---------------------------------------------------------------- 명령 만들기
def can_copy_video(info: MediaInfo) -> bool:
    """이미 H.264(일반 색 형식)면 다시 인코딩하지 않고 그대로 옮긴다."""
    return info.vcodec == "h264" and info.pix_fmt in ("yuv420p", "yuvj420p") and not info.full_range


def can_copy_audio(info: MediaInfo) -> bool:
    return info.acodec == "aac"


def build_command(
    ffmpeg: str,
    src: str | os.PathLike,
    dst: str | os.PathLike,
    info: MediaInfo,
    quality: str = DEFAULT_QUALITY,
) -> list[str]:
    crf, preset = QUALITIES.get(quality, QUALITIES[DEFAULT_QUALITY])
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-i", str(src)]
    if info.has_video:
        cmd += ["-map", "0:v:0"]
    if info.has_audio:
        cmd += ["-map", "0:a:0"]
    if info.has_video:
        if can_copy_video(info):
            cmd += ["-c:v", "copy"]
        else:
            # 짝수 크기로 맞추고, 어디서나 재생되도록 일반(TV) 밝기 범위의 yuv420p 로
            vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2:out_range=tv,format=yuv420p"
            cmd += [
                "-vf", vf,
                "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
                "-profile:v", "high", "-color_range", "tv",
            ]
    if info.has_audio:
        if can_copy_audio(info):
            cmd += ["-c:a", "copy"]
        else:
            cmd += ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]
    cmd += ["-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(dst)]
    return cmd


def parse_progress(line: str) -> Optional[float]:
    """`-progress` 출력 한 줄에서 처리한 시간(초)을 돌려준다."""
    line = line.strip()
    for key in ("out_time_us=", "out_time_ms="):  # 둘 다 마이크로초 단위
        if line.startswith(key):
            v = line[len(key):]
            try:
                return max(0.0, int(v) / 1_000_000)
            except ValueError:
                return None
    if line.startswith("out_time="):
        m = re.match(r"out_time=(-?)(\d+):(\d{2}):(\d{2}(?:\.\d+)?)", line)
        if m and not m.group(1):
            return int(m.group(2)) * 3600 + int(m.group(3)) * 60 + float(m.group(4))
    return None


def output_path(src: str | os.PathLike, out_dir: str | os.PathLike | None = None) -> Path:
    """`이름.mp4`, 이미 있으면 `이름 (1).mp4`, `이름 (2).mp4` …"""
    src = Path(src)
    folder = Path(out_dir) if out_dir else src.parent
    cand = folder / (src.stem + ".mp4")
    n = 1
    while cand.exists() or cand.resolve() == src.resolve():
        cand = folder / f"{src.stem} ({n}).mp4"
        n += 1
    return cand


def format_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def format_time(sec: Optional[float]) -> str:
    if sec is None:
        return "-"
    sec = int(round(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ---------------------------------------------------------------- 변환 실행
class Job:
    """파일 하나의 변환. 다른 스레드에서 cancel() 로 멈출 수 있다."""

    def __init__(self, ffmpeg: str, src, dst, quality: str = DEFAULT_QUALITY):
        self.ffmpeg = ffmpeg
        self.src = Path(src)
        self.dst = Path(dst)
        self.quality = quality
        self._proc: Optional[subprocess.Popen] = None
        self._cancel = threading.Event()
        self.copied_video = False

    def cancel(self):
        self._cancel.set()
        p = self._proc
        if p and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass

    def run(self, on_progress: Callable[[float], None] = lambda f: None) -> Path:
        info = probe(self.ffmpeg, self.src)
        if self._cancel.is_set():
            raise Cancelled()
        if not info.duration:
            info.duration = measure_duration(self.ffmpeg, self.src)
            if self._cancel.is_set():
                raise Cancelled()
        self.copied_video = info.has_video and can_copy_video(info)
        cmd = build_command(self.ffmpeg, self.src, self.dst, info, self.quality)
        self.dst.parent.mkdir(parents=True, exist_ok=True)
        err_lines: list[str] = []
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            creationflags=_NO_WINDOW,
        )
        t = threading.Thread(target=lambda: err_lines.extend(
            self._proc.stderr.read().decode("utf-8", "replace").splitlines()), daemon=True)
        t.start()
        try:
            for raw in self._proc.stdout:
                if self._cancel.is_set():
                    break
                sec = parse_progress(raw.decode("ascii", "replace"))
                if sec is not None and info.duration:
                    on_progress(min(sec / info.duration, 0.999))
            code = self._proc.wait()
            t.join(5)
        except BaseException:
            self.cancel()
            raise
        finally:
            if self._cancel.is_set() or self._proc.returncode not in (0, None):
                self._remove_partial()
        if self._cancel.is_set():
            raise Cancelled()
        if code != 0:
            msg = next((ln for ln in reversed(err_lines) if ln.strip()), f"ffmpeg 종료 코드 {code}")
            raise ConvertError(msg.strip())
        if not self.dst.exists() or self.dst.stat().st_size == 0:
            raise ConvertError("결과 파일이 만들어지지 않았어요.")
        on_progress(1.0)
        return self.dst

    def _remove_partial(self):
        try:
            if self._proc and self._proc.poll() is None:
                self._proc.wait(5)
            self.dst.unlink(missing_ok=True)
        except OSError:
            pass
