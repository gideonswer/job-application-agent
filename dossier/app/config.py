"""Runtime settings, read once from environment variables (or a local .env file)."""

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    api_key: str
    model: str


def _providers() -> list[Provider]:
    """Providers in fallback order. Each speaks the OpenAI chat-completions format,
    so one agent loop works with all of them. Missing keys are skipped."""
    candidates = {
        "gemini": Provider(
            name="gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        ),
        "groq": Provider(
            name="groq",
            base_url="https://api.groq.com/openai/v1",
            api_key=os.getenv("GROQ_API_KEY", ""),
            model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        ),
        # Optional: Claude through Anthropic's OpenAI-compatible endpoint (paid).
        "claude": Provider(
            name="claude",
            base_url="https://api.anthropic.com/v1/",
            api_key=os.getenv("ANTHROPIC_API_KEY", ""),
            model=os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5"),
        ),
    }
    order = [p.strip() for p in os.getenv("PROVIDER_ORDER", "gemini,groq").split(",")]
    return [candidates[p] for p in order if p in candidates and candidates[p].api_key]


@dataclass(frozen=True)
class Settings:
    providers: list[Provider] = field(default_factory=_providers)
    tavily_api_key: str = os.getenv("TAVILY_API_KEY", "")
    max_agent_steps: int = int(os.getenv("MAX_AGENT_STEPS", "10"))
    runs_per_hour: int = int(os.getenv("RUNS_PER_HOUR", "8"))
    author_name: str = os.getenv("AUTHOR_NAME", "Gideon Zion Swer")
    author_url: str = os.getenv(
        "AUTHOR_URL", "https://www.linkedin.com/in/gideon-zion-swer-89a84a292"
    )


settings = Settings()
