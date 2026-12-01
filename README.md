# Dossier

Paste a job post. Dossier researches the company, checks the role against your CV, lists the skills you're missing with a next step for each, and drafts a cover letter from your real experience.

It is a single tool-calling agent: the model decides which tool to use next (web search, page reader, CV reader), reads the results, and repeats until it has enough to submit a structured report. Every step streams to the browser as it happens.

**Live demo:** [dossier-pjbn.onrender.com](https://dossier-pjbn.onrender.com)

![Dossier report view](dossier/docs/screenshot-report.png)

## How it works

```mermaid
flowchart LR
    UI[Browser] -- job post + CV --> API[FastAPI /api/analyze]
    API --> Agent[Agent loop]
    Agent <--> LLM[LLM with tool calling<br/>Gemini, fallback Groq]
    Agent --> S[search_web<br/>Tavily or DuckDuckGo]
    Agent --> R[read_webpage]
    Agent --> C[read_cv]
    Agent --> Rep[submit_report]
    Rep --> Score[Score computed in code]
    API -- NDJSON stream of steps --> UI
```

1. The job post goes to the model with four tools available.
2. The model researches the company with `search_web` and `read_webpage`, then calls `read_cv`.
3. It compares requirements against the CV, tagging each skill as required or preferred, and calls `submit_report` with a fixed JSON schema.
4. The server validates the report and computes the fit score itself (required skills weigh twice as much as preferred ones), so the number is consistent and explainable instead of a model guess.

## Engineering choices worth noting

- **Provider fallback.** Gemini and Groq both expose OpenAI-compatible APIs, so one client and one agent loop serve both. If a call fails (quota, outage), the same conversation continues on the next provider. Claude can be added through `PROVIDER_ORDER` with no code changes.
- **Structured output through a tool.** The final answer is a `submit_report` tool call with a JSON schema, not free text that needs parsing. Incomplete reports are sent back to the model to fix.
- **Bounded agent.** A step budget stops runaway loops; on the last step only `submit_report` is offered and a tool call is required.
- **Safe page fetching.** `read_webpage` rejects private, loopback and link-local addresses, so the agent can't be pointed at internal services (SSRF).
- **Streaming.** `/api/analyze` returns newline-delimited JSON events that the browser reads with `fetch` streams, so progress shows while the agent works.
- **Privacy.** The CV is parsed and returned to the browser; nothing is written to disk or a database. The browser can keep the CV in local storage if the user chooses.
- **Rate limit.** A per-IP hourly limit protects the free API quotas on the public demo.
- **Free to run.** Gemini and Groq free tiers, DuckDuckGo search without a key (Tavily free tier optional), Render free hosting.

## Stack

FastAPI, OpenAI Python SDK (against Gemini and Groq), httpx, BeautifulSoup, pypdf, python-docx, plain HTML/CSS/JS frontend with self-hosted fonts, pytest.

## Run locally

```bash
git clone https://github.com/gideonswer/job-application-agent.git
cd job-application-agent
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
# add GEMINI_API_KEY and GROQ_API_KEY to .env
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000.

Run the tests (no API keys needed, the model is faked):

```bash
pytest -q
```

## Project layout

```
app/
  main.py      HTTP routes, CV upload, streaming, rate limit
  agent.py     agent loop, provider fallback, score calculation
  tools.py     search_web, read_webpage, tool JSON schemas
  prompts.py   system prompt
  cv.py        PDF / DOCX / TXT text extraction
  config.py    settings from environment variables
static/        frontend (index.html, styles.css, app.js, fonts)
tests/         agent tests with a scripted fake model
```

## Deploy on Render (free)

1. Push this repo to GitHub.
2. In Render, choose **New > Blueprint** and select the repo. `render.yaml` sets everything up.
3. Add `GEMINI_API_KEY`, `GROQ_API_KEY` and optionally `TAVILY_API_KEY` when prompted.

The free instance sleeps after inactivity, so the first request can take about 50 seconds.

## License

MIT. Built by [Gideon Zion Swer](https://www.linkedin.com/in/gideon-zion-swer-89a84a292).
