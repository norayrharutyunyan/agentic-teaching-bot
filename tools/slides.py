"""Tool 1: slide parsing + retrieval.

- PDF via pypdf (one page = one slide), PPTX via python-pptx (bonus).
- Each slide keeps its number so every downstream claim can cite [S<n>].
- Long slides are split into overlapping chunks; a small BM25 index
  (no external deps) retrieves the slides relevant to a query.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED = {".pdf", ".pptx"}


class SlideParseError(Exception):
    """Raised for unsupported, corrupted, encrypted or text-less files. Message is user-facing."""


@dataclass
class Slide:
    number: int
    title: str
    text: str

    @property
    def ref(self) -> str:
        return f"S{self.number}"


@dataclass
class Chunk:
    slide: int
    text: str


@dataclass
class SlideDeck:
    filename: str
    slides: list[Slide]
    chunks: list[Chunk] = field(default_factory=list)

    @property
    def n_slides(self) -> int:
        return len(self.slides)

    @property
    def total_chars(self) -> int:
        return sum(len(s.text) for s in self.slides)

    def as_text(self, max_chars: int | None = None, slide_numbers: list[int] | None = None) -> str:
        """Render slides as '[S3] Title\\ntext' blocks, optionally limited to a subset/char budget."""
        parts, used = [], 0
        for s in self.slides:
            if slide_numbers is not None and s.number not in slide_numbers:
                continue
            block = f"[{s.ref}] {s.title}\n{s.text}".strip()
            if max_chars is not None and used + len(block) > max_chars:
                remaining = max_chars - used
                if remaining > 200:
                    parts.append(block[:remaining] + " …")
                break
            parts.append(block)
            used += len(block) + 2
        return "\n\n".join(parts)

    def batches(self, max_chars: int) -> list[str]:
        """Split the deck into consecutive groups of slides that each fit in max_chars (for map-reduce)."""
        out, cur, size = [], [], 0
        for s in self.slides:
            block = f"[{s.ref}] {s.title}\n{s.text}".strip()[:max_chars]
            if cur and size + len(block) > max_chars:
                out.append("\n\n".join(cur))
                cur, size = [], 0
            cur.append(block)
            size += len(block) + 2
        if cur:
            out.append("\n\n".join(cur))
        return out


# ---------------------------------------------------------------- parsing
def _clean(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def _guess_title(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if 2 < len(line) < 120:
            return line
    return ""


def _parse_pdf(path: Path) -> list[Slide]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as e:
                raise SlideParseError("The PDF is password-protected. Please upload an unlocked version.") from e
        slides = []
        for i, page in enumerate(reader.pages, start=1):
            try:
                txt = _clean(page.extract_text() or "")
            except Exception:
                txt = ""
            slides.append(Slide(number=i, title=_guess_title(txt), text=txt))
        return slides
    except SlideParseError:
        raise
    except (PdfReadError, Exception) as e:
        raise SlideParseError(f"Could not read this PDF (it may be corrupted): {type(e).__name__}") from e


def _parse_pptx(path: Path) -> list[Slide]:
    from pptx import Presentation

    try:
        prs = Presentation(str(path))
    except Exception as e:
        raise SlideParseError(f"Could not read this PPTX (it may be corrupted): {type(e).__name__}") from e
    slides = []
    for i, slide in enumerate(prs.slides, start=1):
        title, lines = "", []
        if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
            title = slide.shapes.title.text_frame.text.strip()
        for shape in slide.shapes:
            if shape.has_text_frame:
                t = shape.text_frame.text.strip()
                if t and t != title:
                    lines.append(t)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    lines.append(" | ".join(c.text.strip() for c in row.cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"(Speaker notes) {notes}")
        txt = _clean("\n".join(([title] if title else []) + lines))
        slides.append(Slide(number=i, title=title or _guess_title(txt), text=txt))
    return slides


def chunk_slides(slides: list[Slide], max_chars: int = 800, overlap: int = 150) -> list[Chunk]:
    chunks = []
    for s in slides:
        if not s.text:
            continue
        if len(s.text) <= max_chars:
            chunks.append(Chunk(s.number, s.text))
            continue
        start = 0
        while start < len(s.text):
            chunks.append(Chunk(s.number, s.text[start:start + max_chars]))
            start += max_chars - overlap
    return chunks


def parse_slides(path: str | Path, original_name: str | None = None) -> SlideDeck:
    path = Path(path)
    name = original_name or path.name
    ext = Path(name).suffix.lower()
    if ext not in SUPPORTED:
        raise SlideParseError(f"Unsupported file type '{ext or 'unknown'}'. Please send a PDF (or PPTX).")
    if not path.exists() or path.stat().st_size == 0:
        raise SlideParseError("The file is empty.")
    slides = _parse_pdf(path) if ext == ".pdf" else _parse_pptx(path)
    if not slides:
        raise SlideParseError("No slides/pages found in the file.")
    non_empty = [s for s in slides if len(s.text) > 10]
    if not non_empty:
        raise SlideParseError(
            "I couldn't extract any text. The slides look like scanned images; "
            "please export them with selectable text (or run OCR first).")
    deck = SlideDeck(filename=name, slides=slides)
    deck.chunks = chunk_slides(slides)
    return deck


# ---------------------------------------------------------------- retrieval (BM25)
_TOKEN = re.compile(r"[\w԰-֏]+", re.UNICODE)  # keeps Armenian letters
_STOP = set("""a an the and or of to in on for with by is are was were be been this that these those it its as at
from we you they he she i our your their not but if then so than which what when where how can will do does
""".split())


def tokenize(text: str) -> list[str]:
    return [t for t in (m.group(0).lower() for m in _TOKEN.finditer(text)) if t not in _STOP and len(t) > 1]


class BM25Retriever:
    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75):
        self.chunks = chunks
        self.docs = [tokenize(c.text) for c in chunks]
        self.k1, self.b = k1, b
        self.avgdl = (sum(len(d) for d in self.docs) / len(self.docs)) if self.docs else 0.0
        df = Counter()
        for d in self.docs:
            df.update(set(d))
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in self.docs]

    def score(self, query: str) -> list[float]:
        q = tokenize(query)
        scores = []
        for tf, d in zip(self.tf, self.docs):
            s = 0.0
            for t in q:
                if t not in tf:
                    continue
                f = tf[t]
                s += self.idf.get(t, 0) * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * len(d) / (self.avgdl or 1)))
            scores.append(s)
        return scores

    def search(self, query: str, k: int = 5) -> list[tuple[Chunk, float]]:
        if not self.chunks:
            return []
        scored = sorted(zip(self.chunks, self.score(query)), key=lambda x: -x[1])
        return [(c, s) for c, s in scored[:k] if s > 0]

    def relevant_slides(self, query: str, k: int = 5) -> list[int]:
        seen: list[int] = []
        for c, _ in self.search(query, k=k * 2):
            if c.slide not in seen:
                seen.append(c.slide)
            if len(seen) >= k:
                break
        return sorted(seen)
