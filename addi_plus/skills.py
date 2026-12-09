"""스킬(Agent Skills 형식: 폴더 하나에 SKILL.md) 읽기.

AI에게는 스킬 이름·설명 목록만 먼저 알려 주고, 필요할 때 read_skill 도구로 본문을 읽게 한다.
(MATLAB·Simulink Agentic Toolkit의 skills-catalog도 이 형식)
"""
from __future__ import annotations

import re
from pathlib import Path

MAX_SKILL_CHARS = 40_000


def _front(text: str) -> dict:
    """SKILL.md 맨 앞 --- 사이의 name:, description: 을 읽는다(간단한 YAML)."""
    m = re.match(r"﻿?---\s*\n(.*?)\n---", text, re.S)
    out = {}
    if not m:
        return out
    key = None
    for line in m.group(1).splitlines():
        kv = re.match(r"([A-Za-z_-]+):\s*(.*)$", line)
        if kv and not line.startswith(" "):
            key, val = kv.group(1).lower(), kv.group(2).strip()
            out[key] = val.strip("'\"") if val not in (">", "|", ">-", "|-") else ""
        elif key and line.startswith(" "):
            out[key] = (out.get(key, "") + " " + line.strip()).strip()
    return out


def scan(root: str | Path, source: str = "") -> list[dict]:
    """root 아래(3단계까지)의 SKILL.md를 찾는다."""
    root = Path(root)
    if not root.is_dir():
        return []
    found = []
    for depth in ("*/SKILL.md", "*/*/SKILL.md", "*/*/*/SKILL.md", "SKILL.md"):
        for p in sorted(root.glob(depth)):
            try:
                meta = _front(p.read_text(encoding="utf-8-sig", errors="replace")[:6000])
            except OSError:
                continue
            name = (meta.get("name") or p.parent.name).strip()
            found.append({"name": name, "description": (meta.get("description") or "")[:400],
                          "dir": str(p.parent), "source": source})
    return found


class Skills:
    """여러 출처(사용자 폴더, 플러그인, MCP 서버 설정의 skills)의 스킬을 모은다."""

    def __init__(self, home: Path):
        self.user_dir = home / "skills"
        self.user_dir.mkdir(exist_ok=True)

    def collect(self, extra: list[tuple[str, str]]) -> list[dict]:
        """extra: [(폴더, 출처 이름)]. 이름이 겹치면 먼저 나온 것을 쓴다."""
        out, seen = [], set()
        for root, src in [(str(self.user_dir), "내 스킬")] + list(extra):
            for s in scan(root, src):
                if s["name"] not in seen:
                    seen.add(s["name"])
                    out.append(s)
        return out


def prompt_list(skills: list[dict], limit: int = 60) -> str:
    if not skills:
        return ""
    lines = [f"- {s['name']}: {s['description'] or '(설명 없음)'}" for s in skills[:limit]]
    more = f"\n- …외 {len(skills) - limit}개" if len(skills) > limit else ""
    return ("## 스킬\n작업에 맞는 스킬이 있으면 먼저 read_skill 도구로 그 스킬을 읽고 지침을 따르세요. "
            "스킬이 다른 파일(참고 문서·예제)을 가리키면 read_skill의 file 인자로 읽습니다.\n" + "\n".join(lines) + more)


READ_SKILL = {"type": "function", "function": {
    "name": "read_skill",
    "description": "스킬(작업 요령 문서)을 읽는다. name만 주면 SKILL.md 본문과 폴더 안 파일 목록, file을 주면 그 파일을 읽는다.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "스킬 이름"},
        "file": {"type": "string", "description": "스킬 폴더 안의 파일 상대 경로 (선택)"}}, "required": ["name"]}}}


def read(skills: list[dict], name: str, file: str = "") -> str:
    s = next((x for x in skills if x["name"] == name), None) or \
        next((x for x in skills if x["name"].lower() == str(name).lower()), None)
    if not s:
        return f"없는 스킬입니다: {name}. 있는 스킬: {', '.join(x['name'] for x in skills[:40])}"
    base = Path(s["dir"]).resolve()
    if file:
        p = (base / file).resolve()
        if base != p and base not in p.parents:
            return "스킬 폴더 밖의 파일은 읽을 수 없습니다."
        if not p.is_file():
            return f"없는 파일입니다: {file}"
        return p.read_text(encoding="utf-8-sig", errors="replace")[:MAX_SKILL_CHARS]
    body = (base / "SKILL.md").read_text(encoding="utf-8-sig", errors="replace")[:MAX_SKILL_CHARS]
    files = sorted(str(p.relative_to(base)).replace("\\", "/") for p in base.rglob("*")
                   if p.is_file() and p.name != "SKILL.md")[:80]
    return body + ("\n\n[이 스킬 폴더의 다른 파일]\n" + "\n".join(files) if files else "")
