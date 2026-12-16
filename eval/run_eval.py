"""Evaluation harness: runs the agent on test cases against the REAL local LLM and writes eval/results.md.

    python eval/run_eval.py                       # uses LLM_BASE_URL / LLM_MODEL from .env
    python eval/run_eval.py --slides my_lecture.pdf
    python eval/run_eval.py --base-url http://localhost:8000/v1 --model Qwen/Qwen2.5-7B-Instruct --tag vllm
    python eval/run_eval.py --offline             # FakeLLM, just checks the harness works

Cases:
  1. functional  — real slides, 90 min, English, live web search
  2. bilingual   — same slides, 60 min, bilingual Armenian/English (bonus)
  3. search-fail — web search forced to fail; plan must still be produced
  4. bad-file    — a .txt and a corrupted .pdf must be rejected with a clear message
  5. bad-email   — invalid recipient must be rejected before anything is sent
"""
from __future__ import annotations

import argparse
import json
import platform
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents.orchestrator import Orchestrator, PlanRequest  # noqa: E402
from tools.email import EmailError, build_email  # noqa: E402
from tools.logger import TraceLogger  # noqa: E402
from tools.slides import SlideParseError, parse_slides  # noqa: E402
from tools.web_search import multi_search  # noqa: E402


def quality_checks(pkg, duration: int, n_slides: int) -> dict:
    segs = pkg.plan.get("segments", [])
    text = json.dumps(pkg.plan, ensure_ascii=False)
    refs = [int(x) for x in re.findall(r"\[S(\d+)\]", text)] + [n for s in segs for n in s.get("slides", [])]
    return {
        "minutes_ok": sum(s["minutes"] for s in segs) == duration,
        "n_segments": len(segs),
        "has_exercise": bool(pkg.plan.get("exercises")),
        "n_objectives": len(pkg.plan.get("learning_objectives", [])),
        "n_links": len(pkg.links),
        "slide_refs": len(refs),
        "slide_coverage": round(len(set(refs)) / max(1, n_slides), 2),
        "invalid_refs": sum(1 for r in refs if not 1 <= r <= n_slides),
        "review_issues": len(pkg.review.get("issues", [])),
        "critic_score": pkg.review.get("score"),
        "warnings": pkg.warnings,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slides", default=str(ROOT / "examples" / "sample_slides.pdf"))
    ap.add_argument("--base-url")
    ap.add_argument("--model")
    ap.add_argument("--tag", default="")
    ap.add_argument("--offline", action="store_true", help="use FakeLLM + fake search (harness self-test)")
    ap.add_argument("--audience", default="3rd-year computer science undergraduates")
    args = ap.parse_args()

    if args.offline:
        from tests.fake_llm import FakeLLM
        from tests.test_workflow import fake_search_ok
        llm, search, backend = FakeLLM(), fake_search_ok, "FakeLLM (offline self-test)"
    else:
        from llm_backend import OpenAICompatibleLLM
        llm = OpenAICompatibleLLM(base_url=args.base_url, model=args.model)
        try:
            served = llm.health()
        except Exception as e:
            sys.exit(f"LLM server not reachable at {llm.base_url}: {e}")
        search, backend = multi_search, f"{llm.base_url} — {served}"

    deck = parse_slides(args.slides)
    rows, md = [], []
    tag = f"_{args.tag}" if args.tag else ""

    def run_case(name, req, search_fn):
        orch = Orchestrator(llm, TraceLogger(f"eval_{name}{tag}_{int(time.time())}"), search_fn=search_fn)
        t0 = time.perf_counter()
        try:
            pkg = orch.run(deck, req)
        except Exception as e:
            rows.append({"case": name, "ok": False, "error": f"{type(e).__name__}: {e}"})
            return None
        q = quality_checks(pkg, req.duration, deck.n_slides)
        q.update(case=name, ok=q["minutes_ok"] and q["has_exercise"], seconds=round(time.perf_counter() - t0, 1),
                 timings=pkg.timings)
        rows.append(q)
        out = ROOT / "eval" / f"output_{name}{tag}.md"
        out.write_text(pkg.markdown, encoding="utf-8")
        return pkg

    print("Case 1: functional…")
    pkg1 = run_case("functional", PlanRequest(90, args.audience, "English", "test@example.com"), search)
    print("Case 2: bilingual…")
    run_case("bilingual", PlanRequest(60, args.audience, "bilingual Armenian/English", "test@example.com"), search)
    print("Case 3: search failure…")
    run_case("search_fail", PlanRequest(75, args.audience, "English", "test@example.com"),
             lambda qs: ([], [f"'{q}': simulated network failure" for q in qs]))

    print("Case 4: bad files…")
    tmp = ROOT / "eval" / "_tmp"
    tmp.mkdir(exist_ok=True)
    (tmp / "notes.txt").write_text("not slides")
    (tmp / "broken.pdf").write_bytes(b"%PDF-1.4 garbage")
    msgs = []
    for f in ["notes.txt", "broken.pdf"]:
        try:
            parse_slides(tmp / f)
            msgs.append(f"{f}: ACCEPTED (unexpected)")
        except SlideParseError as e:
            msgs.append(f"{f}: rejected — {e}")
    rows.append({"case": "bad_file", "ok": all("rejected" in m for m in msgs), "messages": msgs})

    print("Case 5: bad email…")
    try:
        build_email("prof@@aua", "x", "y")
        rows.append({"case": "bad_email", "ok": False, "messages": ["accepted invalid email"]})
    except EmailError as e:
        rows.append({"case": "bad_email", "ok": True, "messages": [str(e)]})

    if pkg1 is not None and not args.offline:
        (ROOT / "examples" / "sample_output.md").write_text(pkg1.markdown, encoding="utf-8")

    md += [f"# Evaluation results{(' — ' + args.tag) if args.tag else ''}", "",
           f"- Date: {time.strftime('%Y-%m-%d %H:%M')}", f"- Backend: {backend}",
           f"- Slides: {Path(args.slides).name} ({deck.n_slides} slides)",
           f"- Machine: {platform.platform()}, {platform.processor() or platform.machine()}", "",
           "| Case | Pass | Runtime (s) | Minutes OK | Exercise | Objectives | Links | Slide refs (coverage) | Invalid refs | Critic score | Notes |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if "minutes_ok" in r:
            md.append(f"| {r['case']} | {'✅' if r['ok'] else '❌'} | {r['seconds']} | {r['minutes_ok']} | "
                      f"{r['has_exercise']} | {r['n_objectives']} | {r['n_links']} | {r['slide_refs']} "
                      f"({r['slide_coverage']}) | {r['invalid_refs']} | {r['critic_score']} | "
                      f"{'; '.join(r['warnings'])[:120]} |")
        else:
            md.append(f"| {r['case']} | {'✅' if r['ok'] else '❌'} | | | | | | | | | "
                      f"{'; '.join(r.get('messages', [r.get('error', '')]))[:200]} |")
    md += ["", "## Step timings (seconds)", ""]
    for r in rows:
        if "timings" in r:
            md.append(f"- **{r['case']}**: " + ", ".join(f"{k}={v}" for k, v in r["timings"].items()))
    md += ["", "Per-case outputs: `eval/output_<case>.md`. Traces: `data/logs/eval_*.jsonl` "
               "(open with `python trace_viewer.py`)."]
    out = ROOT / "eval" / f"results{tag}.md"
    out.write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
