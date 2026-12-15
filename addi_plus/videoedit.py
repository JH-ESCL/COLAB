"""동영상 편집 앱의 서버 쪽: 미디어 등록·미리보기 변환·썸네일·MP4(등) 내보내기.

화면(builtin_apps/videoedit.html)은 타임라인을 JSON(project)으로 보내고, 여기서 ffmpeg 한 번으로 렌더링한다.
ffmpeg은 imageio-ffmpeg 패키지에 들어 있는 실행 파일을 쓴다(exe에 함께 묶임). 없으면 PATH의 ffmpeg.

project = {
  "width": 1280, "height": 720, "fps": 30, "format": "mp4", "quality": "high"|"medium"|"low", "bg": "#000000",
  "clips": [ {"media": "<id>" | "color:#112233", "in": 0, "out": 5, "speed": 1, "volume": 1, "muted": false,
              "fade_in": 0, "fade_out": 0, "fit": "contain"|"cover"} ],
  "audio": [ {"media": "<id>", "start": 0, "in": 0, "out": 30, "volume": 0.6, "fade_in": 0, "fade_out": 2} ],
}
overlays = [ {"b64": "<화면 크기 투명 PNG>", "start": 1, "end": 4} ]   # 글자(자막·제목)는 화면에서 그린 그림으로 받는다
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".mts",
             ".m2ts", ".3gp", ".ogv"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wma", ".amr", ".aiff", ".aif"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic"}
BROWSER_VIDEO = {".mp4", ".m4v", ".webm", ".ogv", ".mov"}       # 미리보기에서 그대로 재생될 가능성이 큰 것
BROWSER_AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus"}
BROWSER_IMAGE = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}

FORMATS = {      # 내보내기 형식: 확장자, ffmpeg -f, 설명
    "mp4": (".mp4", "mp4", "MP4 (H.264 + AAC)"),
    "webm": (".webm", "webm", "WebM (VP9 + Opus)"),
    "gif": (".gif", "gif", "GIF 움짤 (소리 없음)"),
    "mp3": (".mp3", "mp3", "MP3 (소리만)"),
}
QUALITY = {"high": (18, "medium", "192k", 28), "medium": (23, "fast", "160k", 33), "low": (28, "veryfast", "128k", 38)}
MAX_UPLOAD = 8 * 1024 ** 3
MAX_UPLOAD_DIR = 20 * 1024 ** 3     # 끌어다 놓은 사본 전체(앱이 디스크를 가득 채우지 못하게)
MAX_OVERLAYS = 60


class VideoError(ValueError):
    pass


# ---------------------------------------------------------------- ffmpeg
_FFMPEG: list = []


def ffmpeg_exe() -> str:
    """imageio-ffmpeg에 들어 있는 ffmpeg → ADDi+ 데이터 폴더의 ffmpeg.exe → PATH 순서. 없으면 ""."""
    if _FFMPEG:
        return _FFMPEG[0]
    found = ""
    try:
        import imageio_ffmpeg
        found = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 — 패키지가 없거나 바이너리가 빠진 경우
        found = ""
    if not found:
        home = os.environ.get("ADDI_HOME") or ""
        cand = Path(home) / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg") if home else None
        found = str(cand) if cand and cand.is_file() else (shutil.which("ffmpeg") or "")
    if found:
        _FFMPEG.append(found)
    return found


def ffmpeg_version(exe: str) -> str:
    try:
        r = subprocess.run([exe, "-hide_banner", "-version"], capture_output=True, text=True, timeout=20,
                           creationflags=_NO_WINDOW, encoding="utf-8", errors="replace")
        m = re.search(r"ffmpeg version (\S+)", r.stdout)
        return m.group(1) if m else "?"
    except (OSError, subprocess.SubprocessError):
        return ""


def _run(args: list, timeout: float = 60, binary: bool = False):
    return subprocess.run(args, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW,
                          **({} if binary else {"text": True, "encoding": "utf-8", "errors": "replace"}))


def kind_of(path: str) -> str:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    return "video"


def parse_probe(text: str, path: str) -> dict:
    """`ffmpeg -i 파일`의 안내 글에서 길이·크기·fps·소리 유무를 읽는다(ffprobe 없이)."""
    info = {"duration": 0.0, "width": 0, "height": 0, "fps": 0.0, "has_audio": False, "has_video": False,
            "vcodec": "", "acodec": ""}
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if m:
        info["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    for line in text.splitlines():
        if "Stream #" not in line:
            continue
        if ": Video:" in line and "attached pic" not in line and not info["has_video"]:
            info["has_video"] = True
            mc = re.search(r"Video:\s*([\w\-]+)", line)
            info["vcodec"] = mc.group(1) if mc else ""
            ms = re.search(r",\s*(\d{2,5})x(\d{2,5})[\s,\[]", line + " ")
            if ms:
                info["width"], info["height"] = int(ms.group(1)), int(ms.group(2))
            mf = re.search(r"([\d.]+)\s*fps", line) or re.search(r"([\d.]+)\s*tbr", line)
            if mf:
                try:
                    info["fps"] = round(float(mf.group(1)), 3)
                except ValueError:
                    pass
        elif ": Audio:" in line and not info["has_audio"]:
            info["has_audio"] = True
            mc = re.search(r"Audio:\s*([\w\-]+)", line)
            info["acodec"] = mc.group(1) if mc else ""
    rot = re.search(r"rotation of (-?\d+(?:\.\d+)?) degrees", text) or re.search(r"rotate\s*:\s*(-?\d+)", text)
    if rot and abs(round(float(rot.group(1)))) % 180 == 90:      # 세로로 찍은 휴대폰 영상: ffmpeg이 돌려서 읽는다
        info["width"], info["height"] = info["height"], info["width"]
    kind = kind_of(path)
    if kind == "video" and not info["has_video"] and info["has_audio"]:
        kind = "audio"
    info["kind"] = kind
    return info


def probe(path: str) -> dict:
    exe = ffmpeg_exe()
    if not exe:
        raise VideoError("ffmpeg을 찾을 수 없습니다.")
    try:
        r = _run([exe, "-hide_banner", "-i", path], timeout=60)
    except subprocess.TimeoutExpired as e:
        raise VideoError("파일 정보를 읽는 데 너무 오래 걸립니다.") from e
    err = r.stderr or ""
    if "Invalid data found" in err or ("Stream #" not in err):
        raise VideoError(f"동영상·소리·그림 파일로 읽을 수 없습니다: {Path(path).name}")
    info = parse_probe(err, path)
    if info["kind"] == "image":
        info["duration"] = 0.0
    elif info["duration"] <= 0:
        raise VideoError(f"길이를 알 수 없는 파일입니다: {Path(path).name}")
    return info


# ---------------------------------------------------------------- 렌더링 명령
def _num(v, default: float, lo: float, hi: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if x != x:      # NaN
        return default
    return max(lo, min(hi, x))


def _even(v, default: int, lo: int = 16, hi: int = 4096) -> int:
    x = int(_num(v, default, lo, hi))
    return x - (x % 2)


def _color(v, default: str = "000000") -> str:
    s = str(v or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{3}", s):
        s = "".join(c * 2 for c in s)
    return s.lower() if re.fullmatch(r"[0-9a-fA-F]{6}", s) else default


def _f(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") or "0"


def _atempo(speed: float) -> list[str]:
    out, s = [], speed
    while s > 2.0:
        out.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        out.append("atempo=0.5")
        s /= 0.5
    if abs(s - 1.0) > 1e-6:
        out.append(f"atempo={_f(s)}")
    return out


def normalize_project(project: dict, media: dict) -> dict:
    """화면에서 온 값을 범위 안으로 정리하고, 각 조각의 실제 길이(dur)를 계산한다."""
    p = {"width": _even(project.get("width"), 1280), "height": _even(project.get("height"), 720),
         "fps": _num(project.get("fps"), 30, 1, 60), "bg": _color(project.get("bg")),
         "format": project.get("format") if project.get("format") in FORMATS else "mp4",
         "quality": project.get("quality") if project.get("quality") in QUALITY else "high",
         "clips": [], "audio": []}
    for c in project.get("clips") or []:
        mid = str(c.get("media") or "")
        speed = _num(c.get("speed"), 1, 0.25, 4)
        if mid.startswith("color:"):
            m = {"kind": "color", "duration": 0, "has_audio": False}
        else:
            m = media.get(mid)
            if not m:
                raise VideoError("타임라인에 지워진 파일이 있습니다. 그 조각을 빼고 다시 내보내세요.")
            if m["kind"] == "audio":
                continue
        if m["kind"] in ("image", "color"):
            t_in, t_out, speed = 0.0, _num(c.get("out"), 3, 0.1, 3600), 1.0
        else:
            t_in = _num(c.get("in"), 0, 0, m["duration"])
            t_out = _num(c.get("out"), m["duration"], 0, m["duration"])
        if t_out - t_in < 0.05:
            continue
        dur = (t_out - t_in) / speed
        p["clips"].append({"media": mid, "kind": m["kind"], "path": m.get("path", ""), "in": t_in, "out": t_out,
                           "speed": speed, "dur": dur, "volume": _num(c.get("volume"), 1, 0, 4),
                           "muted": bool(c.get("muted")), "has_audio": bool(m.get("has_audio")),
                           "fade_in": _num(c.get("fade_in"), 0, 0, dur / 2), "fade_out": _num(c.get("fade_out"), 0, 0, dur / 2),
                           "fit": "cover" if c.get("fit") == "cover" else "contain",
                           "color": _color(mid[6:]) if mid.startswith("color:") else ""})
    for a in project.get("audio") or []:
        m = media.get(str(a.get("media") or ""))
        if not m or not m.get("has_audio"):
            continue
        t_in = _num(a.get("in"), 0, 0, m["duration"])
        t_out = _num(a.get("out"), m["duration"], 0, m["duration"])
        if t_out - t_in < 0.05:
            continue
        dur = t_out - t_in
        p["audio"].append({"path": m["path"], "start": _num(a.get("start"), 0, 0, 36000), "in": t_in, "out": t_out,
                           "dur": dur, "volume": _num(a.get("volume"), 1, 0, 4),
                           "fade_in": _num(a.get("fade_in"), 0, 0, dur / 2), "fade_out": _num(a.get("fade_out"), 0, 0, dur / 2)})
    return p


def build_args(p: dict, overlays: list[dict], out_path: str, exe: str = "ffmpeg") -> tuple[list[str], float]:
    """정리된 project → ffmpeg 인자 목록과 전체 길이(초). overlays = [{path, start, end}]."""
    if not p["clips"]:
        raise VideoError("타임라인이 비어 있습니다. 동영상이나 그림을 타임라인에 넣으세요.")
    W, H, fps, bg = p["width"], p["height"], p["fps"], p["bg"]
    total = sum(c["dur"] for c in p["clips"])
    args = [exe, "-hide_banner", "-y", "-nostdin"]
    chains, idx = [], 0
    for n, c in enumerate(p["clips"]):
        dur = c["dur"]
        if c["kind"] == "color":
            args += ["-f", "lavfi", "-t", _f(dur), "-i", f"color=c=0x{c['color']}:s={W}x{H}:r={_f(fps)}"]
        elif c["kind"] == "image":
            args += ["-loop", "1", "-framerate", _f(fps), "-t", _f(dur), "-i", c["path"]]
        else:
            args += ["-ss", _f(c["in"]), "-t", _f(c["out"] - c["in"]), "-i", c["path"]]
        if c["fit"] == "cover":
            fit = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
        else:
            fit = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0x{bg}"
        v = [f"setpts=(PTS-STARTPTS)/{_f(c['speed'])}", f"fps={_f(fps)}", fit, "setsar=1", "format=yuv420p",
             f"tpad=stop_mode=clone:stop_duration={_f(dur)}", f"trim=duration={_f(dur)}", "setpts=PTS-STARTPTS"]
        if c["fade_in"] > 0:
            v.append(f"fade=t=in:st=0:d={_f(c['fade_in'])}")
        if c["fade_out"] > 0:
            v.append(f"fade=t=out:st={_f(dur - c['fade_out'])}:d={_f(c['fade_out'])}")
        chains.append(f"[{idx}:v]" + ",".join(v) + f"[v{n}]")
        stereo = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
        if c["kind"] == "video" and c["has_audio"] and not c["muted"] and c["volume"] > 0:
            a = ["asetpts=PTS-STARTPTS"] + _atempo(c["speed"]) + [f"volume={_f(c['volume'])}", stereo, "apad",
                                                                  f"atrim=duration={_f(dur)}", "asetpts=PTS-STARTPTS"]
            if c["fade_in"] > 0:
                a.append(f"afade=t=in:st=0:d={_f(c['fade_in'])}")
            if c["fade_out"] > 0:
                a.append(f"afade=t=out:st={_f(dur - c['fade_out'])}:d={_f(c['fade_out'])}")
            chains.append(f"[{idx}:a]" + ",".join(a) + f"[a{n}]")
        else:
            chains.append(f"aevalsrc=0:c=stereo:s=48000:d={_f(dur)},aformat=sample_fmts=fltp:channel_layouts=stereo[a{n}]")
        idx += 1
    pairs = "".join(f"[v{n}][a{n}]" for n in range(len(p["clips"])))
    chains.append(f"{pairs}concat=n={len(p['clips'])}:v=1:a=1[vc][ac]")
    vlabel = "vc"
    for k, o in enumerate(overlays):
        args += ["-loop", "1", "-framerate", _f(fps), "-t", _f(total), "-i", o["path"]]
        s, e = _num(o.get("start"), 0, 0, total), _num(o.get("end"), total, 0, total)
        chains.append(f"[{vlabel}][{idx}:v]overlay=0:0:eof_action=pass:enable='between(t,{_f(s)},{_f(e)})'[vo{k}]")
        vlabel, idx = f"vo{k}", idx + 1
    alabel = "ac"
    mus = []
    for j, a in enumerate(p["audio"]):
        if a["start"] >= total:
            continue
        args += ["-ss", _f(a["in"]), "-t", _f(a["dur"]), "-i", a["path"]]
        f = ["asetpts=PTS-STARTPTS", "aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo",
             f"volume={_f(a['volume'])}"]
        if a["fade_in"] > 0:
            f.append(f"afade=t=in:st=0:d={_f(a['fade_in'])}")
        if a["fade_out"] > 0:
            f.append(f"afade=t=out:st={_f(a['dur'] - a['fade_out'])}:d={_f(a['fade_out'])}")
        ms = int(round(a["start"] * 1000))
        if ms > 0:
            f.append(f"adelay={ms}:all=1")
        chains.append(f"[{idx}:a]" + ",".join(f) + f"[m{j}]")
        mus.append(f"[m{j}]")
        idx += 1
    if mus:
        chains.append(f"[ac]{''.join(mus)}amix=inputs={len(mus) + 1}:duration=first:dropout_transition=0:normalize=0[am]")
        alabel = "am"
    fmt = p["format"]
    crf, preset, abr, vp9 = QUALITY[p["quality"]]
    if fmt == "gif":
        gw = min(W, 640)
        chains.append(f"[{vlabel}]fps={_f(min(fps, 15))},scale={gw}:-2:flags=lanczos,split[g1][g2];"
                      f"[g1]palettegen=stats_mode=diff[pal];[g2][pal]paletteuse=dither=bayer:bayer_scale=4[gif]")
        chains.append(f"[{alabel}]anullsink")          # GIF에는 소리가 없다
        maps = ["-map", "[gif]"]
        codec = ["-loop", "0"]
    elif fmt == "mp3":
        chains.append(f"[{vlabel}]nullsink")             # 소리만
        maps = ["-map", f"[{alabel}]"]
        codec = ["-c:a", "libmp3lame", "-b:a", abr]
    elif fmt == "webm":
        chains.append(f"[{vlabel}]format=yuv420p[vout]")
        maps = ["-map", "[vout]", "-map", f"[{alabel}]"]
        codec = ["-c:v", "libvpx-vp9", "-crf", str(vp9), "-b:v", "0", "-row-mt", "1", "-deadline", "good",
                 "-cpu-used", "4", "-c:a", "libopus", "-b:a", "128k"]
    else:
        chains.append(f"[{vlabel}]format=yuv420p[vout]")
        maps = ["-map", "[vout]", "-map", f"[{alabel}]"]
        codec = ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p", "-profile:v", "high",
                 "-c:a", "aac", "-b:a", abr, "-movflags", "+faststart"]
    args += ["-filter_complex", ";".join(chains)] + maps + codec
    args += ["-t", _f(total), "-progress", "pipe:1", "-nostats", "-f", FORMATS[fmt][1], out_path]
    return args, total


# ---------------------------------------------------------------- 편집기 (미디어 목록·작업)
class VideoEditor:
    def __init__(self, home: Path):
        self.dir = home / "video"
        self.key = secrets.token_urlsafe(12)       # 미리보기 <video src>용 주소 열쇠(앱은 토큰을 모름)
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.uploads: dict[str, dict] = {}
        self.outputs: set[str] = set()
        self._thumbs: dict[tuple, bytes] = {}
        self._media: dict[str, dict] | None = None

    # 미디어 목록 ---------------------------------------------------
    @property
    def media(self) -> dict[str, dict]:
        if self._media is None:
            try:
                self._media = json.loads((self.dir / "media.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._media = {}
            for m in self._media.values():
                if m.get("proxy") == "working":
                    m["proxy"] = ""
        return self._media

    def _save(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "media.json.tmp"
        tmp.write_text(json.dumps(self.media, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.dir / "media.json")

    def public(self, m: dict) -> dict:
        d = {k: m.get(k) for k in ("id", "name", "kind", "duration", "width", "height", "fps", "has_audio",
                                   "has_video", "vcodec", "acodec", "proxy", "path", "size")}
        d["missing"] = not Path(m["path"]).is_file()
        d["playable"] = self.playable(m)
        return d

    def list(self) -> list[dict]:
        return [self.public(m) for m in sorted(self.media.values(), key=lambda m: m.get("added", 0))]

    def status(self) -> dict:
        exe = ffmpeg_exe()
        return {"ffmpeg": bool(exe), "ffmpeg_version": ffmpeg_version(exe) if exe else "",
                "media_base": f"/vmedia/{self.key}/", "media": self.list(),
                "formats": [{"id": k, "ext": v[0], "label": v[2]} for k, v in FORMATS.items()]}

    @staticmethod
    def playable(m: dict) -> bool:
        ext = Path(m["path"]).suffix.lower()
        if m["kind"] == "image":
            return ext in BROWSER_IMAGE
        if m["kind"] == "audio":
            return ext in BROWSER_AUDIO
        return ext in BROWSER_VIDEO and m.get("vcodec", "") in ("h264", "vp8", "vp9", "av1", "mpeg4", "")

    def add(self, path: str, name: str = "") -> dict:
        p = Path(str(path).strip().strip('"'))
        if not p.is_file():
            raise VideoError(f"파일을 찾을 수 없습니다: {path}")
        p = p.resolve()
        with self.lock:
            for m in self.media.values():
                if m["path"] == str(p):
                    return self.public(m)
        info = probe(str(p))
        m = {"id": uuid.uuid4().hex[:12], "name": name or p.name, "path": str(p), "size": p.stat().st_size,
             "added": time.time(), "proxy": "", **info}
        with self.lock:
            self.media[m["id"]] = m
            self._save()
        return self.public(m)

    def remove(self, mid: str):
        with self.lock:
            m = self.media.pop(mid, None)
            self._save()
        if m:
            for f in (self.dir / "proxy").glob(mid + ".*"):
                try:
                    f.unlink()
                except OSError:
                    pass
            up = self.dir / "uploads"
            if Path(m["path"]).parent == up:      # 끌어다 놓아 올린 사본은 지운다(원본 파일은 그대로)
                try:
                    Path(m["path"]).unlink()
                except OSError:
                    pass

    def get(self, mid: str) -> dict:
        m = self.media.get(mid)
        if not m:
            raise VideoError("없는 파일입니다.")
        return m

    # 끌어다 놓기로 올리기 ----------------------------------------------
    def upload(self, b: dict) -> dict:
        op = b.get("op")
        if op == "start":
            used = sum(f.stat().st_size for f in (self.dir / "uploads").glob("*") if f.is_file()) \
                if (self.dir / "uploads").is_dir() else 0
            if used > MAX_UPLOAD_DIR:
                raise VideoError("끌어다 놓은 파일이 너무 많습니다(전체 20GB). 목록에서 안 쓰는 파일을 빼세요.")
            name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", Path(str(b.get("name") or "video.mp4")).name).strip(" .")
            uid = uuid.uuid4().hex[:12]
            d = self.dir / "uploads"
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{uid}_{name or 'video.mp4'}"
            path.write_bytes(b"")
            self.uploads[uid] = {"path": path, "size": 0, "name": name or "video.mp4"}
            return {"id": uid}
        u = self.uploads.get(str(b.get("id") or ""))
        if not u:
            raise VideoError("올리기가 끊겼습니다. 다시 시도하세요.")
        if op == "chunk":
            data = base64.b64decode(b.get("b64") or "")
            if int(b.get("offset") or 0) != u["size"]:
                raise VideoError("올리는 순서가 어긋났습니다.")
            if u["size"] + len(data) > MAX_UPLOAD:
                raise VideoError("파일이 너무 큽니다(최대 8GB).")
            with open(u["path"], "ab") as f:
                f.write(data)
            u["size"] += len(data)
            return {"size": u["size"]}
        if op == "finish":
            self.uploads.pop(str(b["id"]), None)
            try:
                return self.add(str(u["path"]), u["name"])
            except VideoError:
                Path(u["path"]).unlink(missing_ok=True)
                raise
        if op == "cancel":
            self.uploads.pop(str(b["id"]), None)
            Path(u["path"]).unlink(missing_ok=True)
            return {"ok": True}
        raise VideoError("알 수 없는 요청")

    # 미리보기용 변환(브라우저가 못 여는 형식) ------------------------------
    def proxy_path(self, m: dict) -> Path:
        ext = {"image": ".png", "audio": ".m4a"}.get(m["kind"], ".mp4")
        return self.dir / "proxy" / (m["id"] + ext)

    def make_proxy(self, mid: str) -> dict:
        m = self.get(mid)
        if m.get("proxy") in ("working", "ready") and (m["proxy"] == "working" or self.proxy_path(m).is_file()):
            return self.public(m)
        m["proxy"] = "working"
        threading.Thread(target=self._proxy_job, args=(m,), daemon=True).start()
        return self.public(m)

    def _proxy_job(self, m: dict):
        out = self.proxy_path(m)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.stem + ".part" + out.suffix)
        exe = ffmpeg_exe()
        if m["kind"] == "image":
            args = [exe, "-hide_banner", "-y", "-i", m["path"], "-frames:v", "1", "-vf", "scale='min(1920,iw)':-2", str(tmp)]
        elif m["kind"] == "audio":
            args = [exe, "-hide_banner", "-y", "-i", m["path"], "-vn", "-c:a", "aac", "-b:a", "160k", str(tmp)]
        else:
            args = [exe, "-hide_banner", "-y", "-i", m["path"], "-vf", "scale='min(960,iw)':-2,format=yuv420p",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-g", "15",
                    "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(tmp)]
        try:
            r = _run(args, timeout=3600)
            ok = r.returncode == 0 and tmp.is_file()
            if ok:
                os.replace(tmp, out)
        except (OSError, subprocess.SubprocessError):
            ok = False
        with self.lock:
            m["proxy"] = "ready" if ok else "error"
            self._save()

    def file_for(self, mid: str, proxy: bool) -> Path | None:
        m = self.media.get(mid)
        if not m:
            return None
        if proxy:
            p = self.proxy_path(m)
            return p if p.is_file() else None
        p = Path(m["path"])
        return p if p.is_file() else None

    def thumb(self, mid: str, t: float, w: int = 160) -> bytes | None:
        m = self.media.get(mid)
        if not m or m["kind"] == "audio" or not Path(m["path"]).is_file():
            return None
        w = max(32, min(640, int(w)))
        t = 0.0 if m["kind"] == "image" else max(0.0, min(float(t), max(0.0, m["duration"] - 0.05)))
        key = (mid, round(t, 1), w)
        if key in self._thumbs:
            return self._thumbs[key]
        args = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error"]
        if m["kind"] != "image":
            args += ["-ss", _f(t)]
        args += ["-i", m["path"], "-frames:v", "1", "-vf", f"scale={w}:-2", "-q:v", "5", "-f", "image2", "-c:v", "mjpeg", "pipe:1"]
        try:
            r = _run(args, timeout=30, binary=True)
        except (OSError, subprocess.SubprocessError):
            return None
        if r.returncode != 0 or not r.stdout:
            return None
        if len(self._thumbs) > 400:
            self._thumbs.clear()
        self._thumbs[key] = r.stdout
        return r.stdout

    def wave(self, mid: str, color: str = "8b80ff") -> bytes | None:
        """소리 파형 그림(배경 음악 트랙에 표시)."""
        m = self.media.get(mid)
        if not m or not m.get("has_audio") or not Path(m["path"]).is_file():
            return None
        key = (mid, "wave", color)
        if key in self._thumbs:
            return self._thumbs[key]
        args = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", m["path"], "-filter_complex",
                f"aformat=channel_layouts=mono,showwavespic=s=1200x80:colors=0x{_color(color, '8b80ff')}",
                "-frames:v", "1", "-f", "image2", "-c:v", "png", "pipe:1"]
        try:
            r = _run(args, timeout=120, binary=True)
        except (OSError, subprocess.SubprocessError):
            return None
        if r.returncode != 0 or not r.stdout:
            return None
        self._thumbs[key] = r.stdout
        return r.stdout

    # 내보내기 -------------------------------------------------------
    def default_name(self, fmt: str, name: str = "") -> str:
        base = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", str(name or "")).strip(" .") or time.strftime("동영상_%Y%m%d_%H%M")
        return Path(base).stem + FORMATS[fmt][0]

    def validate(self, project: dict):
        """저장 위치를 묻기 전에 내보낼 수 있는지 확인한다."""
        if not ffmpeg_exe():
            raise VideoError("ffmpeg을 찾을 수 없어 내보낼 수 없습니다.")
        if not normalize_project(project, self.media)["clips"]:
            raise VideoError("타임라인이 비어 있습니다. 동영상이나 그림을 타임라인에 넣으세요.")

    def start_render(self, project: dict, overlays: list, out_path: str) -> dict:
        exe = ffmpeg_exe()
        if not exe:
            raise VideoError("ffmpeg을 찾을 수 없어 내보낼 수 없습니다.")
        p = normalize_project(project, self.media)
        for c in p["clips"] + p["audio"]:
            if c.get("path") and not Path(c["path"]).is_file():
                raise VideoError(f"원본 파일이 없습니다: {Path(c['path']).name}")
        out = Path(out_path)
        ext = FORMATS[p["format"]][0]
        if out.suffix.lower() != ext:
            out = out.with_name(out.name + ext) if not out.suffix else out.with_suffix(ext)
        job = uuid.uuid4().hex[:12]
        work = Path(tempfile.mkdtemp(prefix="addi_video_"))
        ov = []
        for k, o in enumerate((overlays or [])[:MAX_OVERLAYS]):
            data = base64.b64decode(str(o.get("b64") or "").split(",")[-1] or "")
            if not data.startswith(b"\x89PNG"):
                continue
            f = work / f"ov{k}.png"
            f.write_bytes(data)
            ov.append({"path": str(f), "start": o.get("start"), "end": o.get("end")})
        tmp = out.with_name(out.stem + ".addi-part" + ext)
        args, total = build_args(p, ov, str(tmp), exe)
        st = {"id": job, "state": "running", "progress": 0.0, "path": str(out), "error": "", "total": total,
              "started": time.time(), "format": p["format"], "proc": None, "cancel": False}
        self.jobs[job] = st
        threading.Thread(target=self._render_job, args=(st, args, tmp, out, work), daemon=True).start()
        return self.job_public(job)

    def _render_job(self, st: dict, args: list, tmp: Path, out: Path, work: Path):
        log: list[str] = []
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
            st["proc"] = proc

            def read_err():
                for raw in proc.stderr:
                    log.append(raw.decode("utf-8", "replace").rstrip())
                    del log[:-40]
            threading.Thread(target=read_err, daemon=True).start()
            for raw in proc.stdout:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                    try:
                        sec = int(line.split("=", 1)[1]) / 1_000_000
                        st["progress"] = max(st["progress"], min(0.99, sec / st["total"])) if st["total"] else 0
                    except ValueError:
                        pass
            proc.wait()
            if st["cancel"]:
                st["state"] = "cancelled"
            elif proc.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                os.replace(tmp, out)
                st.update(state="done", progress=1.0, size=out.stat().st_size)
                self.outputs.add(str(out))
            else:
                tail = [x for x in log if x and not x.startswith("  ")][-6:]
                st.update(state="error", error="ffmpeg 오류: " + (" / ".join(tail) or f"코드 {proc.returncode}"))
        except Exception as e:  # noqa: BLE001
            st.update(state="error", error=str(e))
        finally:
            st["proc"] = None
            st["elapsed"] = round(time.time() - st["started"], 1)
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
            shutil.rmtree(work, ignore_errors=True)

    def cancel(self, job: str):
        st = self.jobs.get(job)
        if st and st["state"] == "running":
            st["cancel"] = True
            proc = st.get("proc")
            if proc:
                try:
                    proc.terminate()
                except OSError:
                    pass

    def job_public(self, job: str) -> dict:
        st = self.jobs.get(job)
        if not st:
            raise VideoError("없는 작업입니다.")
        return {k: v for k, v in st.items() if k not in ("proc",)}
