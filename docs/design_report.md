# Design Report: Agentic Telegram Teaching Assistant

**Course:** Natural Language Processing, AUA · **Author:** Norayr Harutyunyan · **Repository:** see submission link

## 1. Problem and goals
Lecturers often have slides but no ready teaching plan. The bot turns a slide deck into a package a lecturer can use straight away: learning objectives, a timed plan, exercises with expected answers, a recap, and vetted external links, delivered by email after the lecturer approves it. The design aims for **reliability and debuggability on a small local model**, not maximum model size.

## 2. Architecture
```
Telegram Bot API ─> bot.py: per-chat Session (state machine) ─> Orchestrator (agents/orchestrator.py)
                                                                   ├─ Slide parser / BM25 retriever (tools/slides.py)
                                                                   ├─ Web search (tools/web_search.py)
                                                                   ├─ Email sender (tools/email.py)
                                                                   └─ Logger / status (tools/logger.py)
                     llm_backend.py: generate(messages, temperature, max_tokens) ─> llama.cpp or vLLM (/v1)
```
**Session state machine (bot.py):** `IDLE → SLIDES_READY → COLLECTING → RUNNING → PREVIEW ⇄ AWAITING_FEEDBACK → APPROVED → SENT`. The email can only be sent from `APPROVED`, which is reached only through the explicit **Approve** button. Long LLM work runs in a worker thread (`asyncio.to_thread`) with `concurrent_updates`, so `/status` still answers while a plan is being generated.

**Why a custom pipeline instead of LangGraph or ReAct:** the task has a known order of steps. A fixed pipeline with one critique→revise loop is easier to debug, makes fewer LLM calls (about 8–10 per plan), and does not depend on a 7B model choosing tools reliably, which is the main way ReAct loops fail with small models. The "agentic" parts are tool use (retrieval, search, email), state, self-critique and revision, and a human-in-the-loop revision turn.

## 3. Agent workflow
| Step | What happens | Robustness |
|---|---|---|
| Ingest | pypdf / python-pptx, one page = one slide `[S#]`; speaker notes and tables included for PPTX; slides chunked (800 chars, 150 overlap) | Clear errors for wrong type, empty, corrupted, encrypted or scanned files |
| Summarize | Map-reduce: slide batches within `MAX_CONTEXT_CHARS` → bullet notes with refs → JSON title/topic/summary | Works for long decks on small context windows |
| Concept map | JSON: concepts (with slides), prerequisites, relations | Slide numbers checked against the deck |
| Retrieve (RAG) | BM25 over chunks for each concept, plus slides the concepts cite; the slide budget is enforced | Small decks are passed whole |
| Draft plan | JSON: objectives, segments (minutes, type, slides), exercises with expected answers, examples, recap | Rejected if there are no segments |
| Web research | LLM writes 3–4 queries → real search → LLM **picks by index** and justifies | URLs come only from search results; invalid indices are dropped; at least 3 links are guaranteed when results exist; a search failure becomes a warning |
| Critique | LLM reviewer: timing, objectives, exercises, grounding (claim → `S#` / general knowledge / unsupported), score | Deterministic checks are added (minutes total, missing exercise) |
| Revise | Rewrites the plan to fix the issues; also used for lecturer feedback from Telegram | Draft kept if the output is invalid |
| Validate | Code (not the LLM) makes the minutes add up exactly to the duration (largest-remainder rounding), removes non-existent `[S#]` refs, inserts a fallback exercise | Guarantees the structural requirements |
| Email | LLM writes a 120–200 word professional body; the subject is templated; Markdown package attached | Template fallback |

## 4. Local LLM backend and model choice
- **Interface:** `llm_backend.generate(messages, temperature, max_tokens)`, an OpenAI client pointed at `LLM_BASE_URL`. vLLM and llama.cpp share the `/v1/chat/completions` API, so switching backend is a one-line `.env` change. JSON steps request `response_format={"type":"json_object"}` (grammar-constrained decoding in both servers), with an automatic retry without it, a tolerant JSON extractor (code fences, `<think>` blocks) and one self-repair call.
- **Model:** Qwen2.5-7B-Instruct. It follows JSON instructions well at 7B, has a 32k native context, a permissive license, and better multilingual coverage than most models of the same size. Qwen2.5-3B-Instruct is the low-RAM fallback.
- **Exact configuration used:** `./scripts/run_llamacpp.sh`, i.e. `llama-server -hf Qwen/Qwen2.5-7B-Instruct-GGUF:Q4_K_M --ctx-size 16384 --port 8080 -ngl 99 --jinja --alias local-model` · llama.cpp version 1.1.1 (build 12977) · quantization Q4_K_M · context 16,384 tokens · `MAX_CONTEXT_CHARS=12000` · hardware: MacBook Air M4, 16 GB unified memory, macOS 26.7.3, all layers offloaded to the GPU via Metal.
- A cloud model is **not** used in the submitted system.

## 5. Prompts
All prompts are in `agents/prompts.py`. Design choices:
- One system prompt sets the role, the citation convention `[S#]`, "mark outside knowledge as (general knowledge)", and "never invent URLs".
- Explicit JSON schemas are written inside the prompt; for the timing-critical step the constraint is stated ("minutes MUST add up to N") **and** enforced in code.
- Pacing rules (intro hook, at least one exercise, recap, no lecture segment over 25 minutes) encode basic teaching practice.
- The language rule is the same for every step (English, Armenian, or bilingual), and JSON keys always stay in English.
- Low temperature (0.1–0.2) for extraction and critique; 0.3–0.4 for plan writing.

