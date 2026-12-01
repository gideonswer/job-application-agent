"""Agent loop tests with a scripted fake model, so they run without API keys."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from app import agent, tools
from app.config import Provider

REPORT = {
    "company": {"name": "Acme", "summary": "Acme builds tools.", "facts": ["Founded 2015"], "sources": ["https://acme.example"]},
    "role": {"title": "Backend Engineer", "seniority": "Mid", "location": "Remote"},
    "matched_skills": [{"skill": "Python", "importance": "required", "evidence": "3 FastAPI projects"}],
    "missing_skills": [
        {"skill": "Kubernetes", "importance": "required", "how_to_close": "Deploy a project on a local cluster"},
        {"skill": "Go", "importance": "preferred", "how_to_close": "Build a small CLI"},
    ],
    "summary": "Decent fit.",
    "talking_points": ["RAG project"],
    "cover_letter": "Dear team,\n\n" + "I build Python services. " * 60,
}


def call(name, args, cid):
    return SimpleNamespace(id=cid, function=SimpleNamespace(name=name, arguments=json.dumps(args)), model_extra={})


def msg(*calls, content=""):
    return SimpleNamespace(content=content, tool_calls=list(calls) or None)


class FakeRouter:
    script = []

    def __init__(self, providers):
        self.current = Provider("fake", "", "", "fake-model")
        self.seen = []

    async def complete(self, messages, schemas, force_tool):
        self.seen.append(messages[:])
        return FakeRouter.script.pop(0)


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    monkeypatch.setattr(agent, "ModelRouter", FakeRouter)

    async def fake_search(query, max_results=5):
        return [{"title": "Acme", "url": "https://acme.example", "snippet": "Acme builds tools"}]

    monkeypatch.setattr(tools, "search_web", fake_search)


def collect(job="job " * 60, cv="cv " * 60):
    async def go():
        return [e async for e in agent.run_agent(job, cv)]
    return asyncio.run(go())


def good_run_prefix():
    return [
        msg(call("search_web", {"query": "Acme company"}, "s1")),
        msg(call("search_web", {"query": "Acme news"}, "s2")),
        msg(call("read_cv", {}, "cv")),
    ]


def test_full_run_produces_scored_report():
    FakeRouter.script = good_run_prefix() + [msg(call("submit_report", REPORT, "c3"))]
    events = collect()
    steps = [e for e in events if e["type"] == "step"]
    assert [s["tool"] for s in steps] == ["search_web", "search_web", "read_cv", "submit_report"]
    result = next(e for e in events if e["type"] == "result")["report"]
    # weights: matched required 2; missing required 2 + preferred 1 -> 2/5
    assert result["score"] == 40
    assert result["missing_skills"][0]["importance"] == "required"


def test_text_reply_gets_nudged_then_finishes():
    FakeRouter.script = good_run_prefix() + [msg(content="Thinking."), msg(call("submit_report", REPORT, "c1"))]
    events = collect()
    assert any(e["type"] == "result" for e in events)


def test_incomplete_report_is_retried():
    bad = {**REPORT, "cover_letter": ""}
    FakeRouter.script = good_run_prefix() + [msg(call("submit_report", bad, "c1")), msg(call("submit_report", REPORT, "c2"))]
    events = collect()
    done = [e for e in events if e["type"] == "step_done"]
    assert done[-2]["ok"] is False and done[-1]["ok"] is True


def test_thin_research_is_sent_back():
    FakeRouter.script = [
        msg(call("search_web", {"query": "Acme"}, "s1")),
        msg(call("submit_report", REPORT, "r1")),          # rejected: 1 search, CV unread
        msg(call("search_web", {"query": "Acme news"}, "s2")),
        msg(call("read_cv", {}, "cv")),
        msg(call("submit_report", REPORT, "r2")),
    ]
    events = collect()
    assert any(e["type"] == "result" for e in events)
    assert any("Sent back" in e.get("detail", "") for e in events)


def test_vague_gap_and_review_limit():
    vague = {**REPORT, "missing_skills": [{"skill": "Master's degree", "importance": "preferred", "how_to_close": "Acknowledge your MCA"}]}
    assert any("concrete action" in p for p in agent.review_report(vague, 2, True))
    # after MAX_REVIEWS rejections the report is accepted rather than looping forever
    FakeRouter.script = good_run_prefix() + [msg(call("submit_report", vague, f"r{i}")) for i in range(3)]
    events = collect()
    assert any(e["type"] == "result" for e in events)


def test_finalize_handles_empty_lists():
    r = agent.finalize_report({"company": {}, "role": {}, "cover_letter": "x"})
    assert r["score"] is None and r["company"]["facts"] == []


def test_read_webpage_blocks_private_hosts():
    out = asyncio.run(tools.read_webpage("http://127.0.0.1:8000/"))
    assert "error" in out
