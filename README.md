# Agentic Telegram Teaching Assistant (AUA NLP homework)

A Telegram bot that takes lecture slides (PDF, or PPTX as a bonus), runs a **local LLM** (llama.cpp or vLLM), builds a lesson-planning package (summary with slide references, concept map, timed plan, exercises, recap), researches supporting links on the web, shows a preview, and **emails the package only after you approve it**.

```
Telegram ──> bot.py (session state machine) ──> agents/orchestrator.py
                                                   ├─ tools/slides.py      parse PDF/PPTX, chunk, BM25 retrieval, [S#] refs
                                                   ├─ tools/web_search.py  DuckDuckGo / Tavily, Wikipedia fallback
                                                   ├─ tools/email.py       SMTP, preview, dry-run
                                                   └─ tools/logger.py      JSONL traces, /status, trace_viewer.py
                                     llm_backend.py ──> llama.cpp server or vLLM (OpenAI-compatible /v1)
```

Workflow: `summarize (map-reduce) → concept map → retrieve → draft plan → web research → critique → revise → validate → email draft → preview → [Approve] → /send`

## Results (MacBook Air M4, 16 GB · llama.cpp · Qwen2.5-7B-Instruct Q4_K_M · 16k context)

Evaluated on a real lecture deck (`Lecture7_Adapters.pdf`, 60 slides). Full table: `eval/results_llamacpp.md`; full design and analysis: `docs/design_report.md`.

| Case | Result | Runtime |
|---|---|---|
| Functional (90 min, English) | ✅ timed plan sums to 90 min, 4 objectives, exercise, 4 real links, 0 invalid slide refs, critic 8/10 | 386 s |
| Bilingual Armenian/English (60 min) | ✅ complete package, 4 links, critic 8/10 | 448 s |
| Web search failure (simulated) | ✅ plan still produced, warning shown, no invented links | 359 s |
| Bad file (.txt, corrupted PDF) | ✅ rejected with a clear message | – |
| Invalid email | ✅ rejected before sending | – |

Sample generated package: [`examples/sample_output.md`](examples/sample_output.md).

---

## Step-by-step: how to run it

### 0. What you need
- Python **3.10+**
- A Telegram account
- For the LLM: about **8 GB of free RAM** for a 7B model at 4-bit (llama.cpp, CPU or Apple Silicon), **or** an NVIDIA GPU with 16 GB or more for vLLM. With 8 GB of RAM in total, use the 3B model below.
- Optional: a Gmail account with an App Password for real email sending

### 1. Get the code and install dependencies
```bash
cd agentic-teaching-bot
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Create the Telegram bot
1. In Telegram, open **@BotFather** and send `/newbot`.
2. Choose a name and a username (it must end in `bot`).
3. Copy the token it gives you (looks like `123456789:AA...`).
4. Optional: send `/setcommands` to BotFather, choose your bot and paste:
   ```
   start - Introduction and example
   help - Commands and limitations
   plan - Run the lesson-planning workflow
   research - Supporting web resources
   status - File, state and errors
   send - Email the approved package
   set - Change a parameter
   cancel - Reset the session
   ```

### 3. Start the local LLM server (pick ONE option)

**Option A: llama.cpp (CPU, Mac, or a small GPU). Recommended for most laptops.**
```bash
# install
brew install llama.cpp                 # macOS
# Windows: winget install llama.cpp    | Linux: download a release from github.com/ggml-org/llama.cpp/releases

# run (downloads Qwen2.5-7B-Instruct Q4_K_M, ~4.7 GB, on first start)
./scripts/run_llamacpp.sh
# low-RAM machine:
MODEL=Qwen/Qwen2.5-3B-Instruct-GGUF:Q4_K_M ./scripts/run_llamacpp.sh
```
On Windows (no bash), run the command directly:
```
llama-server -hf Qwen/Qwen2.5-7B-Instruct-GGUF:Q4_K_M --ctx-size 16384 --port 8080 -ngl 99 --jinja --alias local-model
```
The server listens on `http://localhost:8080/v1`.

**Option B: vLLM (Linux with an NVIDIA GPU)**
```bash
pip install vllm
./scripts/run_vllm.sh                                   # Qwen/Qwen2.5-7B-Instruct, port 8000
MODEL=Qwen/Qwen2.5-7B-Instruct-AWQ ./scripts/run_vllm.sh  # 4-bit, for 8–12 GB GPUs
```
The server listens on `http://localhost:8000/v1`.

Leave this terminal open. Check it works from a second terminal:
```bash
curl http://localhost:8080/v1/models      # or :8000 for vLLM
```

