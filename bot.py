"""Telegram front-end for the Agentic Teaching Assistant.

Run:  python bot.py      (needs TELEGRAM_BOT_TOKEN in .env and a running local LLM server)

Session state machine (one per chat):

  IDLE --upload--> SLIDES_READY --/plan--> COLLECTING (asks missing params)
       --> RUNNING --> PREVIEW --[Approve]--> APPROVED --/send or [Send]--> SENT
                          |  ^
                 [Revise] v  | (feedback text)
                       AWAITING_FEEDBACK
"""
from __future__ import annotations

import asyncio
import logging
import shlex
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler,
                          filters)

from agents.orchestrator import Orchestrator, Package, PlanRequest
from config import settings
from llm_backend import LLMError, get_llm
from tools.email import EmailDraft, EmailError, build_email, is_valid_email, send_email
from tools.logger import TraceLogger
from tools.slides import SUPPORTED, SlideDeck, SlideParseError, parse_slides

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

TG_LIMIT = 4000
LANGS = {"en": "English", "english": "English", "hy": "Armenian", "am": "Armenian", "armenian": "Armenian",
         "հայերեն": "Armenian", "bi": "bilingual Armenian/English", "bilingual": "bilingual Armenian/English"}
PARAM_ORDER = ["duration", "audience", "language", "email"]
QUESTIONS = {
    "duration": "⏱ How long is the lecture, in minutes? (e.g. 90)",
    "audience": "👥 Who is the target audience? (e.g. 3rd-year CS undergraduates)",
    "language": "🌐 Output language? Reply en (English), hy (Armenian) or bi (bilingual).",
    "email": "📧 Which email address should receive the package?",
}


class State(str, Enum):
    IDLE = "idle"
    SLIDES_READY = "slides ready"
    COLLECTING = "collecting parameters"
    RUNNING = "running agent"
    PREVIEW = "waiting for your approval"
    AWAITING_FEEDBACK = "waiting for revision feedback"
    APPROVED = "approved, ready to send"
    SENT = "sent"


@dataclass
class Session:
    chat_id: int
    state: State = State.IDLE
    deck: SlideDeck | None = None
    file_path: Path | None = None
    params: dict = field(default_factory=dict)
    awaiting: str | None = None
    package: Package | None = None
    draft: EmailDraft | None = None
    approved: bool = False
    last_error: str | None = None
    trace: TraceLogger = None  # type: ignore
    history: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.trace = TraceLogger(f"chat{self.chat_id}_{int(time.time())}")

    def missing(self) -> list[str]:
        return [p for p in PARAM_ORDER if not self.params.get(p)]


SESSIONS: dict[int, Session] = {}


def get_session(chat_id: int) -> Session:
    if chat_id not in SESSIONS:
        SESSIONS[chat_id] = Session(chat_id)
    return SESSIONS[chat_id]


def clip(text: str, n: int = TG_LIMIT) -> str:
    return text if len(text) <= n else text[: n - 20] + "\n…(truncated)"


# --------------------------------------------------------------------------- parameter parsing
def parse_param(name: str, value: str) -> tuple[object | None, str | None]:
    """Returns (parsed_value, error_message)."""
    value = value.strip().strip('"\'\u201c\u201d\u2018\u2019\u00ab\u00bb')
    if name == "duration":
        digits = "".join(ch for ch in value if ch.isdigit())
        if not digits:
            return None, "Please give the duration as a number of minutes, e.g. 90."
        d = int(digits)
        if not 10 <= d <= 300:
            return None, "Duration should be between 10 and 300 minutes."
        return d, None
    if name == "language":
        lang = LANGS.get(value.lower())
        return (lang, None) if lang else (None, "Please reply en, hy or bi.")
    if name == "email":
        return (value, None) if is_valid_email(value) else (None, f"'{value}' doesn't look like a valid email.")
    if name == "audience":
        return (value, None) if len(value) >= 3 else (None, "Please describe the audience in a few words.")
    if name == "notes":
        return value, None
    return None, f"Unknown parameter '{name}'."


