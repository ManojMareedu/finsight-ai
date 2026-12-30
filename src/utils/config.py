import re
from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The embedding model, at one exact revision. Constants, not settings: the image holds
# only this copy and never downloads another, and a different one would not match the
# index. To change it, rebuild the image and the index.
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"

# OpenRouter's router over whatever is free right now. It answers with a different
# model each time, so it is only ever the last try, never a configured choice.
FREE_ROUTER = "openrouter/free"
# "vendor/name:free". No "~" aliases: they point at a different model over time.
_FIXED_FREE_MODEL = re.compile(r"^(?!openrouter/)[a-z0-9][\w.-]*/[\w.-]+:free$", re.I)


def require_free_model(model: str) -> str:
    if not _FIXED_FREE_MODEL.match(model):
        raise ValueError(
            f"{model!r} is not a fixed free model. Only ids ending in ':free' are allowed: "
            "the key has no spending limit, so any other model could be billed."
        )
    return model


class Settings(BaseSettings):
    """
    Centralized project configuration.
    Automatically reads .env
    """

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False)

    # API Keys
    openrouter_api_key: str
    tavily_api_key: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    # Models. Each step has an ordered list of approved free models; the next one is
    # tried after an error, a timeout, an empty or cut-off answer, or invalid JSON,
    # and openrouter/free once at the very end. The order comes from
    # docs/model-selection.md. Anything that is not a fixed ":free" model is refused
    # at startup. Override with a JSON list, e.g. RISK_MODELS='["a/b:free"]'.
    risk_models: list[str] = [
        "nvidia/nemotron-3.5-super-vl:free",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        "nvidia/nemotron-3.5-lightning:free",
        "google/gemma-4-31b-it:free",
    ]
    synthesis_models: list[str] = [
        "nvidia/nemotron-3.5-super-vl:free",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        # A different provider, before the weaker third NVIDIA model.
        "google/gemma-4-31b-it:free",
        "google/gemma-4-26b-a4b-it:free",
        "nvidia/nemotron-3.5-lightning:free",
    ]
    # Optional: one model to try before both lists. Empty = just the lists.
    primary_model: str = ""
    # Evaluations use this one model with no fallback, so that every score belongs
    # to a known model.
    eval_model: str = "nvidia/nemotron-3.5-super-vl:free"
    # A full report is about 1,500 tokens. 2048 cut some answers off.
    llm_max_tokens: int = 4096
    # Wall-clock limits, in seconds: one model, one step's whole chain, one report.
    # The page gives up at 180, so a report must finish or fail before that.
    llm_attempt_timeout_s: float = 40.0
    llm_chain_timeout_s: float = 65.0
    # Do not start another model with less time than this left.
    llm_min_attempt_s: float = 5.0
    report_deadline_s: float = 150.0
    # After two failures in a row a model is skipped for this long.
    llm_cooldown_s: float = 600.0
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Sampling temperature for every agent call. 0 = repeatable reports: the same
    # filing should not flip BUY/HOLD between two runs. Unset, providers default to ~1.0.
    llm_temperature: float = 0.0

    # Storage
    # A new folder when what is stored changes: companies already in the old one would
    # keep their old chunks.
    chroma_persist_dir: str = "./data/chroma_sections"
    reports_dir: str = "./data/reports"

    # SEC EDGAR requires a User-Agent naming the requester and a real contact
    # (https://www.sec.gov/os/webmaster-faq#developers), and answers 403 to
    # placeholder domains. Set SEC_USER_AGENT to "<App> <your email>". There is
    # deliberately no default: no fake address is ever sent.
    sec_user_agent: str = ""

    # Behaviour
    log_level: str = "INFO"
    max_agent_iterations: int = 2
    # Uncached analyses allowed per UTC day across all visitors. One analysis
    # makes roughly 5-15 LLM calls; 40 keeps the Space well inside OpenRouter's
    # 1,000 free requests/day with headroom for retries and evaluation.
    max_analyses_per_day: int = 40
    risk_threshold: float = 0.7
    # Web search (optional, needs TAVILY_API_KEY). The free plan has 1,000 credits a month;
    # a search is 1, so 4 per report leave room for at least 250 new reports.
    web_searches_per_report: int = 4
    web_search_timeout_s: float = 8.0
    # Strict limit for the web part of one pass: its searches and the reading of the pages.
    web_pass_s: float = 30.0
    # A saved report that used web pages is written again after this many days.
    web_report_days: int = 7

    # Evaluation (RAGAS). Judge backend is configurable: "openrouter" (default —
    # works without a local daemon) or "ollama" (local). Eval runs manually/
    # locally, not in GH CI. Thresholds gate a run's pass/fail.
    #
    # The judge must reliably emit RAGAS's structured JSON. "openrouter/free" and
    # small models do not (RAGAS then returns NaN), so the judge has its own model
    # setting, independent of PRIMARY_MODEL, defaulting to a capable free model.
    ragas_judge_provider: str = "openrouter"
    # Validated with `trust_eval judge-check` on 2026-12-10 (best free judge
    # available; below the 0.9 calibration bar, see ENGINEERING_GUIDE.md §3).
    ragas_judge_model: str = "nvidia/nemotron-3-ultra-550b-a55b:free"
    ragas_ollama_model: str = "llama3.2"
    # Ollama's OpenAI-compatible endpoint. RAGAS parses the ChatOpenAI path but not
    # the native ChatOllama path, so the local judge talks to /v1.
    ollama_base_url: str = "http://localhost:11434/v1"
    ragas_faithfulness_min: float = 0.70
    ragas_answer_relevancy_min: float = 0.65
    ragas_context_precision_min: float = 0.60
    ragas_context_recall_min: float = 0.60
    # Cap eval samples (0 = all). Keeps a run under free-tier daily request caps.
    ragas_max_samples: int = 0
    # RAGAS RunConfig: per-call timeout (s) and worker concurrency. A high timeout
    # lets slower local judges finish instead of NaN-ing; low concurrency avoids
    # thrashing a single local model.
    ragas_timeout: int = 300
    ragas_max_workers: int = 8

    @field_validator("risk_models", "synthesis_models")
    @classmethod
    def _only_fixed_free_models(cls, models: list[str]) -> list[str]:
        if not models:
            raise ValueError("at least one model is required")
        return [require_free_model(m) for m in models]

    @field_validator("eval_model", "ragas_judge_model")
    @classmethod
    def _only_a_fixed_free_model(cls, model: str) -> str:
        return require_free_model(model)

    @field_validator("primary_model")
    @classmethod
    def _optional_fixed_free_model(cls, model: str) -> str:
        return require_free_model(model) if model not in ("", FREE_ROUTER) else ""


@lru_cache
def get_settings() -> Settings:
    """
    Singleton settings instance.
    Reads .env once.
    """
    return Settings()  # type: ignore