### 4. Configure `.env`
```bash
cp .env.example .env
```
Edit `.env`:
- `TELEGRAM_BOT_TOKEN`: the token from step 2.
- `LLM_BASE_URL`: `http://localhost:8080/v1` (llama.cpp) or `http://localhost:8000/v1` (vLLM). Keep `LLM_MODEL=local-model`, since both scripts register that alias.
- Email, either:
  - **real sending (Gmail):** turn on 2-Step Verification, create an App Password (Google Account → Security → App passwords), then set `SMTP_USER`, `SMTP_PASSWORD` (the 16-character app password) and `SMTP_FROM`. Leave `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`.
  - **testing without email:** set `EMAIL_DRY_RUN=true`. Messages are saved to `data/outbox/*.eml` instead of being sent.

Then check the LLM connection:
```bash
python llm_backend.py
```
It should print the served model and a hello message in English and Armenian.

### 5. Run the offline tests (no LLM, internet or Telegram needed)
```bash
pytest -q
```
You should see 14 tests pass. They cover parsing, retrieval, the full workflow with a scripted fake LLM, hallucinated slide numbers and URLs being removed, failed web search, broken LLM JSON, timing normalisation, email validation and dry-run, and bot argument parsing.

### 6. Start the bot
```bash
python bot.py
```
Then in Telegram, open your bot and:
1. `/start`
2. Upload a PDF of lecture slides (try `examples/sample_slides.pdf` first).
3. `/plan duration=90 audience="3rd-year CS students" lang=en email=you@example.com`
   You can also just type `/plan` and the bot will ask for anything missing. `lang` can be `en`, `hy` (Armenian) or `bi` (bilingual).
4. Wait about 1–5 minutes. The status message updates after each agent step.
5. Read the preview and the attached `.md` package, then tap **✅ Approve**, or **🔁 Revise** and type feedback (for example "more exercises, shorter intro").
6. Tap **📨 Send now**, or type `/send`.

Other commands: `/research [topic]`, `/status`, `/set email new@x.com`, `/cancel`, `/help`.

### 7. Run the evaluation and create the sample output
With the LLM server running:
```bash
python eval/run_eval.py --slides path/to/your_real_lecture.pdf --tag llamacpp
```
This writes:
- `eval/results_llamacpp.md`: a table with runtime, timing check, exercise, links, slide-reference coverage, critic score and failure cases
- `eval/output_<case>.md`: the generated package for each case
- `examples/sample_output.md`: the functional case (this is the "sample generated package" deliverable)

Bonus comparison of vLLM and llama.cpp: run it again with `--base-url http://localhost:8000/v1 --tag vllm` and compare the two results files.

Copy the numbers into `docs/design_report.md` (section 7).

### 8. Inspect agent traces (bonus dashboard)
```bash
python trace_viewer.py      # writes data/trace_dashboard.html, open it in a browser
```

### 9. Publish to GitHub
```bash
git init && git add . && git status     # make sure .env and data/ are NOT listed
git commit -m "Agentic Telegram teaching assistant"
git branch -M main
git remote add origin https://github.com/<you>/agentic-teaching-bot.git
git push -u origin main
```

### 10. Demo video checklist
Record: upload → `/plan` (show the progress updates) → preview + `.md` file → `/research` → Approve → `/send` → the email arriving in your inbox. Also show one failure: upload a `.txt` file, or type an invalid email.

---

## Troubleshooting
| Symptom | Fix |
|---|---|
| "The local LLM is not reachable" | Is the server terminal still running? Does `LLM_BASE_URL` end in `/v1`, with the right port (8080 for llama.cpp, 8000 for vLLM)? |
| Plan is slow | Use the 3B model, lower `MAX_CONTEXT_CHARS` (e.g. 6000), or use a GPU (`-ngl 99`). |
| Errors mentioning `response_format` | Set `LLM_JSON_MODE=false`. The code also retries without it automatically. |
| Web search always fails | DuckDuckGo rate-limits sometimes. Wait a minute, or set `SEARCH_PROVIDER=tavily` with a free `TAVILY_API_KEY`. The plan is still produced either way. |
| "SMTP login failed" | Gmail needs an **App Password**, not your normal password. |
| "couldn't extract any text" | The PDF is scanned images. Export it from PowerPoint or Google Slides as a PDF with text. |
| Armenian output quality is weak | 7B models write limited Armenian. Try `bi` (bilingual), or a larger model if you have the hardware. |

## Project layout
```
bot.py               Telegram UI + per-chat state machine
llm_backend.py       generate(messages, temperature, max_tokens) for vLLM/llama.cpp, JSON helpers
config.py            settings from environment variables
agents/orchestrator.py  multi-step workflow, validation, Markdown rendering
agents/prompts.py    every prompt
tools/slides.py      PDF/PPTX parsing, chunking, BM25 retrieval
tools/web_search.py  search providers + fallback
tools/email.py       SMTP sending, preview, dry-run
tools/logger.py      JSONL tracing + status summary
trace_viewer.py      HTML trace dashboard (bonus)
eval/run_eval.py     evaluation harness (5 cases)
tests/               offline pytest suite + FakeLLM
scripts/             server launch scripts, sample-slide generator
docs/design_report.md   design report
examples/            sample slides + sample output
```