def parse_kv_args(args: list[str]) -> dict[str, str]:
    """/plan duration=90 audience="2nd year CS" lang=en email=a@b.com notes="focus on exercises" """
    text = " ".join(args)
    # macOS/iOS Telegram may auto-convert quotes to “smart quotes”; normalise them for shlex
    for a, b in (("\u201c", '"'), ("\u201d", '"'), ("\u201e", '"'), ("\u2018", "'"), ("\u2019", "'"), ("\u00ab", '"'), ("\u00bb", '"')):
        text = text.replace(a, b)
    try:
        parts = shlex.split(text)
    except ValueError:
        parts = text.split()
    out = {}
    aliases = {"lang": "language", "min": "duration", "minutes": "duration", "to": "email"}
    for p in parts:
        if "=" in p:
            k, v = p.split("=", 1)
            out[aliases.get(k.lower(), k.lower())] = v
    return out


# --------------------------------------------------------------------------- commands
HELP = """🤖 Agentic Teaching Assistant — commands

/start — introduction and example
/help — this message
/plan [duration=90 audience="..." lang=en|hy|bi email=you@x.com notes="..."] — run the lesson-planning workflow on the uploaded slides (asks for anything missing)
/research [topic] — compact list of supporting web resources (uses the slides' topic if no topic is given)
/status — uploaded file, current state, parameters, recent agent steps and errors
/send — email the latest APPROVED package
/set <param> <value> — change duration / audience / language / email / notes
/cancel — reset the session

Limitations: PDF or PPTX with selectable text (no OCR), max {mb} MB; one deck per session; runs on a local LLM so a full plan takes ~1–5 minutes; emails are sent only after you approve the preview."""


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    get_session(update.effective_chat.id)
    await update.message.reply_text(
        "👋 Hi! I'm a teaching assistant bot running on a local LLM.\n\n"
        "Send me your lecture slides (PDF, or PPTX) and I'll:\n"
        "1. summarise them with slide references,\n2. build a concept map,\n"
        "3. create a timed lesson plan with exercises,\n4. find supporting links online,\n"
        "5. show you a preview and email it only after you approve.\n\n"
        "Example:\n  1) upload lecture5.pdf\n"
        "  2) /plan duration=90 audience=\"3rd-year CS students\" lang=en email=prof@aua.am\n"
        "  3) tap ✅ Approve, then /send\n\nType /help for all commands.")


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP.format(mb=settings.max_file_mb))


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_chat.id)
    deck = (f"{s.deck.filename} — {s.deck.n_slides} slides, {s.deck.total_chars} chars" if s.deck else "none")
    params = ", ".join(f"{k}={v}" for k, v in s.params.items()) or "none"
    pkg = f"'{s.package.title}' ({'approved' if s.approved else 'not approved'})" if s.package else "none"
    msg = (f"📊 Status\nState: {s.state.value}\nFile: {deck}\nParameters: {params}\n"
           f"Missing: {', '.join(s.missing()) or 'nothing'}\nPackage: {pkg}\n"
           f"Email: {'SMTP configured' if settings.email_configured and not settings.email_dry_run else 'DRY-RUN mode'}\n"
           f"LLM: {settings.llm_backend} @ {settings.llm_base_url} ({settings.llm_model})\n"
           f"Last error: {s.last_error or 'none'}\n\nRecent agent steps:\n{s.trace.summary()}")
    if s.package and s.package.warnings:
        msg += "\n\nWarnings:\n" + "\n".join(f"⚠️ {w}" for w in s.package.warnings)
    await update.message.reply_text(clip(msg))


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    SESSIONS.pop(update.effective_chat.id, None)
    await update.message.reply_text("Session reset. Send new slides whenever you're ready.")


