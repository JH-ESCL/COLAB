"""실제 로컬 LLM 서버(Ollama 등)로 전체 흐름을 점검하는 스크립트(자동 테스트가 아니라 수동 점검용).

사용: python tests/real_llm_check.py --url http://localhost:11434/v1 --chat qwen3:1.7b --embed bge-m3 --vision gemma3:4b
"""
import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

ap = argparse.ArgumentParser()
ap.add_argument("--url", default="http://localhost:11434/v1")
ap.add_argument("--key", default="")
ap.add_argument("--chat", required=True)
ap.add_argument("--embed", default="")
ap.add_argument("--vision", default="")
ap.add_argument("--ctx", type=int, default=0)
ap.add_argument("--out", default="")
ap.add_argument("--skip-studio", action="store_true")
args = ap.parse_args()

tmp = Path(tempfile.mkdtemp())
os.environ["FOLDER_NOTEBOOK_HOME"] = str(tmp / "home")
os.environ["FOLDER_NOTEBOOK_OUTPUT"] = args.out or str(tmp / "out")

import answer  # noqa: E402
import llm_client as llm  # noqa: E402
import make_corpus  # noqa: E402
import studio  # noqa: E402
from index_store import Conn, Notebook  # noqa: E402
from retriever import Retriever  # noqa: E402

T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


log("서버 종류:", llm.server_kind(args.url, args.key))
log("모델 목록:", llm.list_models(args.url, args.key))
ctx = args.ctx or min(llm.detect_context_length(args.url, args.key, args.chat) or 32768, 32768)
log("컨텍스트:", ctx, "(모델 최대:", llm.detect_context_length(args.url, args.key, args.chat), ")")
conn = Conn(args.url, args.key, args.chat, args.embed, args.vision, ctx)

folder = make_corpus.make(tmp / "docs")
nb = Notebook(folder)
stats = nb.scan(conn, progress=lambda i, n, m: None)
log("색인:", stats)
for r in nb.files():
    log(f"  {r['rel']:<22} {r['status']:<6} {r['reason'][:40]}", ("| 설명: " + r["caption"][:80]) if r["caption"] else "")
nb.set_memo("계약서_A사.pdf", "A사 유지보수 계약서. 월 300만 원, 2026년 12월 31일 만료. 담당: 구매팀 정대리")
nb.embed_pending(conn)
ret = Retriever(nb.chunks())
log("검색 방식:", "의미+키워드" if ret.has_vectors else "키워드")

QUESTIONS = [
    ("3분기 총 예산은 얼마로 확정됐어?", ["1억 2천만", "1억2천만", "120,000,000", "1.2억"]),
    ("A사 유지보수 계약은 언제 만료돼?", ["12월 31일", "12/31"]),
    ("고객 만족도 조사 응답자는 몇 명이야?", ["1,250", "1250"]),
    ("이 폴더의 문서들을 종합해서 주요 내용을 요약해줘", []),
    ("회사 주차장은 몇 층까지 있어?", ["찾을 수 없"]),
]
history = []
results = []
for q, expect in QUESTIONS:
    sq = answer.search_query(q, history)
    qv = llm.embed(args.url, args.key, args.embed, [sq])[0] if ret.has_vectors else None
    hits, mode = answer.build_context(ret, sq, answer.context_budget(ctx), None, qv)
    t = time.time()
    filt, shown = llm.ThinkFilter(), []

    def on_tok(tok):
        out = filt.feed(tok)
        if llm.RESET in out:
            shown.clear()
            out = out.rsplit(llm.RESET, 1)[1]
        shown.append(out)

    raw = llm.chat(args.url, args.key, args.chat, answer.build_messages(q, hits, history), on_token=on_tok, num_ctx=ctx)
    text = answer.normalize_citations(llm.strip_think(raw))
    streamed = ("".join(shown) + filt.flush()).strip()
    cited = answer.cited_numbers(text, len(hits))
    ok = (not expect) or any(e in text for e in expect)
    results.append(ok)
    log(f"Q: {q}  [{mode}, 자료 {len(hits)}개, {time.time() - t:.0f}초] {'OK' if ok else '확인 필요'}")
    log("A:", text.replace("\n", " ")[:500])
    log("   출처:", [answer.source_label(hits[k - 1]) for k in cited][:5],
        "| 스트리밍에 생각 과정 노출:", "<think>" in streamed or "</think>" in streamed)
    history.append((q, text))

if not args.skip_studio:
    budget = answer.context_budget(ctx)
    for kind in studio.KINDS:
        t = time.time()
        hits = studio.gather_context(ret, "", None, budget)
        try:
            path, data = studio.generate(kind, conn, hits, "", n_slides=5)
            log(f"{studio.KINDS[kind][0]}: OK {time.time() - t:.0f}초 → {path.name}")
            log("   제목:", data.get("title"), "| 출처 사용:", sorted(studio._collect_used(data)))
            results.append(True)
        except llm.LLMError as e:
            log(f"{studio.KINDS[kind][0]}: 실패 {time.time() - t:.0f}초 → {e}")
            results.append(False)
log(f"완료: {sum(results)}/{len(results)} 통과 · 결과 폴더 {os.environ['FOLDER_NOTEBOOK_OUTPUT']}")
