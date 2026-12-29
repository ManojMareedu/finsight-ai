from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # Model — a concrete free OpenRouter slug so the default stays $0 (not
    # "openrouter/auto", which can route to paid models). Matches .env.example.
    primary_model: str = "meta-llama/llama-3.3-70b-instruct:free"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Sampling temperature for every agent call. 0 = repeatable reports: the same
    # filing should not flip BUY/HOLD between two runs. Unset, providers default to ~1.0.
    llm_temperature: float = 0.0

    # Storage
    chroma_persist_dir: str = "./data/chroma"

    # SEC EDGAR requires a User-Agent naming the requester and a real contact
    # (https://www.sec.gov/os/webmaster-faq#developers), and answers 403 to
    # placeholder domains. Set SEC_USER_AGENT to "<App> <your email>". There is
    # deliberately no default: no fake address is ever sent.
    sec_user_agent: str = ""

    # Behaviour
    log_level: str = "INFO"
    max_agent_iterations: int = 3
    # Uncached analyses allowed per UTC day across all visitors. One analysis
    # makes roughly 5-15 LLM calls; 40 keeps the Space well inside OpenRouter's
    # 1,000 free requests/day with headroom for retries and evaluation.
    max_analyses_per_day: int = 40
    risk_threshold: float = 0.7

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


@lru_cache
def get_settings() -> Settings:
    """
    Singleton settings instance.
    Reads .env once.
    """
    return Settings()  # type: ignore
