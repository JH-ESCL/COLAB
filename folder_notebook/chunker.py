"""텍스트를 검색용 조각(chunk)으로 나눈다."""
from __future__ import annotations

import re


def _units(text: str, size: int) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    out = []
    for p in paras:
        if len(p) <= size:
            out.append(p)
            continue
        # 긴 문단은 문장 단위로, 그래도 길면 글자 수로 자른다
        sents = re.split(r"(?<=[.!?。])\s+|(?<=다\.)\s*|(?<=요\.)\s*", p)
        buf = ""
        for s in sents:
            if not s:
                continue
            while len(s) > size:
                if buf:
                    out.append(buf)
                    buf = ""
                out.append(s[:size])
                s = s[size:]
            if len(buf) + len(s) + 1 > size and buf:
                out.append(buf)
                buf = s
            else:
                buf = (buf + " " + s).strip()
        if buf:
            out.append(buf)
    return out


def chunk_segments(segments: list[tuple[str, str]], size: int = 700, overlap: int = 120) -> list[tuple[str, str]]:
    """[(위치, 텍스트)] → [(위치, 조각)]. 조각 사이에 overlap 글자만큼 앞 내용을 겹친다."""
    chunks = []
    for loc, text in segments:
        buf = ""
        for u in _units(text, size):
            if buf and len(buf) + len(u) + 1 > size:
                chunks.append((loc, buf))
                tail = buf[-overlap:] if overlap else ""
                cut = tail.find(" ")
                tail = tail[cut + 1:] if 0 <= cut < len(tail) - 1 else tail
                buf = (tail + "\n" + u) if tail else u
            else:
                buf = (buf + "\n" + u) if buf else u
        if buf.strip():
            chunks.append((loc, buf))
    return chunks
