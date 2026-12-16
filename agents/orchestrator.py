"""Agent orchestrator: an explicit, debuggable multi-step workflow (finite pipeline + revision loop).

    ingest -> summarize (map-reduce) -> concept map -> retrieve -> draft plan
           -> web research -> critique -> revise -> validate -> email draft -> render package

Every step is logged through TraceLogger, every step's output is stored on the
Package object, and failures in non-critical steps (web search, critique) degrade
gracefully instead of crashing the run.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from agents import prompts as P
from llm_backend import LLM, generate_json
from tools.logger import TraceLogger
from tools.slides import BM25Retriever, SlideDeck
from tools.web_search import SearchResult, multi_search

log = logging.getLogger(__name__)
Progress = Callable[[str], None]


@dataclass
class PlanRequest:
    duration: int = 90
    audience: str = "undergraduate students"
    language: str = "English"
    email: str | None = None
    notes: str = "none"


@dataclass
class Package:
    request: PlanRequest
    deck_name: str
    title: str = ""
    topic: str = ""
    summary: list[str] = field(default_factory=list)
    concepts: dict = field(default_factory=dict)
    plan: dict = field(default_factory=dict)
    links: list[dict] = field(default_factory=list)   # {n, title, url, type, justification, source}
    research_note: str = ""
    review: dict = field(default_factory=dict)
    email_subject: str = ""
    email_body: str = ""
    markdown: str = ""
    timings: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _msgs(user: str) -> list[dict]:
    return [{"role": "system", "content": P.SYSTEM}, {"role": "user", "content": user}]


def _as_list(x: Any) -> list:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


class Orchestrator:
    def __init__(self, llm: LLM, trace: TraceLogger, max_context_chars: int = 12000,
                 search_fn: Callable[[list[str]], tuple[list[SearchResult], list[str]]] = multi_search):
        self.llm = llm
        self.trace = trace
        self.max_chars = max_context_chars
        self.search_fn = search_fn

    # ------------------------------------------------------------------ public entry points
    def run(self, deck: SlideDeck, req: PlanRequest, progress: Progress | None = None) -> Package:
        progress = progress or (lambda m: None)
        pkg = Package(request=req, deck_name=deck.filename)
        t_start = time.perf_counter()
        self.trace.event("run", "start", file=deck.filename, slides=deck.n_slides, duration=req.duration,
                         audience=req.audience, language=req.language)
        retriever = BM25Retriever(deck.chunks)

        progress(f"📄 Summarising {deck.n_slides} slides…")
        self._step(pkg, "summarize", lambda: self.summarize(deck, req, pkg))

        progress("🧠 Building concept map…")
        self._step(pkg, "concept_map", lambda: self.concept_map(deck, req, pkg))

        progress("🗂 Drafting timed lesson plan…")
        self._step(pkg, "draft_plan", lambda: self.draft_plan(deck, retriever, req, pkg))

        progress("🌐 Researching supporting material online…")
        self._step(pkg, "web_research", lambda: self.research(pkg), critical=False)

        progress("🔍 Reviewing and revising the plan…")
        self._step(pkg, "critique", lambda: self.critique(pkg), critical=False)
        if pkg.review.get("issues"):
            self._step(pkg, "revise", lambda: self.revise(deck, retriever, pkg), critical=False)
        self._step(pkg, "validate", lambda: self.validate(deck, pkg))

        progress("✉️ Writing email draft…")
        self._step(pkg, "email_draft", lambda: self.email_draft(pkg), critical=False)
        pkg.markdown = render_markdown(pkg)
        pkg.timings["total"] = round(time.perf_counter() - t_start, 1)
        self.trace.event("run", "ok", pkg.timings["total"], warnings=pkg.warnings)
        return pkg

    def revise_with_feedback(self, deck: SlideDeck, pkg: Package, feedback: str) -> Package:
        """User clicked 'Revise' and typed feedback in Telegram."""
        retriever = BM25Retriever(deck.chunks)
        pkg.review = {"issues": [f"Lecturer feedback: {feedback}"]}
        self._step(pkg, "revise_user_feedback", lambda: self.revise(deck, retriever, pkg, feedback=feedback))
        self._step(pkg, "validate", lambda: self.validate(deck, pkg))
        self._step(pkg, "email_draft", lambda: self.email_draft(pkg), critical=False)
        pkg.markdown = render_markdown(pkg)
        return pkg

    def research_only(self, title: str, audience: str, concepts: list[str], language: str = "English",
                      k: int = 5) -> tuple[list[dict], str]:
        pkg = Package(request=PlanRequest(audience=audience, language=language), deck_name="")
        pkg.title = title
        pkg.concepts = {"concepts": [{"name": c} for c in concepts]}
        self._step(pkg, "web_research", lambda: self.research(pkg, k=k), critical=False)
        return pkg.links, pkg.research_note

    # ------------------------------------------------------------------ step runner
    def _step(self, pkg: Package, name: str, fn: Callable[[], None], critical: bool = True) -> None:
        t0 = time.perf_counter()
        try:
            with self.trace.step(name):
                fn()
        except Exception as e:
            if critical:
                raise
            pkg.warnings.append(f"{name} failed: {type(e).__name__}: {e}")
            log.exception("Non-critical step %s failed", name)
        finally:
            pkg.timings[name] = round(time.perf_counter() - t0, 1)

    # ------------------------------------------------------------------ steps
    def summarize(self, deck: SlideDeck, req: PlanRequest, pkg: Package) -> None:
        batches = deck.batches(self.max_chars)
        notes = []
        for i, b in enumerate(batches, 1):
            notes.append(self.llm.generate(
                _msgs(P.SUMMARIZE_BATCH.format(part=i, parts=len(batches), slides=b)),
                temperature=0.2, max_tokens=700))
        all_notes = "\n".join(notes)[: self.max_chars]
        data = generate_json(self.llm, _msgs(P.SUMMARIZE_FINAL.format(
            filename=deck.filename, n_slides=deck.n_slides, notes=all_notes, lang=P.lang_rule(req.language))),
            max_tokens=900,
            default={"title": deck.slides[0].title or deck.filename, "topic": "", "summary": notes})
        pkg.title = str(data.get("title") or deck.slides[0].title or deck.filename).strip()
        pkg.topic = str(data.get("topic") or "").strip()
        pkg.summary = [str(s) for s in _as_list(data.get("summary"))][:10]

    def concept_map(self, deck: SlideDeck, req: PlanRequest, pkg: Package) -> None:
        data = generate_json(self.llm, _msgs(P.CONCEPT_MAP.format(
            topic=f"{pkg.title} — {pkg.topic}", summary="\n".join(pkg.summary),
            slides=deck.as_text(max_chars=self.max_chars // 2), n_slides=deck.n_slides,
            lang=P.lang_rule(req.language))), max_tokens=1200,
            default={"concepts": [], "prerequisites": [], "relations": []})
        valid = set(range(1, deck.n_slides + 1))
        concepts = []
        for c in _as_list(data.get("concepts")):
            if isinstance(c, dict) and c.get("name"):
                c["slides"] = [s for s in _ints(c.get("slides")) if s in valid]
                concepts.append(c)
        pkg.concepts = {"concepts": concepts,
                        "prerequisites": [p for p in _as_list(data.get("prerequisites")) if isinstance(p, dict)],
                        "relations": [r for r in _as_list(data.get("relations")) if isinstance(r, dict)]}

    def _grounding_context(self, deck: SlideDeck, retriever: BM25Retriever, pkg: Package,
                           extra_query: str = "") -> str:
        """Retrieve the slides most relevant to the concepts (RAG) within the context budget."""
        wanted: list[int] = []
        for c in pkg.concepts.get("concepts", []):
            wanted += c.get("slides", [])
            wanted += retriever.relevant_slides(f"{c.get('name', '')} {c.get('description', '')}", k=2)
        if extra_query:
            wanted += retriever.relevant_slides(extra_query, k=4)
        wanted = sorted(set(wanted)) or [s.number for s in deck.slides]
        text = deck.as_text(max_chars=self.max_chars, slide_numbers=wanted)
        if len(text) < self.max_chars // 2:  # small deck: just include everything
            text = deck.as_text(max_chars=self.max_chars)
        return text

    def draft_plan(self, deck: SlideDeck, retriever: BM25Retriever, req: PlanRequest, pkg: Package) -> None:
        concepts = "\n".join(f"- {c['name']}: {c.get('description', '')} (slides {c.get('slides', [])})"
                             for c in pkg.concepts.get("concepts", [])) or "(not available)"
        prereqs = ", ".join(p.get("name", "") for p in pkg.concepts.get("prerequisites", [])) or "none listed"
        plan = generate_json(self.llm, _msgs(P.PLAN.format(
            title=pkg.title, topic=pkg.topic, audience=req.audience, duration=req.duration, notes=req.notes or "none",
            concepts=concepts, prereqs=prereqs, slides=self._grounding_context(deck, retriever, pkg, req.notes),
            lang=P.lang_rule(req.language))), temperature=0.4, max_tokens=2500)
        if not isinstance(plan, dict) or not plan.get("segments"):
            raise ValueError("The model did not return a plan with segments")
        pkg.plan = plan

    def research(self, pkg: Package, k: int = 4) -> None:
        req = pkg.request
        concept_names = [c.get("name", "") for c in pkg.concepts.get("concepts", [])][:8]
        q = generate_json(self.llm, _msgs(P.RESEARCH_QUERIES.format(
            title=pkg.title, audience=req.audience, concepts=", ".join(concept_names))),
            max_tokens=300, default={"queries": []})
        queries = [s for s in _as_list(q.get("queries") if isinstance(q, dict) else q) if isinstance(s, str)][:4]
        if not queries:
            queries = [f"{pkg.title} tutorial", f"{pkg.title} lecture notes"] + [f"{c} explained" for c in
                                                                                  concept_names[:2]]
        self.trace.event("search_queries", "ok", queries=queries)
        results, errors = self.search_fn(queries)
        if errors:
            self.trace.event("search_errors", "error" if not results else "ok", errors=errors[:5])
        if not results:
            pkg.links = []
            pkg.research_note = ("⚠️ Web research failed (" + "; ".join(errors[:2])[:300] +
                                 "). The plan is based on the slides only; re-run /research later.")
            pkg.warnings.append("web research returned no results")
            return
        results = results[:20]
        listing = "\n".join(f"{i}. {r.title} — {r.url}\n   {r.snippet[:220]}" for i, r in enumerate(results, 1))
        sel = generate_json(self.llm, _msgs(P.RESEARCH_SELECT.format(
            title=pkg.title, audience=req.audience, concepts=", ".join(concept_names), results=listing, k=k,
            lang=P.lang_rule(req.language))), max_tokens=900, default={"selected": []})
        chosen, used = [], set()
        for s in _as_list(sel.get("selected") if isinstance(sel, dict) else sel):
            if not isinstance(s, dict):
                continue
            idx = _ints([s.get("index")])
            if not idx or not (1 <= idx[0] <= len(results)) or idx[0] in used:
                continue  # model referred to a non-existent result -> drop it (no fake references)
            used.add(idx[0])
            r = results[idx[0] - 1]
            chosen.append({"title": r.title, "url": r.url, "type": s.get("type", "resource"),
                           "justification": s.get("justification", r.snippet[:160]), "source": r.source})
        # guarantee at least 3 links if we have them, using real snippets as justification
        for i, r in enumerate(results, 1):
            if len(chosen) >= 3:
                break
            if i not in used:
                used.add(i)
                chosen.append({"title": r.title, "url": r.url, "type": "resource",
                               "justification": f"Search snippet: {r.snippet[:160]}", "source": r.source})
        for n, c in enumerate(chosen, 1):
            c["n"] = n
        pkg.links = chosen
        if errors:
            pkg.research_note = f"Some searches failed ({len(errors)}); results come from the remaining ones."

    def critique(self, pkg: Package) -> None:
        total = _total_minutes(pkg.plan)
        review = generate_json(self.llm, _msgs(P.CRITIC.format(
            audience=pkg.request.audience, duration=pkg.request.duration, total=total,
            summary="\n".join(pkg.summary), plan=json.dumps(pkg.plan, ensure_ascii=False)[: self.max_chars])),
            temperature=0.1, max_tokens=1000, default={"issues": [], "grounding": []})
        if not isinstance(review, dict):
            review = {"issues": [], "grounding": []}
        issues = [str(i) for i in _as_list(review.get("issues")) if i]
        if total != pkg.request.duration:  # deterministic check the LLM may miss
            issues.append(f"Segment minutes add up to {total}, but the lecture is {pkg.request.duration} minutes.")
        if not pkg.plan.get("exercises"):
            issues.append("The plan has no exercise; add at least one concrete exercise with an expected answer.")
        review["issues"] = issues
        pkg.review = review
        self.trace.event("critique_result", "ok", n_issues=len(issues), score=review.get("score"))

    def revise(self, deck: SlideDeck, retriever: BM25Retriever, pkg: Package, feedback: str = "") -> None:
        req = pkg.request
        fb = f"\nLecturer feedback (highest priority): {feedback}\n" if feedback else ""
        new = generate_json(self.llm, _msgs(P.REVISE.format(
            duration=req.duration, audience=req.audience,
            issues="\n".join(f"- {i}" for i in pkg.review.get("issues", [])), feedback=fb,
            slides=self._grounding_context(deck, retriever, pkg, feedback), lang=P.lang_rule(req.language),
            plan=json.dumps(pkg.plan, ensure_ascii=False))), temperature=0.3, max_tokens=2500, default={})
        if isinstance(new, dict) and new.get("segments"):
            pkg.plan = new
        else:
            pkg.warnings.append("revision output was invalid; kept the draft plan")

    def validate(self, deck: SlideDeck, pkg: Package) -> None:
        """Deterministic guarantees that do not depend on the LLM behaving."""
        plan = pkg.plan
        valid = set(range(1, deck.n_slides + 1))
        segs = [s for s in _as_list(plan.get("segments")) if isinstance(s, dict)]
        for s in segs:
            s["minutes"] = max(1, (_ints([s.get("minutes")]) or [5])[0])
            s["slides"] = [n for n in _ints(s.get("slides")) if n in valid]
        normalize_minutes(segs, pkg.request.duration)
        plan["segments"] = segs
        for e in _as_list(plan.get("exercises")):
            if isinstance(e, dict):
                e["slides"] = [n for n in _ints(e.get("slides")) if n in valid]
        if not plan.get("exercises"):
            plan["exercises"] = [{"title": "Concept check", "task": "In pairs, explain the two most important "
                                  f"ideas of today's lecture on {pkg.title} and give one example of each.",
                                  "expected_answer": "Answers should match the recap points.", "minutes": 5,
                                  "slides": []}]
            pkg.warnings.append("no exercise produced by the model; inserted a generic one")
        plan["learning_objectives"] = [str(o) for o in _as_list(plan.get("learning_objectives"))] or [
            f"Explain the main ideas of {pkg.title}"]
        # remove references to slides that do not exist inside free text, e.g. [S99]
        pkg.plan = json.loads(re.sub(r"\[S(\d+)\]", lambda m: m.group(0) if int(m.group(1)) in valid else "",
                                     json.dumps(plan, ensure_ascii=False)))
        pkg.title = plan.get("title") or pkg.title

    def email_draft(self, pkg: Package) -> None:
        req = pkg.request
        pkg.email_subject = f"Lesson plan: {pkg.title} ({req.duration} min, {req.audience})"
        try:
            body = self.llm.generate(_msgs(P.EMAIL_BODY.format(
                title=pkg.title, audience=req.audience, duration=req.duration,
                objectives="; ".join(pkg.plan.get("learning_objectives", [])[:4]), n_links=len(pkg.links),
                lang=P.lang_rule(req.language))), temperature=0.4, max_tokens=500)
        except Exception:
            body = ""
        if len(body) < 40:
            body = (f"Dear colleague,\n\nPlease find attached a lesson-planning package for \"{pkg.title}\" "
                    f"({req.duration} minutes, {req.audience}). It contains learning objectives, a timed plan, "
                    f"exercises and {len(pkg.links)} supporting links.\n\nBest regards,\nAUA NLP Teaching Assistant Bot")
        pkg.email_body = body.strip()


# ---------------------------------------------------------------------- helpers
def _ints(xs: Any) -> list[int]:
    out = []
    for x in _as_list(xs):
        if isinstance(x, bool):
            continue
        if isinstance(x, (int, float)):
            out.append(int(x))
        elif isinstance(x, str):
            out += [int(m) for m in re.findall(r"\d+", x)]
    return out


def _total_minutes(plan: dict) -> int:
    return sum((_ints([s.get("minutes")]) or [0])[0] for s in _as_list(plan.get("segments")) if isinstance(s, dict))


def normalize_minutes(segments: list[dict], duration: int) -> None:
    """Scale segment minutes so they sum exactly to `duration` (largest-remainder rounding)."""
    if not segments:
        return
    total = sum(s["minutes"] for s in segments)
    if total == duration:
        return
    raw = [s["minutes"] * duration / total for s in segments]
    floors = [max(1, int(r)) for r in raw]
    diff = duration - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: -(raw[i] - int(raw[i])))
    i = 0
    while diff != 0 and order:
        j = order[i % len(order)]
        if diff > 0:
            floors[j] += 1
            diff -= 1
        elif floors[j] > 1:
            floors[j] -= 1
            diff += 1
        i += 1
        if i > 10 * len(order) + abs(diff) * 10:
            break
    for s, m in zip(segments, floors):
        s["minutes"] = m


def _refs(slides: list[int]) -> str:
    return "".join(f"[S{n}]" for n in slides)


def render_markdown(pkg: Package) -> str:
    req, plan = pkg.request, pkg.plan
    L = [f"# {pkg.title}", "",
         f"**Audience:** {req.audience}  ", f"**Duration:** {req.duration} minutes  ",
         f"**Language:** {req.language}  ", f"**Source slides:** {pkg.deck_name}", ""]
    if pkg.topic:
        L += [f"_{pkg.topic}_", ""]
    L += ["## Learning objectives"] + [f"{i}. {o}" for i, o in enumerate(plan.get("learning_objectives", []), 1)] + [""]
    concepts = pkg.concepts.get("concepts", [])
    if concepts:
        L += ["## Concept map", "| Concept | Description | Slides |", "|---|---|---|"]
        L += [f"| {c.get('name', '')} | {c.get('description', '')} | {_refs(c.get('slides', []))} |" for c in concepts]
        prereq = pkg.concepts.get("prerequisites", [])
        if prereq:
            L += ["", "**Prerequisites:** " + "; ".join(f"{p.get('name')} — {p.get('why', '')}" for p in prereq)]
        rels = pkg.concepts.get("relations", [])
        if rels:
            L += ["", "**Relations:** " + "; ".join(f"{r.get('from')} *{r.get('type')}* {r.get('to')}" for r in rels)]
        L += [""]
    L += ["## Timed plan", "| Time | Min | Segment | Activity | Slides |", "|---|---|---|---|---|"]
    t = 0
    for s in plan.get("segments", []):
        m = s.get("minutes", 0)
        desc = str(s.get("description", "")).replace("\n", " ").replace("|", "/")
        L.append(f"| {t:02d}–{t + m:02d} | {m} | **{s.get('title', '')}** ({s.get('type', '')}) | {desc} | "
                 f"{_refs(s.get('slides', []))} |")
        t += m
    L += [f"| | **{t}** | **Total** | | |", ""]
    L += ["## Exercises"]
    for i, e in enumerate(plan.get("exercises", []), 1):
        L += [f"### Exercise {i}: {e.get('title', '')} ({e.get('minutes', '?')} min) {_refs(e.get('slides', []))}",
              f"**Task:** {e.get('task', '')}", "", f"**Expected answer:** {e.get('expected_answer', '')}", ""]
    if plan.get("examples"):
        L += ["## Examples and analogies"] + [f"- {x}" for x in plan["examples"]] + [""]
    if plan.get("recap"):
        L += ["## Recap"] + [f"- {x}" for x in plan["recap"]] + [""]
    if plan.get("homework_or_assessment"):
        L += ["## Homework / assessment", str(plan["homework_or_assessment"]), ""]
    L += ["## Supporting resources"]
    if pkg.links:
        for l in pkg.links:
            L.append(f"- **[W{l['n']}] [{l['title']}]({l['url']})** ({l.get('type', '')}) — {l.get('justification', '')}")
    if pkg.research_note:
        L.append(f"\n{pkg.research_note}")
    L += [""]
    if pkg.summary:
        L += ["## Slide summary"] + [f"- {s}" for s in pkg.summary] + [""]
    g = pkg.review.get("grounding") if pkg.review else None
    if g:
        L += ["## Grounding check", "| Claim | Source |", "|---|---|"]
        L += [f"| {x.get('claim', '')} | {x.get('source', '')} |" for x in g if isinstance(x, dict)]
        L += [""]
    if pkg.review.get("issues"):
        L += ["## Reviewer notes (addressed in revision)"] + [f"- {i}" for i in pkg.review["issues"]] + [""]
    if pkg.warnings:
        L += ["## Warnings"] + [f"- {w}" for w in pkg.warnings] + [""]
    L += ["## Email body", "", pkg.email_body, "",
          f"---\n_Generated by the AUA NLP Agentic Teaching Assistant. Step timings (s): "
          f"{', '.join(f'{k}={v}' for k, v in pkg.timings.items())}_"]
    return "\n".join(L)