async def set_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_chat.id)
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /set <duration|audience|language|email|notes> <value>")
        return
    name = {"lang": "language"}.get(context.args[0].lower(), context.args[0].lower())
    val, err = parse_param(name, " ".join(context.args[1:]))
    if err:
        await update.message.reply_text("❌ " + err)
        return
    s.params[name] = val
    if name == "email" and s.package:  # keep the draft in sync
        s.draft = build_email(val, s.package.email_subject, s.package.email_body,
                              _md_name(s.package), s.package.markdown)
    await update.message.reply_text(f"✅ {name} = {val}")


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_chat.id)
    doc = update.message.document
    name = doc.file_name or "slides"
    ext = Path(name).suffix.lower()
    if s.state == State.RUNNING:
        await update.message.reply_text("⏳ I'm still working on the previous request; please wait.")
        return
    if ext not in SUPPORTED:
        s.last_error = f"unsupported file {name}"
        s.trace.event("upload", "error", error=f"unsupported type {ext}", file=name)
        await update.message.reply_text(f"❌ '{name}' is not supported. Please send a PDF (preferred) or PPTX.")
        return
    if doc.file_size and doc.file_size > settings.max_file_mb * 1024 * 1024:
        s.last_error = "file too large"
        await update.message.reply_text(f"❌ File is larger than {settings.max_file_mb} MB.")
        return
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
    dest = settings.uploads_dir / f"{update.effective_chat.id}_{int(time.time())}{ext}"
    try:
        f = await doc.get_file()
        await f.download_to_drive(custom_path=str(dest))
        with s.trace.step("parse_slides", file=name):
            deck = await asyncio.to_thread(parse_slides, dest, name)
    except SlideParseError as e:
        s.last_error = str(e)
        await update.message.reply_text(f"❌ {e}")
        return
    except Exception as e:
        s.last_error = f"{type(e).__name__}: {e}"
        log.exception("upload failed")
        await update.message.reply_text("❌ Could not download or read the file. Please try again.")
        return
    s.deck, s.file_path, s.package, s.draft, s.approved = deck, dest, None, None, False
    s.state, s.last_error = State.SLIDES_READY, None
    empty = [sl.number for sl in deck.slides if len(sl.text) < 10]
    titles = "\n".join(f"  [S{sl.number}] {sl.title[:60]}" for sl in deck.slides[:8] if sl.title)
    note = f"\n⚠️ {len(empty)} slide(s) had no extractable text (images only?): {empty[:10]}" if empty else ""
    await update.message.reply_text(
        f"✅ Parsed '{name}': {deck.n_slides} slides, {len(deck.chunks)} chunks.\n{titles}{note}\n\n"
        "Now run /plan (you can pass duration=, audience=, lang=, email=) and I'll ask for anything missing.")


async def plan_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_chat.id)
    if s.state == State.RUNNING:
        await update.message.reply_text("⏳ Already running — check /status.")
        return
    if not s.deck:
        await update.message.reply_text("📎 Please upload lecture slides (PDF or PPTX) first.")
        return
    errors = []
    for k, v in parse_kv_args(context.args).items():
        val, err = parse_param(k, v)
        if err:
            errors.append(err)
        else:
            s.params[k] = val
    if errors:
        await update.message.reply_text("⚠️ " + "\n".join(errors))
    await ask_next_or_run(update, context, s)


async def ask_next_or_run(update: Update, context: ContextTypes.DEFAULT_TYPE, s: Session) -> None:
    missing = s.missing()
    if missing:
        s.state, s.awaiting = State.COLLECTING, missing[0]
        await context.bot.send_message(s.chat_id, QUESTIONS[missing[0]])
        return
    s.awaiting = None
    await run_agent(context, s)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_chat.id)
    text = (update.message.text or "").strip()
    if s.state == State.COLLECTING and s.awaiting:
        val, err = parse_param(s.awaiting, text)
        if err:
            await update.message.reply_text("❌ " + err + "\n" + QUESTIONS[s.awaiting])
            return
        s.params[s.awaiting] = val
        await ask_next_or_run(update, context, s)
        return
    if s.state == State.AWAITING_FEEDBACK and s.package and s.deck:
        await revise_package(context, s, text)
        return
    if s.state == State.RUNNING:
        await update.message.reply_text("⏳ Working on it… use /status to see progress.")
        return
    await update.message.reply_text("Send me slides (PDF/PPTX) or use /help to see the commands.")


async def run_agent(context: ContextTypes.DEFAULT_TYPE, s: Session) -> None:
    s.state, s.approved, s.last_error = State.RUNNING, False, None
    req = PlanRequest(duration=s.params["duration"], audience=s.params["audience"],
                      language=s.params["language"], email=s.params["email"], notes=s.params.get("notes", "none"))
    status_msg = await context.bot.send_message(s.chat_id, "🚀 Starting the agent workflow…")
    loop = asyncio.get_running_loop()
    lines: list[str] = []

    def progress(m: str) -> None:  # called from the worker thread
        lines.append(m)
        asyncio.run_coroutine_threadsafe(
            status_msg.edit_text("🚀 Agent workflow\n" + "\n".join(lines)), loop)

    orch = Orchestrator(get_llm(), s.trace, settings.max_context_chars)
    try:
        pkg = await asyncio.to_thread(orch.run, s.deck, req, progress)
    except LLMError as e:
        s.state, s.last_error = State.SLIDES_READY, str(e)
        await context.bot.send_message(
            s.chat_id, f"❌ The local LLM is not reachable or failed:\n{e}\n\n"
                       f"Check that the server is running at {settings.llm_base_url}, then /plan again.")
        return
    except Exception as e:
        log.exception("agent failed")
        s.state, s.last_error = State.SLIDES_READY, f"{type(e).__name__}: {e}"
        await context.bot.send_message(s.chat_id, f"❌ The workflow failed: {s.last_error}\nTry /plan again.")
        return
    await present_preview(context, s, pkg)


