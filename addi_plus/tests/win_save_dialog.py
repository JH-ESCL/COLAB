"""Windows 전용 확인: 실제 ADDiPlus.exe 앱 창에서 HTML 앱이 CSV를 내려받으면 '다른 이름으로 저장' 창이 뜨는가.

  python tests/win_save_dialog.py dist\\ADDiPlus.exe <결과 폴더>

1) 데이터 폴더에 '내보내기 시험' 앱을 넣는다(3초 뒤 스스로 <a download> 링크를 누름).
2) ADDiPlus.exe --tab <앱 id> 로 앱 창을 띄운다.
3) 화면에서 저장 창(#32770)을 찾아 사진을 찍고, 파일 이름을 넣어 저장한다.
4) 저장된 파일 내용(한글 CSV + 엑셀용 BOM)을 확인한다.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

for _s in (sys.stdout, sys.stderr):          # Windows 콘솔(cp1252)에서 한글 출력이 죽지 않게
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EXE = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
OUT.mkdir(parents=True, exist_ok=True)

APP = """<!doctype html><html><head><meta charset="utf-8"><title>내보내기 시험</title></head>
<body style="font:16px sans-serif;padding:30px"><h2>내보내기 시험</h2>
<a id="l1" download="결과.csv" href="data:text/csv;charset=utf-8,%EC%9D%B4%EB%A6%84,%EA%B0%92%0A%EA%B0%80,1">CSV 내려받기</a>
<script>setTimeout(function () { document.getElementById('l1').click(); }, 3000);</script>
</body></html>"""


def log(*a):
    print(*a, flush=True)
    with open(OUT / "result.txt", "a", encoding="utf-8") as f:
        print(*a, file=f)


def shot(name):
    try:
        from PIL import ImageGrab
        ImageGrab.grab().save(OUT / name)
        log("사진:", name)
    except Exception as e:  # noqa: BLE001
        log("사진 실패:", e)


def _dialogs():
    from pywinauto import Desktop
    return Desktop(backend="win32").windows(class_name="#32770", visible_only=True)


SAVE_TITLES = ("save as", "다른 이름으로 저장", "저장")


def find_dialog(timeout, before=()):
    """앱을 켠 뒤 새로 뜬 저장 창만 찾는다 (러너에 원래 떠 있던 창은 건너뜀)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        for w in _dialogs():
            title = w.window_text()
            if w.handle in before or not title:
                continue
            if title.strip().lower() in SAVE_TITLES:
                return w, title
        time.sleep(0.5)
    return None, ""


def main():
    home = Path(tempfile.mkdtemp(prefix="addi_dlg_"))
    os.environ["ADDI_HOME"] = str(home)
    from store import Apps
    app_id = Apps(home).add("내보내기 시험", APP, "⬇")["id"]
    target = Path(tempfile.mkdtemp(prefix="addi_save_")) / "saved_result.csv"
    log("ADDi+ 데이터 폴더:", home, "· 앱:", app_id)
    before = {w.handle for w in _dialogs()}
    if before:
        log("이미 떠 있던 창:", [w.window_text() for w in _dialogs()])
    p = subprocess.Popen([str(EXE), "--tab", app_id], env=dict(os.environ, ADDI_HOME=str(home)))
    ok = False
    try:
        dlg, title = find_dialog(90, before)
        if not dlg:
            shot("no_dialog.png")
            log("실패: 90초 안에 저장 창이 뜨지 않았습니다.")
            sl = home / "logs" / "startup.log"
            if sl.exists():
                log(sl.read_text(encoding="utf-8"))
            return 1
        log("저장 창이 떴습니다. 제목:", title)
        time.sleep(1.0)
        shot("save_dialog.png")
        # 파일 이름 칸에 경로를 넣고 저장 버튼
        from pywinauto import Desktop
        from pywinauto.keyboard import send_keys
        spec = Desktop(backend="win32").window(handle=dlg.handle)
        spec.set_focus()
        time.sleep(0.3)
        try:
            edit = spec.child_window(class_name="Edit", found_index=0)
            log("기본 파일 이름:", edit.window_text())
            edit.set_edit_text(str(target))
            time.sleep(0.3)
            btn = spec.child_window(title_re=r"^(&Save|Save|저장\(&S\)|저장)$", class_name="Button")
            btn.click()
            log("저장 버튼을 눌렀습니다.")
        except Exception as e:  # noqa: BLE001
            log("이름 칸 직접 입력 실패, 키보드로 입력:", e)
            send_keys("%n")
            send_keys("^a")
            send_keys(str(target).replace("{", "{{}").replace("}", "{}}"), with_spaces=True)
            time.sleep(0.3)
            send_keys("{ENTER}")
        for _ in range(40):
            if target.exists():
                break
            time.sleep(0.25)
        if not target.exists():
            shot("after_enter.png")
            log("실패: 저장 창에서 저장했지만 파일이 생기지 않았습니다.")
            return 1
        data = target.read_bytes()
        log("저장된 파일:", target, len(data), "바이트")
        text = data.decode("utf-8-sig")
        log("내용:", text.replace("\n", " / "))
        bom = data.startswith(b"\xef\xbb\xbf")
        log("엑셀용 BOM:", "있음" if bom else "없음")
        ok = bom and "이름,값" in text
        time.sleep(1.0)
        shot("after_save.png")
        log("결과:", "성공" if ok else "실패")
        return 0 if ok else 1
    finally:
        p.kill()


if __name__ == "__main__":
    sys.exit(main())
