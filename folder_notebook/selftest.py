"""exe 빌드 검증용 자체 점검: 각 형식 파일을 만들어 읽어 보고, 결과를 파일에 기록한다."""
import tempfile
import traceback
import zipfile
from pathlib import Path


def run(out_path: str) -> bool:
    lines, ok = [], True
    try:
        import docx
        import openpyxl
        from pptx import Presentation

        import loaders
        from index_store import Notebook
        from retriever import Retriever
        d = Path(tempfile.mkdtemp())
        (d / "a.txt").write_text("텍스트 점검 문장", encoding="utf-8")
        doc = docx.Document()
        doc.add_paragraph("워드 점검 문장")
        doc.save(d / "b.docx")
        prs = Presentation()
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = "파워포인트 점검"
        prs.save(d / "c.pptx")
        wb = openpyxl.Workbook()
        wb.active.append(["엑셀", "점검"])
        wb.save(d / "d.xlsx")
        with zipfile.ZipFile(d / "e.hwpx", "w") as z:
            z.writestr("Contents/section0.xml", '<s xmlns:hp="x"><hp:p><hp:t>한글 점검</hp:t></hp:p></s>')
        (d / "f.pdf").write_bytes(b"\x9b\x00\xfe" + bytes(range(256)) * 8)
        expect = {"a.txt": "ok", "b.docx": "ok", "c.pptx": "ok", "d.xlsx": "ok", "e.hwpx": "ok", "f.pdf": "drm"}
        for name, st in expect.items():
            r = loaders.load(d / name)
            good = r.status == st
            ok &= good
            lines.append(f"{'OK ' if good else 'BAD'} {name}: {r.status} {r.reason}")
        nb = Notebook(d, d / "idx.db")
        nb.scan()
        hit = Retriever(nb.chunks()).search("워드 점검", k=1)
        good = bool(hit) and hit[0].rel == "b.docx"
        ok &= good
        lines.append(f"{'OK ' if good else 'BAD'} search")
        nb.close()
    except Exception:  # noqa: BLE001
        ok = False
        lines.append(traceback.format_exc())
    lines.append("SELFTEST PASS" if ok else "SELFTEST FAIL")
    Path(out_path).write_text("\n".join(lines), encoding="utf-8")
    return ok
