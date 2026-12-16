"""Offline test suite (no LLM server, no network, no Telegram):  pytest -q

Covers the evaluation cases required by the assignment:
  1. functional: slides -> plan -> research -> preview/email draft
  2. grounding: slide refs validated, links only from real search results
  3. failures: bad file, missing/invalid email, failed web search, broken LLM JSON
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("EMAIL_DRY_RUN", "true")

from agents.orchestrator import Orchestrator, PlanRequest, normalize_minutes  # noqa: E402
from llm_backend import extract_json  # noqa: E402
from tests.fake_llm import FakeLLM  # noqa: E402
from tools.email import EmailError, build_email, is_valid_email, send_email  # noqa: E402
from tools.logger import TraceLogger  # noqa: E402
from tools.slides import BM25Retriever, SlideParseError, parse_slides  # noqa: E402
from tools.web_search import SearchResult  # noqa: E402

SAMPLE = ROOT / "examples" / "sample_slides.pdf"


@pytest.fixture(scope="session", autouse=True)
def sample_pdf():
    if not SAMPLE.exists():
        sys.path.insert(0, str(ROOT / "scripts"))
        from make_sample_slides import main
        main(SAMPLE)
    return SAMPLE


def fake_search_ok(queries):
    return ([SearchResult("Word2Vec tutorial", "https://example.edu/w2v", "intro to skip-gram", "fake"),
             SearchResult("GloVe paper", "https://nlp.stanford.edu/pubs/glove.pdf", "global vectors", "fake"),
             SearchResult("Embedding projector", "https://projector.tensorflow.org/", "visualize", "fake"),
             SearchResult("Jurafsky & Martin ch.6", "https://web.stanford.edu/~jurafsky/slp3/6.pdf", "vector semantics", "fake")],
            [])


def fake_search_fail(queries):
    return [], [f"'{q}': ConnectionError: network unreachable" for q in queries]


# ------------------------------------------------------------------ slides
def test_parse_pdf_with_slide_refs():
    deck = parse_slides(SAMPLE)
    assert deck.n_slides == 12
    assert deck.slides[4].title.startswith("Word2Vec")
    assert "[S5]" in deck.as_text()
    assert deck.chunks and all(1 <= c.slide <= 12 for c in deck.chunks)


def test_retrieval_finds_right_slides():
    deck = parse_slides(SAMPLE)
    r = BM25Retriever(deck.chunks)
    assert 7 in r.relevant_slides("negative sampling unigram", k=2)
    assert 8 in r.relevant_slides("GloVe co-occurrence least squares", k=2)


def test_bad_file_types(tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("hello")
    with pytest.raises(SlideParseError, match="Unsupported"):
        parse_slides(txt)
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4 this is not really a pdf")
    with pytest.raises(SlideParseError):
        parse_slides(broken)
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    with pytest.raises(SlideParseError, match="empty"):
        parse_slides(empty)


def test_pptx_parsing(tmp_path):
    from pptx import Presentation
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Tokenization"
    s.placeholders[1].text = "BPE merges frequent pairs"
    p = tmp_path / "deck.pptx"
    prs.save(p)
    deck = parse_slides(p)
    assert deck.n_slides == 1 and deck.slides[0].title == "Tokenization" and "BPE" in deck.slides[0].text


# ------------------------------------------------------------------ workflow
def test_full_workflow_functional():
    deck = parse_slides(SAMPLE)
    orch = Orchestrator(FakeLLM(plan_minutes=100), TraceLogger("test_functional"), 4000, search_fn=fake_search_ok)
    pkg = orch.run(deck, PlanRequest(duration=90, audience="3rd-year CS", language="English", email="a@b.am"))
    segs = pkg.plan["segments"]
    assert sum(s["minutes"] for s in segs) == 90           # validator fixed the wrong total
    assert pkg.plan["exercises"] and pkg.plan["learning_objectives"]
    assert len(pkg.links) >= 3
    for section in ["Learning objectives", "Timed plan", "Exercise", "Supporting resources", "Email body",
                    "Grounding check"]:
        assert section in pkg.markdown
    assert pkg.email_body.startswith("Dear")
    assert "revised" in pkg.title  # critique -> revise ran


def test_grounding_no_fake_refs_or_urls():
    deck = parse_slides(SAMPLE)
    orch = Orchestrator(FakeLLM(), TraceLogger("test_grounding"), 4000, search_fn=fake_search_ok)
    pkg = orch.run(deck, PlanRequest(duration=60, email="a@b.am"))
    real_urls = {r.url for r in fake_search_ok([])[0]}
    assert all(l["url"] in real_urls for l in pkg.links)       # index 42 hallucination dropped
    assert "[S77]" not in pkg.markdown and "[S99]" not in pkg.markdown
    assert all(99 not in c["slides"] for c in pkg.concepts["concepts"])
    assert "S5" in pkg.markdown and "general knowledge" in pkg.markdown


def test_failed_web_search_does_not_crash():
    deck = parse_slides(SAMPLE)
    orch = Orchestrator(FakeLLM(), TraceLogger("test_search_fail"), 4000, search_fn=fake_search_fail)
    pkg = orch.run(deck, PlanRequest(duration=75, email="a@b.am"))
    assert pkg.links == []
    assert "Web research failed" in pkg.research_note
    assert sum(s["minutes"] for s in pkg.plan["segments"]) == 75
    assert any("web research" in w for w in pkg.warnings)


def test_broken_llm_json_is_repaired():
    deck = parse_slides(SAMPLE)
    llm = FakeLLM(bad_json_first=True)
    orch = Orchestrator(llm, TraceLogger("test_json"), 4000, search_fn=fake_search_ok)
    pkg = orch.run(deck, PlanRequest(duration=90, email="a@b.am"))
    assert pkg.plan["segments"]


def test_extract_json_variants():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('<think>hmm</think> Here: {"a": [1, 2]} thanks') == {"a": [1, 2]}
    with pytest.raises(ValueError):
        extract_json("no json here")


@pytest.mark.parametrize("mins,total", [([10, 35, 25, 20, 10], 90), ([5, 5, 5], 60), ([30, 30, 30, 30], 45)])
def test_normalize_minutes(mins, total):
    segs = [{"minutes": m} for m in mins]
    normalize_minutes(segs, total)
    assert sum(s["minutes"] for s in segs) == total and all(s["minutes"] >= 1 for s in segs)


# ------------------------------------------------------------------ email
def test_email_validation_and_dry_run(tmp_path, monkeypatch):
    assert is_valid_email("prof@aua.am") and not is_valid_email("prof@") and not is_valid_email(None)
    with pytest.raises(EmailError):
        build_email("not-an-email", "s", "b")
    from config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "email_dry_run", True)
    d = build_email("prof@aua.am", "Lesson plan", "Dear Prof...", "plan.md", "# Plan")
    assert "To: prof@aua.am" in d.preview()
    res = send_email(d)
    assert res.startswith("DRY RUN") and list((tmp_path / "outbox").glob("*.eml"))


def test_bot_param_parsing():
    import bot
    assert bot.parse_param("duration", "90 min") == (90, None)
    assert bot.parse_param("duration", "abc")[1]
    assert bot.parse_param("language", "hy") == ("Armenian", None)
    assert bot.parse_param("email", "bad")[1]
    kv = bot.parse_kv_args(['duration=90', 'audience="3rd', 'year"', 'lang=bi', 'email=a@b.am'])
    assert kv == {"duration": "90", "audience": "3rd year", "language": "bi", "email": "a@b.am"}
