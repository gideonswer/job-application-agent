"""The agent loop.

The model decides which tool to call next. We run the tool, append the result to the
conversation and ask again, until the model calls `submit_report` or the step budget
runs out. Every step is yielded as an event so the UI can show progress live.
"""

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from openai import AsyncOpenAI

from . import tools
from .config import Provider, settings
from .prompts import NUDGE, SYSTEM_PROMPT, user_message

log = logging.getLogger("dossier.agent")

IMPORTANCE_WEIGHT = {"required": 2, "preferred": 1}


class AgentError(RuntimeError):
    pass


# ---------------------------------------------------------------- model calls

class ModelRouter:
    """Calls providers in order on every request. If the preferred one fails
    (quota, outage, retired model), the same conversation continues on the next."""

    def __init__(self, providers: list[Provider]):
        if not providers:
            raise AgentError("No model API key is configured. Set GEMINI_API_KEY or GROQ_API_KEY.")
        self.providers = providers
        self.current = providers[0]
        self.clients = {p.name: AsyncOpenAI(base_url=p.base_url, api_key=p.api_key, max_retries=2, timeout=90) for p in providers}

    async def complete(self, messages: list[dict], tool_schemas: list[dict], force_tool: bool):
        errors = []
        for provider in self.providers:
            kwargs = dict(
                model=provider.model,
                messages=_for_provider(messages, provider.name),
                tools=tool_schemas,
                tool_choice="required" if force_tool else "auto",
            )
            if provider.name != "gemini":  # Gemini 3 works best at its default temperature
                kwargs["temperature"] = 0.3
            try:
                resp = await self.clients[provider.name].chat.completions.create(**kwargs)
                self.current = provider
                return resp.choices[0].message
            except Exception as exc:
                log.warning("provider %s (%s) failed: %s", provider.name, provider.model, exc)
                errors.append(f"{provider.name} ({provider.model}): {_short_error(exc)}")
        raise AgentError("All model providers failed. " + " | ".join(errors))