async def revise_package(context: ContextTypes.DEFAULT_TYPE, s: Session, feedback: str) -> None:
    s.state = State.RUNNING
    await context.bot.send_message(s.chat_id, "🔁 Revising the plan with your feedback…")
    orch = Orchestrator(get_llm(), s.trace, settings.max_context_chars)
    try:
        pkg = await asyncio.to_thread(orch.revise_with_feedback, s.deck, s.package, feedback)
    except Exception as e:
        s.state, s.last_error = State.PREVIEW, f"{type(e).__name__}: {e}"
        await context.bot.send_message(s.chat_id, f"❌ Revision failed: {s.last_error}. The previous preview is kept.")
        return
    await present_preview(context, s, pkg)


def _md_name(pkg: Package) -> str:
    safe = "".join(c if c.isalnum() or c in " -_" else "" for c in pkg.title)[:50].strip().replace(" ", "_")
    return f"lesson_plan_{safe or 'lecture'}.md"


def preview_text(pkg: Package) -> str:
    p = pkg.plan
    lines = [f"📘 {pkg.title}", f"{pkg.request.audience} · {pkg.request.duration} min · {pkg.request.language}", "",
             "🎯 Objectives:"] + [f"• {o}" for o in p.get("learning_objectives", [])][:5] + ["", "🕒 Plan:"]
    t = 0
    for sg in p.get("segments", []):
        refs = "".join(f"[S{n}]" for n in sg.get("slides", [])[:4])
        lines.append(f"{t:>3}–{t + sg['minutes']:<3} {sg.get('title', '')} ({sg.get('type', '')}) {refs}")
        t += sg["minutes"]
    ex = p.get("exercises", [])
    if ex:
        lines += ["", f"✍️ Exercise: {ex[0].get('title', '')} — {str(ex[0].get('task', ''))[:250]}"]
    lines += ["", "🔗 Links:"] + [f"[W{l['n']}] {l['title'][:70]}\n    {l['url']}" for l in pkg.links[:6]]
    if pkg.research_note:
        lines.append(pkg.research_note)
    if pkg.warnings:
        lines += ["", "⚠️ " + "; ".join(pkg.warnings)[:400]]
    lines.append(f"\n⏱ Generated in {pkg.timings.get('total', '?')} s")
    return "\n".join(lines)


async def present_preview(context: ContextTypes.DEFAULT_TYPE, s: Session, pkg: Package) -> None:
    s.package, s.approved = pkg, False
    out = settings.outputs_dir / f"{s.chat_id}_{int(time.time())}_{_md_name(pkg)}"
    out.write_text(pkg.markdown, encoding="utf-8")
    s.draft = build_email(s.params["email"], pkg.email_subject, pkg.email_body, _md_name(pkg), pkg.markdown)
    await context.bot.send_message(s.chat_id, clip(preview_text(pkg)))
    with out.open("rb") as fh:
        await context.bot.send_document(s.chat_id, fh, filename=_md_name(pkg),
                                        caption="Full teaching package (Markdown) — this file is attached to the email.")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Approve", callback_data="approve"),
                                InlineKeyboardButton("🔁 Revise", callback_data="revise"),
                                InlineKeyboardButton("❌ Discard", callback_data="discard")]])
    await context.bot.send_message(s.chat_id, clip("📧 EMAIL PREVIEW (not sent yet)\n\n" + s.draft.preview()),
                                   reply_markup=kb)
    s.state = State.PREVIEW


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    s = get_session(q.message.chat_id)
    if not s.package:
        await q.edit_message_reply_markup(None)
        await context.bot.send_message(s.chat_id, "This preview has expired. Run /plan again.")
        return
    if q.data == "approve":
        s.approved, s.state = True, State.APPROVED
        s.trace.event("user_approval", "ok", title=s.package.title)
        await q.edit_message_reply_markup(InlineKeyboardMarkup(
            [[InlineKeyboardButton("📨 Send now", callback_data="send")]]))
        await context.bot.send_message(s.chat_id, "✅ Approved. Tap 📨 Send now or use /send to email it.")
    elif q.data == "revise":
        s.state = State.AWAITING_FEEDBACK
        await q.edit_message_reply_markup(None)
        await context.bot.send_message(
            s.chat_id, "✏️ What should I change? (e.g. 'more exercises, less theory, shorten the intro')")
    elif q.data == "discard":
        s.package, s.draft, s.approved, s.state = None, None, False, State.SLIDES_READY
        await q.edit_message_reply_markup(None)
        await context.bot.send_message(s.chat_id, "🗑 Discarded. Run /plan to generate a new one.")
    elif q.data == "send":
        await q.edit_message_reply_markup(None)
        await do_send(context, s)


