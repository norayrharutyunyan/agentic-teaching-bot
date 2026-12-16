"""All prompts in one place, so they can be inspected, versioned and discussed in the report.

Conventions shared by every prompt:
  * Slide references are written [S<n>]; web references [W<n>].
  * Structured steps return JSON (the backend enables JSON mode when the server supports it).
  * The model is told to stay grounded in the slides and to say so when it adds outside knowledge.
"""

SYSTEM = (
    "You are an experienced university teaching assistant who helps lecturers plan classes. "
    "You are precise, practical and honest. You ground statements in the provided lecture slides and "
    "cite them as [S<number>]. When you add general knowledge that is not in the slides, you mark it "
    "with (general knowledge). You never invent URLs, papers or quotes."
)


def lang_rule(language: str) -> str:
    if language.lower().startswith("bilingual"):
        return ("Write the text in both Armenian and English: Armenian first, then the English version "
                "in parentheses or on the next line. Keep JSON keys in English.")
    return f"Write all human-readable text in {language}. Keep JSON keys in English."


SUMMARIZE_BATCH = """Below are lecture slides (part {part} of {parts}). Each slide starts with its reference like [S3].

{slides}

Write 3-8 concise bullet points summarising the key content of THESE slides.
End every bullet with the slide references it comes from, e.g. "... [S3][S4]".
Output plain bullets starting with "- ", nothing else."""


SUMMARIZE_FINAL = """You are given bullet-point notes extracted from a lecture deck "{filename}" ({n_slides} slides).

{notes}

Return JSON with this exact schema:
{{
  "title": "short lecture title",
  "topic": "one-sentence description of the lecture topic",
  "summary": ["5-8 bullets, each ending with slide refs like [S2][S5]"]
}}
{lang}"""


CONCEPT_MAP = """Lecture topic: {topic}

Slide summary:
{summary}

Selected slide text:
{slides}

Identify the main concepts taught and the prerequisites students need. Return JSON:
{{
  "concepts": [{{"name": "...", "description": "one sentence", "slides": [slide numbers]}}],
  "prerequisites": [{{"name": "...", "why": "why it is needed"}}],
  "relations": [{{"from": "concept", "to": "concept", "type": "is part of | requires | contrasts with | example of"}}]
}}
Give 4-10 concepts, 2-6 prerequisites, and up to 8 relations. Use only slide numbers that exist (1-{n_slides}).
{lang}"""


PLAN = """Create a realistic lesson plan.

Lecture: {title}
Topic: {topic}
Audience: {audience}
Total duration: {duration} minutes
Extra instructions from the lecturer: {notes}

Concepts (with slides):
{concepts}

Prerequisites: {prereqs}

Relevant slide text (cite as [S<n>]):
{slides}

Return JSON with this exact schema:
{{
  "title": "...",
  "learning_objectives": ["3-5 measurable objectives starting with a verb (explain, compute, compare...)"],
  "segments": [
    {{"minutes": 10, "title": "...", "type": "intro|lecture|demo|discussion|exercise|recap",
      "description": "what the lecturer and students do; include a concrete example where useful",
      "slides": [slide numbers used]}}
  ],
  "exercises": [
    {{"title": "...", "task": "precise task statement students receive", "expected_answer": "short solution / what a good answer contains",
      "minutes": 10, "slides": [slide numbers]}}
  ],
  "examples": ["2-4 concrete examples or analogies to use in class, with slide refs if from slides"],
  "recap": ["3-5 key takeaways for the final recap"],
  "homework_or_assessment": "one short suggestion"
}}
Rules:
- The segment minutes MUST add up to exactly {duration}.
- Start with an intro/hook, end with a recap segment. Include at least one exercise segment; the exercises listed
  in "exercises" are what students do during those exercise segments.
- Pace realistically for {audience}: do not cover more than the time allows; avoid segments longer than 25 minutes
  of pure lecturing.
- Ground content in the slides and cite them. Mark anything not from the slides with (general knowledge).
{lang}"""


RESEARCH_QUERIES = """A lecturer is teaching "{title}" to {audience}.
Key concepts: {concepts}

Propose 3-4 web search queries that would find high-quality supporting material: one introductory
tutorial/explainer, one authoritative reference (documentation, textbook chapter, or seminal paper),
one visual/interactive resource or video, and optionally one set of exercises.
Queries must be in English, specific, 3-8 words each.
Return JSON: {{"queries": ["...", "..."]}}"""


RESEARCH_SELECT = """A lecturer is teaching "{title}" to {audience}. Key concepts: {concepts}

Here are real web search results (index, title, URL, snippet):
{results}

Choose the {k} most useful and trustworthy resources for preparing or teaching this lecture.
Prefer: university courses, official documentation, well-known textbooks/papers, reputable educational sites.
Avoid: SEO spam, paywalled content farms, unrelated pages, duplicates of the same content.
Return JSON:
{{"selected": [{{"index": <number from the list>, "type": "tutorial|reference|paper|video|interactive|exercises",
                 "justification": "one sentence on why it helps and which concept it supports"}}]}}
Only use indices from the list. Do not write URLs.
{lang}"""


CRITIC = """You are reviewing a lesson plan draft for quality before it is sent to a lecturer.

Audience: {audience}; required duration: {duration} minutes (current total: {total} minutes).

Slides available (summary with refs):
{summary}

Draft plan (JSON):
{plan}

Check: (1) Is the timing realistic for the content and audience? (2) Are objectives measurable and covered by
segments? (3) Are the exercises clear and solvable in the time given? (4) Is the content grounded in the slides
(slide refs present and plausible)? (5) Is anything confusing, missing (e.g. recap) or factually doubtful?

Return JSON:
{{
  "issues": ["specific, actionable problems; empty list if none"],
  "grounding": [{{"claim": "a short claim from the plan", "source": "S<n> | general knowledge | unsupported"}}],
  "score": <1-10 overall quality>
}}
List 3-6 grounding checks covering different parts of the plan."""


REVISE = """Revise the lesson plan to fix the reviewer's issues. Keep what already works.

Required total duration: {duration} minutes. Audience: {audience}.
Reviewer issues:
{issues}
{feedback}
Relevant slide text (cite as [S<n>]):
{slides}

Current plan (JSON):
{plan}

Return the complete revised plan as JSON with exactly the same schema as the current plan.
Segment minutes MUST add up to exactly {duration}.
{lang}"""


EMAIL_BODY = """Write a short, professional email to a lecturer that accompanies an attached lesson-planning package.

Lecture: {title}
Audience: {audience}
Duration: {duration} minutes
Learning objectives: {objectives}
Number of external resources: {n_links}

The email should: greet politely, state what is attached (lesson plan with timed segments, exercise(s),
supporting links), highlight 2-3 key points of the plan, and close politely. 120-200 words.
Sign as "AUA NLP Teaching Assistant Bot". Output only the email body text (no subject line).
{lang}"""