## 6. Tools
1. **Slides** (`parse_slides`, `BM25Retriever`): no extra dependencies; the tokenizer keeps Armenian script.
2. **Web search** (`web_search`, `multi_search`): DuckDuckGo (no key) or Tavily, with Wikipedia as fallback; results de-duplicated by URL; never raises inside the workflow.
3. **Email** (`build_email`, `send_email`): STARTTLS/SSL SMTP; credentials only from the environment; address validation; `EMAIL_DRY_RUN` writes `.eml` files.
4. **Logging/status** (`TraceLogger`): JSONL event per step with duration and errors; `/status` shows the last steps; `trace_viewer.py` renders an HTML dashboard.

## 7. Evaluation
**Offline tests** (`pytest -q`, 14 tests, scripted FakeLLM): functional end-to-end, grounding (fake slide numbers and a hallucinated result index removed), failed web search, broken JSON repair, timing normalisation, bad files, email validation and dry-run, bot argument parsing.

**Live evaluation** (`eval/run_eval.py`, 2026-12-16, real lecture deck `Lecture7_Adapters.pdf`, 60 slides, audience "3rd-year computer science undergraduates"):

| Case | Expected behaviour | Result | Runtime |
|---|---|---|---|
| 1. Functional (90 min, EN) | complete package, ≥3 real links, minutes = 90 | ✅ 4 objectives, exercise present, minutes = 90, 4 links, 24 slide refs, 0 invalid refs, critic score 8/10 | 386 s |
| 2. Bilingual (60 min, HY/EN) | complete package in both languages | ✅ 4 objectives, exercise, minutes = 60, 4 links, 28 slide refs, 0 invalid, critic 8/10 | 448 s |
| 3. Web search fails (simulated) | plan still produced; warning shown; no links invented | ✅ 0 links, warning in package, minutes = 75, 87 slide refs, critic 8/10 | 359 s |
| 4. Bad file (.txt, corrupted PDF) | rejected with a clear message, bot keeps running | ✅ both rejected ("Unsupported file type", "Could not read this PDF") | – |
| 5. Invalid email | rejected before sending | ✅ "'prof@@aua' is not a valid email address." | – |

All 5 cases passed. The full workflow was also tested by hand through Telegram (upload → /plan → preview → Approve → /send), and real email delivery through Gmail SMTP worked.

**Step timings (seconds, functional case):** summarize 53.2 · concept_map 53.1 · draft_plan 92.3 · web_research 40.0 · critique 28.6 · revise 105.9 · validate 0.0 · email_draft 13.2 · **total 386.1**.

**Grounding:** every slide reference the model produced pointed to a real slide (0 invalid refs in all three runs). The package's "Grounding check" table ties claims to slides; for example "LoRA is a specific adapter technique" → S12, S13 and "Standard fine-tuning updates all parameters" → S6, S7, S45. All links come from real search results (DuckDuckGo, with Wikipedia as fallback). Slide coverage was low on this 60-slide deck (0.22 in the functional run, 0.10 bilingual): a 90-minute plan cites a subset of the slides, concentrated on adapters, LoRA and prompting.

**Latency note:** on a MacBook Air M4 (16 GB, Metal, Qwen2.5-7B Q4_K_M) a full plan for a 60-slide deck takes about 6–7.5 minutes. The slowest steps are revise (~105 s) and draft_plan (~90 s), which generate the longest JSON outputs. The bilingual run is ~16% slower because every text field is produced in two languages. The laptop is fanless, so sustained runs are thermally throttled; this was harmless but adds time.

**vLLM vs llama.cpp:** not done. vLLM needs an NVIDIA GPU, and the development machine is Apple Silicon.

## 8. Limitations and future work
- No OCR: image-only slides are rejected. Diagrams and formulas rendered as images are not seen.
- BM25 is lexical; synonyms are missed. Dense embeddings (e.g. multilingual-e5) would help for paraphrased content.
- Search quality depends on DuckDuckGo results; the LLM judges trustworthiness from title and snippet only, without opening the page.
- Armenian generation quality of 7B models is limited; bilingual mode is a pragmatic compromise.
- Sessions are kept in memory, so restarting the bot loses state (generated packages remain in `data/outputs/`).
- The critic is the same model as the writer, so it shares the writer's blind spots; deterministic checks cover the structural part only.
- Link quality varies: in the functional run the 4th link was a general Wikipedia glossary page, and its justification overstated how much it covers LoRA. The model judges pages by title and snippet only. DuckDuckGo also occasionally returned "No results found" for a query.
- The grounding table sometimes lists several slides for one claim, which renders as extra table columns in Markdown (cosmetic).
- Runtime (6–7.5 min per plan on the laptop) is acceptable for planning but too slow for interactive chat; a smaller model or a GPU server would reduce it.
- On macOS, Python could not verify Gmail's TLS certificate by default; this was fixed by using the `certifi` CA bundle in the SMTP connection.

## 9. Sources and acknowledgements
- Inspiration: ArmLLM agents materials, https://github.com/osoblanco/ArmLLM/tree/main/2025/Agents
- Libraries: python-telegram-bot, openai (client), pypdf, python-pptx, ddgs, reportlab; llama.cpp; vLLM; Qwen2.5 models.
- BM25: Robertson & Zaragoza, "The Probabilistic Relevance Framework: BM25 and Beyond" (2009).
- **AI assistance:** The code, prompts and first draft of this report were generated with an AI assistant (Claude, Anthropic). I chose the model and backend (Qwen2.5-7B-Instruct on llama.cpp), reviewed the code, set up and ran the whole system on my machine, tested it end to end through Telegram, diagnosed and fixed the SMTP certificate issue, and ran the evaluation on my own lecture slides. The results reported above come from those runs.