async def send_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await do_send(context, get_session(update.effective_chat.id))


async def do_send(context: ContextTypes.DEFAULT_TYPE, s: Session) -> None:
    if not s.package or not s.draft:
        await context.bot.send_message(s.chat_id, "There is no package yet. Upload slides and run /plan.")
        return
    if not s.approved:
        await context.bot.send_message(s.chat_id, "⚠️ Please approve the preview first (✅ Approve button).")
        return
    if not is_valid_email(s.draft.to):
        await context.bot.send_message(s.chat_id, "📧 No valid recipient. Use /set email you@example.com")
        return
    try:
        with s.trace.step("send_email", to=s.draft.to):
            result = await asyncio.to_thread(send_email, s.draft)
    except EmailError as e:
        s.last_error = str(e)
        await context.bot.send_message(s.chat_id, f"❌ {e}\nThe package is kept; fix the issue and /send again.")
        return
    s.state = State.SENT
    await context.bot.send_message(s.chat_id, f"📨 {result}")


async def research_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_chat.id)
    topic = " ".join(context.args).strip()
    concepts: list[str] = []
    if not topic and s.package:
        topic = s.package.title
        concepts = [c.get("name", "") for c in s.package.concepts.get("concepts", [])][:6]
    elif not topic and s.deck:
        topic = next((sl.title for sl in s.deck.slides if sl.title), s.deck.filename)
    if not topic:
        await update.message.reply_text("Usage: /research <topic>, or upload slides first.")
        return
    await update.message.reply_text(f"🌐 Searching for resources on: {topic}…")
    orch = Orchestrator(get_llm(), s.trace, settings.max_context_chars)
    try:
        links, note = await asyncio.to_thread(orch.research_only, topic,
                                              s.params.get("audience", "university students"),
                                              concepts or [topic], s.params.get("language", "English"), 5)
    except Exception as e:
        s.last_error = f"{type(e).__name__}: {e}"
        await update.message.reply_text(f"❌ Research failed: {s.last_error}")
        return
    if not links:
        await update.message.reply_text(note or "No resources found. Try a more specific topic.")
        return
    msg = "\n\n".join(f"[W{l['n']}] {l['title']}\n{l['url']}\n→ {l['justification']}" for l in links)
    await update.message.reply_text(clip(f"🔗 Resources for '{topic}':\n\n{msg}\n\n{note}".strip()),
                                    disable_web_page_preview=True)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("Unhandled error", exc_info=context.error)
    if isinstance(update, Update) and update.effective_chat:
        try:
            await context.bot.send_message(update.effective_chat.id,
                                           "⚠️ Something went wrong, but I'm still running. Check /status.")
        except Exception:
            pass


def main() -> None:
    if not settings.telegram_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing. Copy .env.example to .env and fill it in.")
    try:
        log.info("LLM server %s serves: %s", settings.llm_base_url, get_llm().health())
    except Exception as e:
        log.warning("LLM server not reachable yet (%s). The bot will start anyway.", e)
    app = Application.builder().token(settings.telegram_token).concurrent_updates(True).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("plan", plan_cmd))
    app.add_handler(CommandHandler("research", research_cmd))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("send", send_cmd))
    app.add_handler(CommandHandler("set", set_cmd))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(on_error)
    log.info("Bot started. Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
