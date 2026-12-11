"""앱 배포: .html·.zip 내보내기, 사내 공유 폴더(앱 모음)에 올리기·설치·업데이트.

공유 폴더 구조(파일 서버의 폴더 하나면 됨, 예: \\\\파일서버\\ADDi-apps)
    <공유ID>/app.html   앱(메타 태그에 버전·만든 사람 기록)
    <공유ID>/app.json   목록용 정보 {id, name, icon, version, author, description, requires, updated}
"""
from __future__ import annotations

import getpass
import html as H
import io
import json
import os
import re
import threading
import time
import zipfile
from pathlib import Path

ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
SECRET_RE = re.compile(r"(TOKEN|KEY|SECRET|PASSWORD|PASSWD|PAT|AUTH|CREDENTIAL)", re.I)


def user_name() -> str:
    try:
        return getpass.getuser() or "unknown"
    except Exception:  # noqa: BLE001
        return os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"


# ---------------------------------------------------------------- HTML 메타
def _meta(text: str, name: str) -> str:
    m = re.search(rf'<meta\s+name=["\']addi-{name}["\']\s+content=["\']([^"\']*)["\']', text, re.I)
    return H.unescape(m.group(1)) if m else ""


def read_meta(text: str) -> dict:
    out = {k: _meta(text, k) for k in ("id", "version", "author", "description", "requires", "icon")}
    out["requires"] = [x.strip() for x in out["requires"].split(",") if x.strip()]
    return out


def requires_of(text: str) -> list[str]:
    """앱이 쓰는 MCP 서버: 메타 태그 + 코드의 callTool("서버/도구")·tools: ["서버"]."""
    found = set(read_meta(text)["requires"])
    for m in re.finditer(r"callTool\(\s*[\"'`]([A-Za-z0-9_\-]+)[/.]", text):
        found.add(m.group(1))
    for m in re.finditer(r"tools\s*:\s*\[([^\]]*)\]", text):
        for s in re.findall(r"[\"'`]([A-Za-z0-9_\-]+)(?:[/.][^\"'`]*)?[\"'`]", m.group(1)):
            found.add(s)
    return sorted(found)


def stamp(text: str, info: dict) -> str:
    """<head>에 addi-* 메타 태그를 넣거나 바꾼다."""
    for k in ("id", "version", "author", "description", "requires"):
        v = info.get(k)
        if isinstance(v, list):
            v = ",".join(v)
        text = re.sub(rf'\s*<meta\s+name=["\']addi-{k}["\'][^>]*>', "", text, flags=re.I)
        if v:
            tag = f'<meta name="addi-{k}" content="{H.escape(str(v), quote=True)}">'
            if re.search(r"<head[^>]*>", text, re.I):
                text = re.sub(r"(<head[^>]*>)", lambda m: m.group(1) + "\n" + tag, text, count=1, flags=re.I)
            else:
                text = tag + "\n" + text
    return text


def _bump(v: str) -> str:
    m = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?", (v or "").strip())
    if not m:
        return "1.0"
    return f"{m.group(1)}.{int(m.group(2)) + 1}"


def newer(a: str, b: str) -> bool:
    """a가 b보다 새 버전인가."""
    def key(v):
        return [int(x) for x in re.findall(r"\d+", v or "")] or [0]
    return key(a) > key(b)


def _slug(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_\-]+", "-", s).strip("-")[:40]
    return s or "app-" + format(int(time.time()), "x")


