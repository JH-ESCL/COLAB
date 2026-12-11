"""파일 형식별 텍스트 추출과 DRM(파수 등) 판별.

원칙: DRM이 걸린 파일은 내용을 읽으려 하지 않는다. 형식에 맞게 열리지 않거나
추출한 글자가 해석 불가능한(깨진) 문자들이면 'drm'으로 분류하고, 제목과 사용자 메모만 쓴다.
"""
from __future__ import annotations

import io
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

# 상태 값
OK = "ok"            # 텍스트 추출 성공
DRM = "drm"          # DRM/암호화/해석 불가 → 제목 + 메모만
IMAGE = "image"      # 이미지 → (비전 모델 설명) + 메모
VIDEO = "video"      # 동영상 → 메모 (+ 프레임 설명)
EMPTY = "empty"      # 열리지만 글자가 없음(스캔 PDF 등) → 메모
UNSUPPORTED = "unsupported"

TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".log", ".json", ".xml", ".html", ".htm", ".srt", ".vtt", ".ini", ".yaml", ".yml"}
ZIP_EXT = {".docx", ".pptx", ".xlsx", ".hwpx"}
OLE_EXT = {".hwp", ".doc", ".xls", ".ppt"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv", ".wmv", ".m4v", ".webm", ".mpg", ".mpeg"}
SUPPORTED_EXT = TEXT_EXT | ZIP_EXT | OLE_EXT | IMAGE_EXT | VIDEO_EXT | {".pdf"}

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
IMAGE_MAGIC = [b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"RIFF", b"II*\x00", b"MM\x00*"]

KIND_LABEL = {
    ".pdf": "PDF", ".docx": "Word", ".doc": "Word(구버전)", ".pptx": "PowerPoint", ".ppt": "PowerPoint(구버전)",
    ".xlsx": "Excel", ".xls": "Excel(구버전)", ".hwp": "한글", ".hwpx": "한글",
}


@dataclass
class LoadResult:
    status: str
    segments: list[tuple[str, str]] = field(default_factory=list)  # (위치, 텍스트)
    reason: str = ""


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in TEXT_EXT:
        return "text"
    if ext in {".hwp", ".hwpx"}:
        return "hwp"
    if ext == ".pdf":
        return "pdf"
    if ext in {".xlsx", ".xls", ".csv", ".tsv"}:
        return "sheet"
    if ext in {".pptx", ".ppt"}:
        return "slide"
    if ext in {".docx", ".doc"}:
        return "doc"
    return "other"


# ---------------------------------------------------------------- 판별 도우미
_ALLOWED_CTRL = set("\n\r\t\f\v")
_PUA_RE = re.compile("[\ue000-\uf8ff]")


def readable_ratio(text: str) -> float:
    """해석 가능한 글자 비율. 제어문자, 대체문자(�), 사용 영역(PUA) 문자는 해석 불가로 본다."""
    if not text:
        return 1.0
    bad = 0
    for ch in text:
        o = ord(ch)
        if ch in _ALLOWED_CTRL:
            continue
        if o < 32 or o == 0x7F or 0x80 <= o < 0xA0 or ch == "�" or 0xE000 <= o <= 0xF8FF or 0xD800 <= o <= 0xDFFF:
            bad += 1
    return 1 - bad / len(text)


def looks_garbled(text: str, threshold: float = 0.85) -> bool:
    sample = text[:20000]
    return len(sample.strip()) > 20 and readable_ratio(sample) < threshold


def _decode_text(data: bytes) -> str | None:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if b"\x00" in data[:4096]:
        return None  # 텍스트 파일에 NUL 바이트 → 바이너리(암호화)
    for enc in ("utf-8", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _head(path: Path, n: int = 2048) -> bytes:
    with open(path, "rb") as f:
        return f.read(n)


# ---------------------------------------------------------------- 형식별 추출
def _load_text(path: Path) -> LoadResult:
    data = path.read_bytes()
    text = _decode_text(data)
    if text is None or looks_garbled(text):
        return LoadResult(DRM, reason="텍스트로 해석할 수 없음")
    if path.suffix.lower() in {".srt", ".vtt"}:
        text = re.sub(r"^\d+\s*$|^[\d:,.]+ --> [\d:,.]+.*$|^WEBVTT.*$", "", text, flags=re.M)
    return LoadResult(OK, [("", text)])


def _load_pdf(path: Path) -> LoadResult:
    head = _head(path, 1024)
    if b"%PDF" not in head:
        return LoadResult(DRM, reason="PDF 형식이 아님(암호화된 파일)")
    from pypdf import PdfReader
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    return LoadResult(DRM, reason="암호가 걸린 PDF")
            except Exception:  # noqa: BLE001
                return LoadResult(DRM, reason="암호가 걸린 PDF")
        segs = []
        for i, page in enumerate(reader.pages, 1):
            try:
                t = page.extract_text() or ""
            except Exception:  # noqa: BLE001
                t = ""
            if t.strip():
                segs.append((f"p.{i}", t))
    except Exception as e:  # noqa: BLE001
        return LoadResult(DRM, reason=f"PDF를 열 수 없음 ({type(e).__name__})")
    if not segs:
        return LoadResult(EMPTY, reason="글자가 없는 PDF(스캔본일 수 있음)")
    if looks_garbled("".join(t for _, t in segs)):
        return LoadResult(DRM, reason="추출한 글자를 해석할 수 없음")
    return LoadResult(OK, segs)


def _load_docx(path: Path) -> LoadResult:
    import docx
    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for t in d.tables:
        for row in t.rows:
            cells = []
            for c in row.cells:
                if c.text.strip() and (not cells or cells[-1] != c.text.strip()):
                    cells.append(c.text.strip())
            if cells:
                parts.append(" | ".join(cells))
    return LoadResult(OK, [("", "\n".join(parts))])


def _load_pptx(path: Path) -> LoadResult:
    from pptx import Presentation
    prs = Presentation(str(path))
    segs = []
    for i, slide in enumerate(prs.slides, 1):
        texts = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                texts.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    texts.append(" | ".join(c.text for c in row.cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            note = slide.notes_slide.notes_text_frame.text
            if note.strip():
                texts.append("[발표자 노트] " + note)
        t = "\n".join(x for x in texts if x.strip())
        if t:
            segs.append((f"슬라이드 {i}", t))
    return LoadResult(OK, segs)


def _load_xlsx(path: Path, max_rows: int = 5000) -> LoadResult:
    import openpyxl
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    segs = []
    try:
        for ws in wb.worksheets:
            lines = []
            for n, row in enumerate(ws.iter_rows(values_only=True)):
                if n >= max_rows:
                    lines.append(f"... (이하 생략, {max_rows}행까지만 색인)")
                    break
                vals = ["" if v is None else str(v) for v in row]
                if any(v.strip() for v in vals):
                    lines.append(" | ".join(vals).rstrip(" |"))
            if lines:
                segs.append((f"시트 {ws.title}", "\n".join(lines)))
    finally:
        wb.close()
    return LoadResult(OK, segs)


def _load_hwpx(path: Path) -> LoadResult:
    segs = []
    with zipfile.ZipFile(path) as z:
        names = sorted((n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n)),
                       key=lambda s: int(re.findall(r"\d+", s)[-1]))
        if not names:
            raise ValueError("HWPX 본문이 없음")
        for i, name in enumerate(names, 1):
            root = ET.fromstring(z.read(name))
            paras = []
            for p in root.iter():
                if p.tag.rsplit("}", 1)[-1] == "p":
                    t = "".join((x.text or "") for x in p.iter() if x.tag.rsplit("}", 1)[-1] == "t")
                    if t.strip():
                        paras.append(t)
            # 중첩 문단(표 안 문단)이 겹쳐 나오는 것 제거
            seen, uniq = set(), []
            for t in paras:
                if t not in seen:
                    seen.add(t)
                    uniq.append(t)
            if uniq:
                segs.append((f"구역 {i}", "\n".join(uniq)))
    return LoadResult(OK, segs)


HWPTAG_PARA_TEXT = 67
_HWP_INLINE_EXT = {1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23}


def _hwp_para_text(payload: bytes) -> str:
    out = []
    n = len(payload) // 2
    codes = struct.unpack(f"<{n}H", payload[: n * 2])
    i = 0
    while i < n:
        c = codes[i]
        if c in (10, 13):
            out.append("\n")
            i += 1
        elif c in _HWP_INLINE_EXT:
            i += 8  # 인라인/확장 컨트롤은 8 WCHAR 차지
        elif c < 32:
            if c == 9:
                out.append("\t")
            i += 1
        else:
            out.append(chr(c))
            i += 1
    return "".join(out)


def _hwp_records(data: bytes):
    pos, n = 0, len(data)
    while pos + 4 <= n:
        (h,) = struct.unpack_from("<I", data, pos)
        pos += 4
        tag, size = h & 0x3FF, (h >> 20) & 0xFFF
        if size == 0xFFF:
            if pos + 4 > n:
                return
            (size,) = struct.unpack_from("<I", data, pos)
            pos += 4
        yield tag, data[pos: pos + size]
        pos += size


def _load_hwp(path: Path) -> LoadResult:
    import olefile
    if _head(path, 8) != OLE_MAGIC:
        return LoadResult(DRM, reason="한글(HWP) 형식이 아님(암호화된 파일)")
    with olefile.OleFileIO(str(path)) as ole:
        if not ole.exists("FileHeader"):
            return LoadResult(DRM, reason="HWP 헤더가 없음")
        header = ole.openstream("FileHeader").read()
        if not header.startswith(b"HWP Document File"):
            return LoadResult(DRM, reason="HWP 서명이 없음")
        flags = struct.unpack_from("<I", header, 36)[0]
        compressed, password, distribution = flags & 1, flags & 2, flags & 4
        if password:
            return LoadResult(DRM, reason="암호가 걸린 HWP")
        if distribution:
            return LoadResult(DRM, reason="배포용(보호된) HWP")
        sections = sorted((e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText"),
                          key=lambda e: int(re.findall(r"\d+", e[1])[0]) if re.findall(r"\d+", e[1]) else 0)
        segs = []
        for i, entry in enumerate(sections, 1):
            raw = ole.openstream(entry).read()
            data = zlib.decompress(raw, -15) if compressed else raw
            text = "".join(_hwp_para_text(p) for tag, p in _hwp_records(data) if tag == HWPTAG_PARA_TEXT)
            if text.strip():
                segs.append((f"구역 {i}", text))
        if not segs and ole.exists("PrvText"):
            prv = ole.openstream("PrvText").read().decode("utf-16-le", "ignore")
            if prv.strip():
                segs.append(("미리보기", prv))
    if not segs:
        return LoadResult(EMPTY, reason="본문 글자가 없음")
    return LoadResult(OK, segs)


def _check_ole_legacy(path: Path) -> LoadResult:
    if _head(path, 8) != OLE_MAGIC:
        return LoadResult(DRM, reason="형식이 맞지 않음(암호화된 파일)")
    return LoadResult(UNSUPPORTED, reason=f"구버전 {KIND_LABEL.get(path.suffix.lower(), '')} 형식은 내용 추출 미지원 — 메모를 추가하세요")


def _check_image(path: Path) -> LoadResult:
    head = _head(path, 16)
    if any(head.startswith(m) for m in IMAGE_MAGIC):
        return LoadResult(IMAGE)
    return LoadResult(DRM, reason="이미지 형식이 아님(암호화된 파일)")


def _check_video(path: Path) -> LoadResult:
    head = _head(path, 16)
    ok = (head[4:8] == b"ftyp" or head.startswith(b"RIFF") or head.startswith(b"\x1a\x45\xdf\xa3")
          or head.startswith(b"\x30\x26\xb2\x75") or head.startswith(b"\x00\x00\x01\xba") or head.startswith(b"\x00\x00\x01\xb3")
          or head[4:8] in (b"moov", b"mdat", b"wide", b"free", b"skip"))
    return LoadResult(VIDEO) if ok else LoadResult(DRM, reason="동영상 형식이 아님(암호화된 파일)")


def load(path: str | Path) -> LoadResult:
    path = Path(path)
    ext = path.suffix.lower()
    try:
        if path.stat().st_size == 0:
            return LoadResult(EMPTY, reason="빈 파일")
        if ext in IMAGE_EXT:
            return _check_image(path)
        if ext in VIDEO_EXT:
            return _check_video(path)
        if ext in TEXT_EXT:
            return _load_text(path)
        if ext == ".pdf":
            res = _load_pdf(path)
        elif ext in ZIP_EXT:
            if not zipfile.is_zipfile(path):
                return LoadResult(DRM, reason=f"{KIND_LABEL.get(ext, ext)} 형식이 아님(암호화된 파일)")
            res = {".docx": _load_docx, ".pptx": _load_pptx, ".xlsx": _load_xlsx, ".hwpx": _load_hwpx}[ext](path)
        elif ext == ".hwp":
            res = _load_hwp(path)
        elif ext in OLE_EXT:
            return _check_ole_legacy(path)
        else:
            return LoadResult(UNSUPPORTED, reason="지원하지 않는 형식")
    except PermissionError:
        return LoadResult(DRM, reason="파일을 열 수 있는 권한이 없음")
    except Exception as e:  # noqa: BLE001 — 열리지 않으면 DRM으로 간주(사용자 요청 규칙)
        return LoadResult(DRM, reason=f"파일을 해석할 수 없음 ({type(e).__name__})")
    if res.status == OK:
        if looks_garbled("".join(t for _, t in res.segments)):
            return LoadResult(DRM, reason="추출한 글자를 해석할 수 없음")
        # 사용자 영역(PUA) 문자(한글 문서의 특수 기호 등)는 검색에 방해되므로 제거
        res.segments = [(loc, _PUA_RE.sub("", t).replace("\r\n", "\n")) for loc, t in res.segments]
        res.segments = [(loc, t) for loc, t in res.segments if t.strip()]
        if not res.segments:
            return LoadResult(EMPTY, reason="글자가 없음")
    return res


def extract_video_frames(path: Path, n: int = 3) -> list[bytes]:
    """ffmpeg가 설치되어 있으면 동영상에서 대표 프레임 n장을 JPEG로 추출(없으면 빈 목록)."""
    import shutil
    import subprocess
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return []
    frames = []
    try:
        probe = subprocess.run([ffmpeg, "-i", str(path)], capture_output=True, text=True, timeout=30)
        m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", probe.stderr)
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 10.0
        for k in range(n):
            t = dur * (k + 1) / (n + 1)
            r = subprocess.run([ffmpeg, "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1", "-vf", "scale=768:-2",
                                "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True, timeout=60)
            if r.returncode == 0 and r.stdout:
                frames.append(r.stdout)
    except (OSError, subprocess.SubprocessError):
        return frames
    return frames


def image_for_vision(path: Path, max_side: int = 1024) -> bytes | None:
    """비전 모델에 보낼 JPEG 바이트(큰 이미지는 축소)."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((max_side, max_side))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
            return buf.getvalue()
    except Exception:  # noqa: BLE001
        return None
