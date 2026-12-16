# Evaluation results — llamacpp

- Date: 2026-12-16 11:02
- Backend: http://localhost:8080/v1 — local-model
- Slides: Lecture7_Adapters.pdf (60 slides)
- Machine: macOS-26.7.3-arm64-arm-64bit-Mach-O, arm

| Case | Pass | Runtime (s) | Minutes OK | Exercise | Objectives | Links | Slide refs (coverage) | Invalid refs | Critic score | Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| functional | ✅ | 386.1 | True | True | 4 | 4 | 24 (0.22) | 0 | 8 |  |
| bilingual | ✅ | 447.9 | True | True | 4 | 4 | 28 (0.1) | 0 | 8 |  |
| search_fail | ✅ | 359.0 | True | True | 5 | 0 | 87 (0.87) | 0 | 8 | web research returned no results |
| bad_file | ✅ | | | | | | | | | notes.txt: rejected — Unsupported file type '.txt'. Please send a PDF (or PPTX).; broken.pdf: rejected — Could not read this PDF (it may be corrupted): PdfStreamError |
| bad_email | ✅ | | | | | | | | | 'prof@@aua' is not a valid email address. |

## Step timings (seconds)

- **functional**: summarize=53.2, concept_map=53.1, draft_plan=92.3, web_research=40.0, critique=28.6, revise=105.9, validate=0.0, email_draft=13.2, total=386.1
- **bilingual**: summarize=47.7, concept_map=93.1, draft_plan=84.7, web_research=62.0, critique=25.8, revise=101.6, validate=0.0, email_draft=32.9, total=447.9
- **search_fail**: summarize=39.0, concept_map=53.1, draft_plan=102.8, web_research=4.3, critique=32.9, revise=113.9, validate=0.0, email_draft=12.8, total=359.0

Per-case outputs: `eval/output_<case>.md`. Traces: `data/logs/eval_*.jsonl` (open with `python trace_viewer.py`).