def _short_error(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    msg = ""
    if isinstance(body, dict):
        err = body.get("error", body)
        msg = err.get("message", "") if isinstance(err, dict) else str(err)
    if not msg:
        msg = str(exc)
    msg = " ".join(msg.split())[:220]
    return f"HTTP {status}: {msg}" if status else msg


def _for_provider(messages: list[dict], provider: str) -> list[dict]:
    """Gemini needs its thought signatures echoed back; other providers reject the extra field."""
    out = []
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                call = {"id": c["id"], "type": "function", "function": c["function"]}
                if provider == "gemini" and c.get("extra_content"):
                    call["extra_content"] = c["extra_content"]
                calls.append(call)
            out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        else:
            out.append(m)
    return out


def _assistant_dict(msg) -> dict:
    calls = []
    for c in msg.tool_calls or []:
        call = {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"}}
        extra = getattr(c, "extra_content", None) or (c.model_extra or {}).get("extra_content")
        if extra:
            call["extra_content"] = extra
        calls.append(call)
    out: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
    if calls:
        out["tool_calls"] = calls
    return out


# ---------------------------------------------------------------- tool execution

def _label(name: str, args: dict) -> str:
    if name == "search_web":
        return f"Searching the web for “{args.get('query', '')}”"
    if name == "read_webpage":
        return f"Reading {args.get('url', 'a page')}"
    if name == "read_cv":
        return "Reading your CV"
    if name == "submit_report":
        return "Writing the match report and cover letter"
    return name


async def _run_tool(name: str, args: dict, cv_text: str) -> tuple[Any, str]:
    """Returns (result for the model, short detail for the UI)."""
    if name == "search_web":
        results = await tools.search_web(args.get("query", ""), args.get("max_results", 5))
        if isinstance(results, dict):
            return results, "Search failed, the agent will adapt"
        return results, f"{len(results)} results"
    if name == "read_webpage":
        page = await tools.read_webpage(args.get("url", ""))
        if "error" in page:
            return page, page["error"]
        return page, page.get("title") or "Page read"
    if name == "read_cv":
        return {"cv": cv_text}, f"{len(cv_text.split())} words"
    return {"error": f"Unknown tool {name}"}, "Unknown tool"


# ---------------------------------------------------------------- report

def finalize_report(raw: dict) -> dict:
    """Normalise the model's report and compute the match score ourselves,
    so the number is consistent and explainable rather than a model guess."""
    report = {
        "company": raw.get("company") or {},
        "role": raw.get("role") or {},
        "matched_skills": [s for s in raw.get("matched_skills") or [] if isinstance(s, dict) and s.get("skill")],
        "missing_skills": [s for s in raw.get("missing_skills") or [] if isinstance(s, dict) and s.get("skill")],
        "summary": raw.get("summary", ""),
        "talking_points": [t for t in raw.get("talking_points") or [] if isinstance(t, str)],
        "cover_letter": (raw.get("cover_letter") or "").strip(),
    }
    for key in ("facts", "sources"):
        report["company"][key] = [x for x in report["company"].get(key) or [] if isinstance(x, str)]

    def weight(items):
        return sum(IMPORTANCE_WEIGHT.get(s.get("importance", "preferred"), 1) for s in items)

    have, gap = weight(report["matched_skills"]), weight(report["missing_skills"])
    report["score"] = round(100 * have / (have + gap)) if (have + gap) else None
    report["missing_skills"].sort(key=lambda s: s.get("importance") != "required")
    return report


# ---------------------------------------------------------------- quality gate

MIN_SEARCHES = 2
MAX_REVIEWS = 2  # after this many rejections, accept the report rather than loop forever
VAGUE_STARTS = ("emphasize", "emphasise", "highlight", "acknowledge", "mention", "leverage", "showcase", "pitch")


def review_report(args: dict, searches: int, cv_read: bool) -> list[str]:
    """Checks a submitted report before accepting it. Small models often cut corners
    (one search, no CV read, gaps that are really strengths), so the rules are enforced
    in code and the model is asked to fix what's wrong."""
    problems = []
    if searches < MIN_SEARCHES:
        problems.append(
            f"You searched {searches} time(s). Do at least {MIN_SEARCHES - searches} more search_web call(s) "
            "about the company (products, recent news, culture) and read one useful page before submitting."
        )
    if not cv_read:
        problems.append("Call read_cv and base the match on the actual CV.")
    letter = args.get("cover_letter") or ""
    if len(letter.split()) < 150:
        problems.append("The cover letter is missing or too short. Write 250-380 words.")
    for gap in args.get("missing_skills") or []:
        step = (gap.get("how_to_close") or "").strip().lower()
        if not step or step.startswith(VAGUE_STARTS):
            problems.append(
                f"Gap '{gap.get('skill')}': the next step is not a concrete action. If the CV already shows this "
                "skill, move it to matched_skills with the evidence. Otherwise give a specific action "
                "(a course, certification, or small project)."
            )
    return problems


# ---------------------------------------------------------------- main loop

async def run_agent(job_post: str, cv_text: str) -> AsyncIterator[dict]:
    router = ModelRouter(settings.providers)
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_message(job_post)},
    ]
    step_id = 0
    max_steps = settings.max_agent_steps
    searches, cv_read, reviews = 0, False, 0

    for turn in range(max_steps + 2):
        last_turn = turn >= max_steps
        schemas = tools.SUBMIT_ONLY if last_turn else tools.TOOL_SCHEMAS
        msg = await router.complete(messages, schemas, force_tool=last_turn)
        yield {"type": "provider", "name": router.current.name, "model": router.current.model}

        if not msg.tool_calls:
            if msg.content:
                messages.append({"role": "assistant", "content": msg.content})
            messages.append({"role": "user", "content": NUDGE})
            continue
        messages.append(_assistant_dict(msg))

        for call in msg.tool_calls:
            name = call.function.name
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}

            step_id += 1
            yield {"type": "step", "id": step_id, "tool": name, "label": _label(name, args)}

            if name == "submit_report":
                problems = review_report(args, searches, cv_read)
                if problems and reviews < MAX_REVIEWS and not last_turn:
                    reviews += 1
                    feedback = "The report was not accepted. Fix these and call submit_report again:\n- " + "\n- ".join(problems)
                    messages.append({"role": "tool", "tool_call_id": call.id, "content": feedback})
                    yield {"type": "step_done", "id": step_id, "detail": f"Sent back for review: {len(problems)} issue(s)", "ok": False}
                    continue
                yield {"type": "step_done", "id": step_id, "detail": "Done", "ok": True}
                yield {"type": "result", "report": finalize_report(args)}
                return

            if name == "search_web":
                searches += 1
            elif name == "read_cv":
                cv_read = True
            try:
                result, detail = await _run_tool(name, args, cv_text)
                ok = not (isinstance(result, dict) and "error" in result)
            except Exception as exc:
                log.exception("tool %s failed", name)
                result, detail, ok = {"error": f"{name} failed: {exc}"}, "Failed, the agent will try another way", False

            messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(result)[:12_000]})
            yield {"type": "step_done", "id": step_id, "detail": detail, "ok": ok}

    raise AgentError("The agent ran out of steps before finishing. Try again.")
