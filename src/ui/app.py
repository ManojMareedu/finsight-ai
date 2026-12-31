# src/ui/app.py
import base64
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime
from urllib.parse import quote

import requests
import streamlit as st

from src.models.schemas import SIGNAL_NOTE, SUMMARY_NOTE, WEB_HEADING, WEB_NOTE, saved_sample_label

st.set_page_config(
    page_title="FinSight AI",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# When deployed on HuggingFace the API runs on the same container
# so we check for an env var first, then fall back to localhost
API_URL = os.getenv("API_URL", "http://localhost:8000")
# Longer than the API's own limit for a report (report_deadline_s), so the visitor
# gets the API's answer, not this timeout.
REQUEST_TIMEOUT_S = 180


def _file_name(report: dict, extension: str) -> str:
    """Named after the company in the report, which for a saved sample may not be
    the one the visitor typed."""
    company = re.sub(r"\W+", "_", report.get("company_name", "")).strip("_")
    return f"finsight_{company}_{datetime.now():%Y%m%d}.{extension}"


def json_download(report: dict, saved_from: str | None) -> tuple[str, str]:
    """(file name, content); a saved sample says so inside the file too."""
    marker = {"saved_sample_from": saved_from} if saved_from is not None else {}
    return _file_name(report, "json"), json.dumps({**marker, **report}, indent=2)


def _visitor_key() -> str:
    """Per-visitor rate-limit key: the client address the platform proxy
    appended to X-Forwarded-For (its rightmost entry, which a visitor cannot
    forge), else this browser session. Hashed so no address reaches the API's
    logs or traces."""
    forwarded = st.context.headers.get("X-Forwarded-For", "")
    client = forwarded.split(",")[-1].strip() if forwarded else ""
    if not client:
        client = st.session_state.setdefault("visitor_id", secrets.token_urlsafe(16))
    return hashlib.sha256(client.encode()).hexdigest()[:32]


# ── Helpers ──────────────────────────────────────────────────────────────────

SEVERITY_COLORS = {
    "CRITICAL": "🔴",
    "HIGH": "🟠",
    "MEDIUM": "🔵",
    "LOW": "🟢",
}

SIGNAL_COLORS = {
    "STRONG_BUY": "🟢",
    "BUY": "🟢",
    "HOLD": "🟡",
    "SELL": "🔴",
    "STRONG_SELL": "🔴",
    "INSUFFICIENT_DATA": "⚪",
}


def render_report(report: dict, saved_from: str | None = None, asked_for: str = "") -> None:
    """Render the DueDiligenceReport dict into Streamlit components."""

    if saved_from is not None:
        text = f"**{saved_sample_label(saved_from)}.** No AI model could write a report just now."
        if asked_for:
            text += f" This is {report.get('company_name', 'another company')}, not {asked_for}."
        st.error(text)

    # --- Top metrics row ---
    col1, col2, col3 = st.columns(3)
    signal = report.get("investment_signal", "HOLD")
    confidence = report.get("confidence_score", 0.0)
    col1.metric("Company", report.get("company_name", "—"))
    col2.metric(
        "Investment Signal",
        f"{SIGNAL_COLORS.get(signal, '')} {signal}",
    )
    col2.caption(SIGNAL_NOTE)
    col3.metric("Confidence", f"{confidence:.0%}")

    if signal == "INSUFFICIENT_DATA":
        st.error(
            "No evidence gathered. FinSight retrieved no SEC filing text and no financial "
            "figures for this company, so it produced no investment signal. Check the "
            "company name and whether the company files with the SEC."
        )
    elif report.get("degraded"):
        st.warning(
            "Degraded report: at least one agent fell back instead of returning real data, "
            "so parts of this report rest on less evidence than usual. Treat the signal and "
            "the risk factors with corresponding caution."
        )

    st.divider()

    # --- Executive Summary ---
    st.subheader("Executive Summary")
    st.write(report.get("executive_summary", "No summary available."))
    if signal != "INSUFFICIENT_DATA":  # that text is ours, not the model's
        st.caption(SUMMARY_NOTE)

    # --- Financial Snapshot + Risk Factors side by side ---
    left, right = st.columns(2)

    with left:
        st.subheader("Financial Snapshot")
        snap = report.get("financial_snapshot") or {}
        if snap:
            st.write(f"**Revenue Trend:** {snap.get('revenue_trend', 'N/A')}")
            st.write(f"**Profitability:** {snap.get('profitability_summary', 'N/A')}")
            st.write(f"**Debt Assessment:** {snap.get('debt_assessment', 'N/A')}")
            metrics = snap.get("key_metrics") or {}
            if metrics:
                year_end = metrics.get("fiscal_year_end")
                title = "Key Metrics" + (f", fiscal year ended {year_end}" if year_end else "")
                st.write(f"**{title}:**")
                rows = [[k, v] for k, v in metrics.items()]
                # Show as a clean table
                st.table(rows)
        else:
            st.info("No financial snapshot available.")

    with right:
        st.subheader("Risk Factors")
        risks = report.get("risk_factors") or []
        if risks:
            for risk in risks:
                sev = risk.get("severity", "MEDIUM")
                icon = SEVERITY_COLORS.get(sev, "⚪")
                with st.expander(f"{icon} [{sev}] {risk.get('category', '')}"):
                    st.write(risk.get("description", ""))
                    citation = risk.get("source_citation", "")
                    if citation:
                        st.caption(f"Source: {citation}")
        else:
            st.info("No risk factors identified.")

    # --- Competitive Position ---
    st.subheader("Competitive Position")
    st.write(report.get("competitive_position", "No competitive analysis available."))

    # --- Recent Developments ---
    developments = report.get("recent_developments") or []
    if developments:
        st.subheader("Recent Developments")
        for dev in developments:
            st.write(f"• {dev}")

    # --- Data Sources ---
    sources = report.get("data_sources_used") or []
    if sources:
        with st.expander("Data Sources Used"):
            for src in sources:
                st.write(f"- {src}")

    # --- Web pages, apart from the filing ---
    web_facts = report.get("web_facts") or []
    if web_facts:
        st.subheader(WEB_HEADING)
        st.caption(WEB_NOTE)
        for item in web_facts:
            # A stranger's words: nothing in them may count as formatting or as a link.
            kind = f"Possible risk, {item['category']}: " if item["risk"] else ""
            text = re.sub(r"([!-/:-@\[-`{-~])", r"\\\1", kind + item["fact"])
            link = f"[{item['label']}]({quote(item['url'], safe=':/?&=%#~+,;@')})"
            st.markdown(f"• {text}  \n{link} ({item['event_date'] or 'date not given'})")

    # --- Which models wrote it ---
    if report.get("synthesis_model"):
        st.caption(
            f"Risk factors by {report.get('risk_model') or 'no model'}. "
            f"Report by {report['synthesis_model']}."
        )

    # --- Disclaimer ---
    disclaimer = report.get("disclaimer", "")
    if disclaimer:
        st.divider()
        st.caption(disclaimer)


# ── Main App ──────────────────────────────────────────────────────────────────


def main() -> None:
    # Header
    col1, col2 = st.columns([3, 1])
    with col1:
        st.title("📊 FinSight AI")
        st.caption("Multi-Agent Financial Due Diligence Platform")
    with col2:
        st.link_button("View API Docs", f"{API_URL}/docs")

    st.divider()

    st.caption("⚠️ AI-generated analysis for informational purposes only. Not financial advice.")

    # Input row
    col1, col2, col3 = st.columns([3, 1, 1])
    company = col1.text_input(
        "Company Name",
        placeholder="e.g. Apple, Tesla, Microsoft, Nvidia",
    )
    include_pdf = col2.checkbox("Download PDF", value=False)
    run = col3.button("Analyze", type="primary", use_container_width=True)

    if not run:
        return

    if not company.strip():
        st.warning("Please enter a company name.")
        return

    # Per-session in-memory cap — resets on page refresh, so it only stops one
    # tab from looping analyses, not a determined user. Swap for server-side
    # auth/quota if that starts to matter.
    st.session_state.setdefault("analyses_run", 0)
    if st.session_state["analyses_run"] >= 10:
        st.error("Session limit reached (10 analyses). Refresh the page to reset.")
        return
    st.session_state["analyses_run"] += 1

    # Progress display — shows each agent step as it would run
    with st.status("Running multi-agent analysis...", expanded=True) as status:
        st.write("🔍 Research agent: searching web and news...")
        st.write("📄 Filing agent: retrieving SEC EDGAR documents...")
        st.write("⚠️ Risk agent: identifying and scoring risk factors...")
        st.write("✍️ Synthesis agent: generating structured report...")

        start = time.time()
        try:
            resp = requests.post(
                f"{API_URL}/analyze",
                json={
                    "company_name": company.strip(),
                    "include_pdf": include_pdf,
                },
                # Every visitor reaches the API from this server, so the API
                # rate-limits on this key instead of on the shared loopback IP.
                headers={"x-finsight-visitor": _visitor_key()},
                timeout=REQUEST_TIMEOUT_S,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.Timeout:
            status.update(label="Timed out — the LLM took too long.", state="error")
            st.error(
                "The request timed out after 3 minutes. "
                "Free-tier LLMs on OpenRouter can be slow under load. "
                "Try again in a moment."
            )
            return
        except requests.exceptions.HTTPError as e:
            status.update(label=f"API error: {e}", state="error")
            detail = ""
            try:
                detail = resp.json().get("detail", "")
            except Exception:
                pass
            st.error(f"Backend returned an error: {e}\n\n{detail}")
            return
        except Exception as e:
            status.update(label=f"Connection error: {e}", state="error")
            st.error(f"Could not reach the backend at `{API_URL}/analyze`.\n\n" f"Error: {e}")
            return

        elapsed = round(time.time() - start, 1)
        status.update(label=f"Done in {elapsed}s", state="complete", expanded=False)

    # Validate response shape
    report = data.get("report")
    if not report:
        st.error(
            "The backend returned a response but no report was generated. "
            "Raw response shown below for debugging:"
        )
        st.json(data)
        return

    # Render the report
    saved_from = data.get("saved_sample_from")
    other = saved_from is not None and not data.get("sample_is_same_company")
    render_report(report, saved_from=saved_from, asked_for=company.strip() if other else "")

    st.divider()

    # Download buttons
    dl_col1, dl_col2 = st.columns(2)

    with dl_col1:
        json_name, json_text = json_download(report, saved_from)
        st.download_button(
            label="⬇️ Download JSON Report",
            data=json_text,
            file_name=json_name,
            mime="application/json",
        )

    with dl_col2:
        pdf_b64 = data.get("pdf_base64")
        if include_pdf and pdf_b64:
            pdf_bytes = base64.b64decode(pdf_b64)
            st.download_button(
                label="⬇️ Download PDF Report",
                data=pdf_bytes,
                file_name=_file_name(report, "pdf"),
                mime="application/pdf",
            )
        elif include_pdf and not pdf_b64:
            st.warning("PDF was requested but generation failed. JSON download is still available.")


if __name__ == "__main__":
    main()
