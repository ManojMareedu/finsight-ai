# src/models/schemas.py
import datetime
from enum import Enum
from typing import Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, computed_field, field_validator
from pydantic.json_schema import SkipJsonSchema


class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class InvestmentSignal(str, Enum):
    STRONG_BUY = "STRONG_BUY"
    BUY = "BUY"
    HOLD = "HOLD"
    SELL = "SELL"
    STRONG_SELL = "STRONG_SELL"
    # Not a verdict on the company: the system had no evidence and refused
    # to rate it. Consumers must render this differently from HOLD.
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class RiskFactor(BaseModel):
    category: str = Field(description="E.g. Market Risk, Regulatory Risk")
    description: str = Field(description="What the risk is")
    severity: RiskLevel
    source_citation: str = Field(description="Where this risk was found")


class FinancialSnapshot(BaseModel):
    revenue_trend: str
    profitability_summary: str
    debt_assessment: str
    key_metrics: dict[str, str] = Field(
        description="E.g. {'P/E Ratio': '25.4', 'Revenue Growth': '8.2%'}"
    )


class WebFact(BaseModel):
    """What a web page says. Nobody checked that it is true, so it always carries its label
    and never stands among what the filing says."""

    fact: str
    risk: bool  # bad news for the company
    category: str
    severity: RiskLevel = RiskLevel.MEDIUM
    event_date: str = "date not given"
    quote: str = ""  # the words of the page
    title: str = ""
    url: str = Field(pattern=r"^https?://\S+$")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def label(self) -> str:
        site = (urlsplit(self.url).hostname or "").removeprefix("www.")
        return f"Reported by {site}, not verified"


class DueDiligenceReport(BaseModel):
    company_name: str
    report_date: str = Field(default_factory=lambda: datetime.date.today().isoformat())
    executive_summary: str = Field(description="3-4 sentences, no jargon")
    financial_snapshot: FinancialSnapshot
    risk_factors: list[RiskFactor]
    competitive_position: str
    recent_developments: list[str]
    investment_signal: InvestmentSignal
    confidence_score: float = Field(ge=0.0, le=1.0)
    data_sources_used: list[str]
    degraded: bool = Field(
        default=False,
        description="Set in code, not by the model: True if an agent fell back to "
        "placeholder data instead of real analysis.",
    )
    # Set in code. Left out of the JSON schema because that schema is the prompt:
    # a model asked for its own name would make one up.
    risk_model: SkipJsonSchema[str] = ""
    synthesis_model: SkipJsonSchema[str] = ""
    generated_on: SkipJsonSchema[str] = ""  # UTC date the report was written
    web_facts: SkipJsonSchema[list[WebFact]] = []  # added by the code, never by the writing model
    disclaimer: str = Field(
        default=(
            "This report is AI-generated based on the most recent SEC 10-K filing available. "
            "Financial data reflects the filing date shown above, not today's date. "
            "Company circumstances may have changed since that filing. "
            "This does not constitute financial advice."
        )
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def signal_note(self) -> str:
        """Goes with the signal in the API and the downloaded JSON; the page and PDF print it."""
        return SIGNAL_NOTE


# A company name or ticker, not free text: letters, digits, spaces and the
# punctuation real issuer names use ("Johnson & Johnson", "Berkshire Hathaway
# Inc.", "Alphabet Inc. (Class A)"). Newlines, braces, angle brackets, colons
# and quotes - the raw material of prompt and template injection - are refused
# at the boundary with a 422.
COMPANY_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9 .,&'()/-]*$"
MAX_COMPANY_NAME_WORDS = 8
TICKER_PATTERN = r"^[A-Za-z][A-Za-z0-9.-]{0,9}$"


class AnalyzeRequest(BaseModel):
    company_name: str = Field(min_length=2, max_length=100, pattern=COMPANY_NAME_PATTERN)
    company_ticker: Optional[str] = Field(default=None, max_length=10, pattern=TICKER_PATTERN)
    include_pdf: bool = False

    @field_validator("company_name")
    @classmethod
    def _short_enough_to_be_a_name(cls, v: str) -> str:
        # The longest US issuer names run to about six words; a sentence is an
        # instruction, not a company.
        if len(v.split()) > MAX_COMPANY_NAME_WORDS:
            raise ValueError(f"company_name must be at most {MAX_COMPANY_NAME_WORDS} words")
        return v


class AnalyzeResponse(BaseModel):
    company: str
    report: DueDiligenceReport
    pdf_base64: Optional[str] = None
    # Set when no model could write a report and an old one is shown instead: the
    # date it was written. The report may then be about a different company.
    saved_sample_from: Optional[str] = None
    sample_is_same_company: bool = True
    processing_time_seconds: float


# Goes with every signal: on the page, in the PDF and in the API.
SUMMARY_NOTE = (
    "Written by AI from the filing. The text can contain mistakes. "
    "The key figures are taken from SEC data."
)
SIGNAL_NOTE = (
    "Experimental. This signal can change between runs and has not been checked against "
    "real outcomes. Not investment advice."
)

# Over the web items, on the page and in the PDF.
WEB_HEADING = "From the web, not verified"
WEB_NOTE = (
    "What these pages say, not what the SEC filing says. FinSight has not checked whether it is "
    "true. The summary, the signal and the confidence score do not use it."
)


def saved_sample_label(written_on: str) -> str:
    """The one wording for an old report, on the page and in the PDF."""
    return f"Saved sample from {written_on or 'an unknown date'}, not live"