def _safe_file(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "앱"


# ---------------------------------------------------------------- 내보내기
def app_info(apps, app_id: str) -> tuple[dict, str]:
    man = next((a for a in apps.list() if a["id"] == app_id), None)
    text = apps.html(app_id)
    if not man or text is None:
        raise ValueError("없는 앱입니다.")
    return man, text


def export_html(apps, app_id: str) -> tuple[str, bytes]:
    man, text = app_info(apps, app_id)
    info = {"id": man.get("share_id") or "", "version": man.get("version") or "1.0",
            "author": man.get("author") or user_name(), "description": man.get("description") or "",
            "requires": requires_of(text)}
    return _safe_file(man["name"]) + ".html", stamp(text, info).encode("utf-8")


def export_zip(apps, app_id: str, servers: dict) -> tuple[str, bytes, list[str]]:
    """플러그인 zip: 앱 + 앱이 쓰는 MCP 서버 설정. 토큰 같은 비밀 값은 비운다."""
    man, text = app_info(apps, app_id)
    req = requires_of(text)
    name, data = export_html(apps, app_id)
    mcp, blanked = {}, []
    for s in req:
        cfg = servers.get(s)
        if not cfg or cfg.get("plugin"):
            continue
        c = {k: v for k, v in cfg.items() if k not in ("enabled", "autoApprove", "plugin")}
        for sect in ("env", "headers"):
            if isinstance(c.get(sect), dict):
                c[sect] = dict(c[sect])
                for k in c[sect]:
                    if SECRET_RE.search(k) and c[sect][k]:
                        c[sect][k] = ""
                        blanked.append(f"{s}: {k}")
        mcp[s] = c
    plugin = {"name": man["name"], "version": man.get("version") or "1.0", "icon": man.get("icon") or "🧩",
              "description": man.get("description") or f"{man['name']} 앱", "author": man.get("author") or user_name(),
              "apps": [{"file": "app.html", "name": man["name"], "icon": man.get("icon") or "🧩"}]}
    if mcp:
        plugin["mcpServers"] = mcp
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("plugin.json", json.dumps(plugin, ensure_ascii=False, indent=2))
        z.writestr("app.html", data)
    return _safe_file(man["name"]) + ".zip", buf.getvalue(), blanked


# ---------------------------------------------------------------- 공유 폴더
def _io(fn, timeout: float = 10):
    """네트워크 폴더가 응답하지 않을 때 앱이 멈추지 않도록 시간 제한."""
    box = {}

    def run():
        try:
            box["v"] = fn()
        except Exception as e:  # noqa: BLE001
            box["e"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise ValueError("공유 폴더가 응답하지 않습니다. 네트워크 연결이나 경로를 확인하세요.")
    if "e" in box:
        e = box["e"]
        if isinstance(e, ValueError):
            raise e
        raise ValueError(f"공유 폴더를 읽을 수 없습니다: {e}") from e
    return box.get("v")


def _root(share_dir: str) -> Path:
    if not (share_dir or "").strip():
        raise ValueError("설정 → 앱 관리에서 공유 폴더를 먼저 정하세요.")
    p = Path(share_dir.strip())
    if not _io(p.is_dir):
        raise ValueError(f"공유 폴더를 찾을 수 없습니다: {share_dir}")
    return p


def _local_by_share(apps) -> dict:
    return {a["share_id"]: a for a in apps.list() if a.get("share_id")}


def list_shared(share_dir: str, apps) -> list[dict]:
    root = _root(share_dir)
    me = user_name()

    def scan():
        out = []
        for d in sorted(root.iterdir()):
            j = d / "app.json"
            if not (ID_RE.match(d.name) and j.is_file() and (d / "app.html").is_file()):
                continue
            try:
                info = json.loads(j.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            info["id"] = d.name
            out.append(info)
        return out
    local = _local_by_share(apps)
    items = _io(scan, 20)
    for it in items:
        loc = local.get(it["id"])
        it["installed"] = loc["version"] if loc else ""
        it["local_id"] = loc["id"] if loc else ""
        it["update"] = bool(loc and newer(it.get("version", ""), loc.get("version", "")))
        it["mine"] = it.get("author") == me
    items.sort(key=lambda x: x.get("updated", ""), reverse=True)
    return items


def publish(share_dir: str, apps, app_id: str, description: str | None = None, version: str | None = None,
            overwrite: bool = False) -> dict:
    root = _root(share_dir)
    man, text = app_info(apps, app_id)
    me = user_name()
    sid = man.get("share_id") or _slug(man["id"].removeprefix("app_").removeprefix("shr_") + "-" + _slug(me))
    d = root / sid
    old = {}
    if _io((d / "app.json").is_file):
        try:
            old = json.loads(_io(lambda: (d / "app.json").read_text(encoding="utf-8")))
        except ValueError:
            old = {}
    if old and old.get("author") not in ("", None, me) and not overwrite:
        raise PermissionError(f"‘{old.get('name')}’은(는) {old.get('author')}님이 올린 앱입니다. 덮어쓰려면 한 번 더 확인하세요.")
    ver = (version or "").strip() or (_bump(old["version"]) if old.get("version") else (man.get("version") or "1.0"))
    if old.get("version") and not newer(ver, old["version"]) and ver != old["version"]:
        raise ValueError(f"버전은 지금 올라가 있는 {old['version']}보다 커야 합니다.")
    desc = (description if description is not None else man.get("description") or old.get("description") or "").strip()[:300]
    req = requires_of(text)
    info = {"id": sid, "name": man["name"], "icon": man.get("icon") or "🧩", "version": ver, "author": me,
            "description": desc, "requires": req, "updated": time.strftime("%Y-%m-%d %H:%M"),
            "size": len(text.encode("utf-8"))}
    body = stamp(text, info)

    def write():
        d.mkdir(exist_ok=True)
        for fname, data in (("app.html", body), ("app.json", json.dumps(info, ensure_ascii=False, indent=2))):
            tmp = d / (fname + ".tmp")
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, d / fname)
    _io(write, 20)
    apps.update_meta(app_id, share_id=sid, version=ver, author=me, description=desc)
    return info


def install(share_dir: str, apps, sid: str) -> dict:
    if not ID_RE.match(sid or ""):
        raise ValueError("잘못된 앱 ID입니다.")
    d = _root(share_dir) / sid
    info = json.loads(_io(lambda: (d / "app.json").read_text(encoding="utf-8")))
    text = _io(lambda: (d / "app.html").read_text(encoding="utf-8"))
    loc = _local_by_share(apps).get(sid)
    man = apps.add(info.get("name") or sid, text, info.get("icon") or "🧩", app_id=loc["id"] if loc else "shr_" + sid)
    return apps.update_meta(man["id"], share_id=sid, version=info.get("version") or "1.0",
                            author=info.get("author") or "", description=info.get("description") or "",
                            requires=info.get("requires") or requires_of(text))


def unpublish(share_dir: str, sid: str):
    if not ID_RE.match(sid or ""):
        raise ValueError("잘못된 앱 ID입니다.")
    d = _root(share_dir) / sid
    info = json.loads(_io(lambda: (d / "app.json").read_text(encoding="utf-8")))
    if info.get("author") != user_name():
        raise ValueError("직접 올린 앱만 공유 폴더에서 내릴 수 있습니다.")

    def rm():
        for f in ("app.html", "app.json"):
            (d / f).unlink(missing_ok=True)
        try:
            d.rmdir()
        except OSError:
            pass
    _io(rm)
