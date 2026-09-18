import re

import streamlit as st
from dotenv import load_dotenv

# Must run before the src imports below -- they read os.environ at import
# time (e.g. exa_client.py's module-level Exa(api_key=os.environ[...])),
# so .env has to be loaded first or a plain `streamlit run app.py` (without
# manually exporting the vars first) crashes with a KeyError.
load_dotenv()

from src.exa_client import scan_person
from src.monitor import create_monitor

# Per-item badges keep the full 4-way distinction; the aggregate summary
# collapses neutral+mixed into one column (see SUMMARY_SENTIMENT_* below).
SENTIMENT_COLOR = {"positive": "green", "neutral": "gray", "negative": "red", "mixed": "yellow"}

SUMMARY_SENTIMENT_COLOR = {"positive": "green", "negative": "red", "neutral_mixed": "gray"}
SUMMARY_SENTIMENT_LABEL = {"positive": "Positive", "negative": "Negative", "neutral_mixed": "Neutral/Mixed"}
SUMMARY_SENTIMENT_ORDER = ["negative", "neutral_mixed", "positive"]

_MARKDOWN_SPECIAL_CHARS = re.compile(r"([\\`*_{}\[\]()#+\-.!])")


def _escape_markdown(text: str) -> str:
    # Scraped web text can contain markdown-significant characters (a
    # stray "#" at line start renders as a giant heading, "_x_" as
    # italics, etc.) -- escape them so quoted excerpts render as plain
    # text instead of being reinterpreted as markdown structure.
    return _MARKDOWN_SPECIAL_CHARS.sub(r"\\\1", text)

st.set_page_config(page_title="Client Risk Scout", page_icon="🔎", layout="wide")

st.title("Client Risk Scout")
st.caption("Early reputational signal scanning to support talent representation decisions.")

for key in ("scan_result", "scan_name", "scan_role", "monitor_result"):
    st.session_state.setdefault(key, None)

with st.form("scan_form"):
    col1, col2 = st.columns(2)
    with col1:
        name_input = st.text_input("Client / prospect name", placeholder="Jane Doe")
    with col2:
        role_input = st.text_input("Role context", placeholder='e.g. "professional athlete, NBA"')
    submitted = st.form_submit_button("Run Scan", type="primary")

if submitted:
    name = name_input.strip()
    role_context = role_input.strip()
    if not name or not role_context:
        st.warning("Enter both a name and role context before running a scan.")
    else:
        with st.spinner(f"Scanning and classifying public signals for {name}..."):
            st.session_state.scan_result = scan_person(name, role_context)

        st.session_state.scan_name = name
        st.session_state.scan_role = role_context
        st.session_state.monitor_result = None


def _severity_dots(severity: int) -> str:
    return "●" * severity + "○" * (5 - severity)


result = st.session_state.scan_result

if result is not None:
    if "error" in result:
        st.error(result["error"])
    else:
        summary = result["summary"]
        classified_items = result["items"]
        overall_summary = result.get("overall_summary")

        st.subheader(f"Summary — {st.session_state.scan_name}")

        if overall_summary:
            st.markdown(f"**{_escape_markdown(overall_summary)}**")

        top_cols = st.columns(4)
        top_cols[0].metric("Findings", summary["items_analyzed"], border=True)
        top_cols[1].metric("Sources reviewed", summary["sources_reviewed"], border=True)
        top_cols[2].metric("Unique domains", summary["unique_domains"], border=True)
        top_cols[3].metric(
            "Dominant topic",
            (summary["dominant_topic"] or "—").replace("_", " ").title(),
            border=True,
        )

        st.caption("Sentiment breakdown")
        sentiment_cols = st.columns(3)
        for col, sentiment in zip(sentiment_cols, SUMMARY_SENTIMENT_ORDER):
            with col:
                st.badge(SUMMARY_SENTIMENT_LABEL[sentiment], color=SUMMARY_SENTIMENT_COLOR[sentiment])
                st.metric(
                    label=SUMMARY_SENTIMENT_LABEL[sentiment],
                    value=f"{summary['sentiment_pct'].get(sentiment, 0)}%",
                    label_visibility="collapsed",
                )

        st.caption(summary["confidence_note"])

        st.divider()

        if not classified_items:
            st.info("No items could be classified.")
        else:
            # Sorted by recency-weighted score, not raw severity, so a very
            # recent moderate finding can surface above an old, long-settled
            # severe one -- the raw severity number is still shown as-is on
            # each card, this only affects ordering.
            sorted_items = sorted(classified_items, key=lambda item: item["weighted_score"], reverse=True)
            for item in sorted_items:
                with st.container(border=True):
                    badge_cols = st.columns([1, 1, 2, 4])
                    with badge_cols[0]:
                        st.badge(item["sentiment"].title(), color=SENTIMENT_COLOR.get(item["sentiment"], "gray"))
                    with badge_cols[1]:
                        st.badge(item["topic"].replace("_", " ").title(), color="blue")
                    with badge_cols[2]:
                        severity_caption = f"{_severity_dots(item['severity'])}  Severity {item['severity']}/5"
                        if item.get("event_timeframe"):
                            severity_caption += f" · {item['event_timeframe'].title()}"
                        st.caption(severity_caption)
                    with badge_cols[3]:
                        st.caption(item["evidence_type"].replace("_", " ").title())

                    if not item.get("about_subject", True):
                        st.badge(
                            f"Not directly about {st.session_state.scan_name} — excluded from sentiment stats",
                            color="gray",
                            icon=":material/info:",
                        )

                    highlight_text = item.get("highlight_text")
                    if highlight_text:
                        st.markdown(f"*“{_escape_markdown(highlight_text)}”*")

                    if item.get("rationale"):
                        st.caption(item["rationale"])

                    sources = item.get("sources", [])
                    if len(sources) > 1:
                        st.caption(f"Reported by {len(sources)} outlets")
                    links = []
                    for source in sources:
                        label = source["source_domain"]
                        if source.get("published_date"):
                            label += f" · {source['published_date']}"
                        links.append(f"[{label}]({source['url']})")
                    if links:
                        st.markdown(" &nbsp;·&nbsp; ".join(links))

st.divider()
st.subheader("Ongoing Monitoring")

webhook_url = st.text_input(
    "Webhook URL",
    value="https://your-webhook-endpoint.example.com",
    key="webhook_url_input",
)

if st.button("Enable standing monitor for this client"):
    if not st.session_state.scan_name:
        st.warning("Run a scan first so there's a client name and role context to monitor.")
    else:
        with st.spinner("Creating monitor..."):
            monitor_result = create_monitor(
                st.session_state.scan_name, st.session_state.scan_role, webhook_url
            )
        st.session_state.monitor_result = monitor_result

if st.session_state.monitor_result is not None:
    monitor_result = st.session_state.monitor_result
    if "error" in monitor_result:
        st.error(monitor_result["error"])
    else:
        st.success(
            f"Monitor created — ID: `{monitor_result['id']}`\n\n"
            f"Webhook secret (shown once — save it now): `{monitor_result['webhook_secret']}`"
        )
        st.caption("This same query will now run automatically once per day; new results are pushed to your webhook URL.")
