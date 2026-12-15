"""가이드북용 동영상 편집 화면 캡처(g36*): 시험용 영상·사진·음악을 만들어 실제 앱을 조작하며 빨간 테두리·번호를 그려 찍는다.
실행: python tests/guide_video_shots.py . docs/guide   (ffmpeg·Playwright 필요)"""
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import guide_shots as G      # 같은 인자(ROOT OUT)를 읽고, 빨간 테두리 그리기·경로 바꾸기를 함께 쓴다
import mock_server
import server
import videoedit
from playwright.sync_api import sync_playwright

OUT = G.OUT


def make_media(d: Path) -> list[Path]:
    ff = videoedit.ffmpeg_exe()
    q = [ff, "-hide_banner", "-loglevel", "error", "-y"]
    a = d / "현장_촬영_01.mp4"
    subprocess.run(q + ["-f", "lavfi", "-i", "gradients=s=1280x720:c0=0x1d4ed8:c1=0x06b6d4:c2=0x22c55e:c3=0xfacc15:n=4:speed=0.03:r=30:d=8",
                        "-f", "lavfi", "-i", "sine=f=330:d=8", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-shortest", str(a)], check=True)
    b = d / "드론_전경.mp4"
    subprocess.run(q + ["-f", "lavfi", "-i", "mandelbrot=s=1280x720:r=30:end_scale=0.02", "-t", "6",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(b)], check=True)
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1600, 1000))
    dr = ImageDraw.Draw(im)
    for y in range(1000):
        t = y / 1000
        dr.line((0, y, 1600, y), fill=(int(255 - 120 * t), int(170 - 60 * t), int(90 + 120 * t)))
    dr.ellipse((1050, 220, 1330, 500), fill=(255, 226, 120))
    dr.polygon([(0, 1000), (0, 700), (380, 420), (760, 760), (1100, 520), (1600, 820), (1600, 1000)], fill=(40, 52, 88))
    dr.polygon([(0, 1000), (0, 860), (500, 640), (980, 900), (1600, 760), (1600, 1000)], fill=(24, 30, 54))
    c = d / "제품_사진.jpg"
    im.save(c, quality=90)
    m = d / "배경음악.mp3"
    subprocess.run(q + ["-f", "lavfi", "-i", "sine=f=262:d=40", "-f", "lavfi", "-i", "sine=f=392:d=40",
                        "-filter_complex", "amix=inputs=2,volume=0.6,tremolo=f=2:d=0.6", str(m)], check=True)
    return [a, b, c, m]


def main():
    mock, murl = mock_server.start()
    core = server.Core()
    core.cfg.update({"base_url": murl})
    srv = server.make_server(core)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    core.connect()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    src = Path(tempfile.mkdtemp(prefix="영상자료_"))
    files = make_media(src)
    for f in files:
        core.video.add(str(f))
    outdir = Path(tempfile.mkdtemp(prefix="addi_out_"))
    core.save_dialog = lambda name: str(outdir / name)
    G.SUBS[:] = [(str(outdir) + "/", "C:\\Users\\홍길동\\Videos\\")]
    errors = []
    with sync_playwright() as p:
        exe = os.environ.get("PW_CHROMIUM")          # 설치된 Playwright와 다른 Chromium을 쓸 때
        b = p.chromium.launch(**({"executable_path": exe} if exe else {}))
        pg = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(core.launch_url(url))
        pg.wait_for_selector("#conn-dot.ok", timeout=10000)
        pg.click(".tab[data-id=videoedit]")
        fr = pg.frame_locator("iframe.app-frame").first
        fr.locator("#lib .mi").nth(3).wait_for(timeout=15000)
        frame = next(f for f in pg.frames if "/apps/videoedit" in f.url)
        lib = fr.locator("#lib .mi")
        for i in range(3):            # 영상 2개·사진을 타임라인에, 음악은 음악 트랙에
            lib.nth(i).hover()
            lib.nth(i).locator(".ad").click()
        lib.nth(3).hover()
        lib.nth(3).locator(".ad").click()
        fr.locator("#fit").click()
        frame.evaluate("() => { document.querySelector('#pname').value = '현장 소개 영상'; document.querySelector('#pname').dispatchEvent(new Event('input')); }")
        fr.locator("#trk-v").click(position={"x": 5, "y": 50})
        fr.locator("#tostart").click()
        pg.mouse.move(5, 5)
        time.sleep(1.5)
        G.shot(pg, "g36_video_home", [fr.locator("#addfile"), fr.locator("#lib"), fr.locator("#stage"),
                                      fr.locator(".tl-body"), fr.locator("#export")])

        # 자르기·나누기
        clip = fr.locator("#trk-v .blk").first
        clip.click()
        fr.locator("#fwd").click()
        bb = clip.bounding_box()
        pg.mouse.move(bb["x"] + bb["width"] - 3, bb["y"] + 20)
        pg.mouse.down()
        pg.mouse.move(bb["x"] + bb["width"] - 50, bb["y"] + 20, steps=6)
        pg.mouse.up()
        ruler = fr.locator("#ruler").bounding_box()
        pg.mouse.click(ruler["x"] + bb["width"] * 0.45, ruler["y"] + 10)
        clip.click(position={"x": 30, "y": 30})
        pg.mouse.click(ruler["x"] + bb["width"] * 0.45, ruler["y"] + 10)
        time.sleep(0.8)
        G.shot(pg, "g36b_video_trim", [fr.locator("#trk-v .blk.sel .hd.r"), fr.locator("#ph"), fr.locator("#split"),
                                       fr.locator(".panel.right")])
        fr.locator("#split").click()
        time.sleep(0.4)

        # 글자
        pg.mouse.click(ruler["x"] + 40, ruler["y"] + 10)
        fr.locator("#addtext").click()
        fr.locator("#insp textarea").fill("2026 현장 소개\n스마트 공정 라인")
        fr.locator("#tbox").check()
        fr.locator("#tpos button").nth(1).click()
        fr.locator("#tsz").fill("9")
        time.sleep(0.8)
        G.shot(pg, "g36c_video_text", [fr.locator("#addtext"), fr.locator(".tbox"), fr.locator("#insp"),
                                       fr.locator("#trk-t .blk")])

        # 음악
        fr.locator("#trk-a .blk").first.click(position={"x": 30, "y": 15})
        fr.locator("#afit").click()
        fr.locator("#avol").fill("60")
        fr.locator("#avol").dispatch_event("input")
        time.sleep(0.8)
        G.shot(pg, "g36d_video_music", [fr.locator("#trk-a .blk"), fr.locator("#avol"), fr.locator("#afit")])

        # 내보내기
        fr.locator("#export").click()
        time.sleep(0.5)
        G.shot(pg, "g36e_video_export", [fr.locator("#fmts .fmt").first, fr.locator("#exp-res"), fr.locator("#exp-q"),
                                         fr.locator("#exp-name"), fr.locator("#exp-go")])
        fr.locator("#exp-go").click()
        fr.locator("#exp-path").wait_for(state="visible", timeout=120000)
        frame.evaluate(G.SANITIZE_JS, G.SUBS)
        time.sleep(0.3)
        G.shot(pg, "g36f_video_done", [fr.locator("#exp-path"), fr.locator("#x-open"), fr.locator("#x-folder")])
        b.close()
    print("errors:", errors or "없음")


if __name__ == "__main__":
    main()
