"""Finished reports on disk, one JSON file per company (named by SEC CIK).

They outlive a restart, and are what the page can show when every model is down.
On a Space without persistent storage the folder is wiped at restart; the
samples committed in src/samples are the fallback then.
"""

import glob
import json
import logging
import os
from typing import Optional

from src.models.schemas import DueDiligenceReport
from src.utils.config import get_settings
from src.utils.data_fetchers import NOT_AVAILABLE

logger = logging.getLogger(__name__)

SAMPLES_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "samples")


def _path(cik: str) -> str:
    return os.path.join(get_settings().reports_dir, f"{int(cik)}.json")


def _read(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            report = json.load(f)
        if report.get("web_sources"):
            # Until 2026-12-31 web claims stood among the filing's risks, without a label.
            logger.info("Ignoring saved report %s: its web claims have no label", path)
            return None
        metrics = report["financial_snapshot"]["key_metrics"]
        if metrics.get("eps", NOT_AVAILABLE) != NOT_AVAILABLE:
            # Until 2026-12-31 it did not say basic or diluted, and the text could guess wrong.
            logger.info("Ignoring saved report %s: its EPS does not say which kind", path)
            return None
        if not metrics.get("fiscal_year_end"):
            # Until 2026-12-31 a figure could be from an older year than the filing.
            logger.info("Ignoring saved report %s: its figures do not say their year", path)
            return None
        return DueDiligenceReport.model_validate(report).model_dump(mode="json")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        logger.warning("Ignoring unreadable saved report %s: %s", path, e)
        return None


def save(cik: str, report: dict) -> None:
    """Best effort: a full or read-only disk must not lose the caller's report."""
    path = _path(cik)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write(DueDiligenceReport.model_validate(report).model_dump_json(indent=2))
        os.replace(path + ".tmp", path)
    except (OSError, ValueError) as e:
        logger.warning("Could not save the report for CIK %s: %s", cik, e)


def load(cik: str) -> Optional[dict]:
    return _read(_path(cik))


def sample_for(cik: str) -> Optional[dict]:
    """An old report to show, labelled as such, when no new one can be written:
    this company's own if there is one, else a committed sample."""
    own = load(cik) or _read(os.path.join(SAMPLES_DIR, f"{int(cik)}.json"))
    if own:
        return own
    samples = (_read(p) for p in sorted(glob.glob(os.path.join(SAMPLES_DIR, "*.json"))))
    return next(filter(None, samples), None)
