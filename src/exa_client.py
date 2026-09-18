from __future__ import annotations

import math
import os
import re
import time
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlparse

from exa_py import Exa

exa = Exa(api_key=os.environ["EXA_API_KEY"])

_MAX_RETRIES = 3
_RETRY_DELAY_SECONDS = 2

_SENTIMENTS = {"positive", "neutral", "negative", "mixed"}
_TOPICS = {"conduct", "controversy_allegation", "professional_reputation", "public_reaction", "other"}
_EVIDENCE_TYPES = {"direct_quote", "reported_fact", "opinion_commentary", "speculation"}
_EVENT_TIMEFRAMES = {"current", "recent", "historical"}
# Drives weighted_score AND the aggregate sentiment tally (see _summarize),
# keyed off the model's judgment of the underlying event's timing -- not
# source publish dates, which can be recent write-ups of old events (see
# event_timeframe's schema description). Current is meant to dominate, not
# just edge out recent/historical -- a person's present-day standing is
# what this tool is actually assessing.
_EVENT_TIMEFRAME_WEIGHT = {"current": 1.0, "recent": 0.25, "historical": 0.1}

_CONFIDENCE_NOTE = (
    "This reflects an Exa-synthesized reading of web mentions found under this methodology, "
    "not a representative sample of public opinion."
)

# outputSchema has no JSON-Schema `enum` support -- the only way to constrain
# a field to a fixed set of values is to spell them out in `description`.
# Dropping a description lets the field drift to free-text (verified: without
# it, "topic" came back as an arbitrary phrase instead of one of the five
# categories below).
_ITEM_SCHEMA_PROPERTIES = {
    "article_thesis": {
        "type": "string",
        "description": (
            "One sentence stating what this coverage itself is actually arguing or reporting "
            "about the person, in its own terms, decided BEFORE sentiment -- e.g. 'multiple "
            "outlets report X is embroiled in a harassment scandal' or 'fans and critics widely "
            "praised X's performance'. sentiment must follow directly from this thesis."
        ),
    },
    "sentiment": {"type": "string", "description": "One of: positive, neutral, negative, mixed"},
    "topic": {
        "type": "string",
        "description": "One of: conduct, controversy_allegation, professional_reputation, public_reaction, other",
    },
    "evidence_type": {
        "type": "string",
        "description": "One of: direct_quote, reported_fact, opinion_commentary, speculation",
    },
    "severity": {
        "type": "integer",
        "description": (
            "Integer 1-5. For negative findings, 1=trivial 5=severe. For positive/neutral "
            "findings, use this as a significance/prominence scale instead (1=minor mention, "
            "5=major, widely-covered positive story) -- it is not exclusively a risk score."
        ),
    },
    "event_timeframe": {
        "type": "string",
        "description": (
            "One of: current, recent, historical. Judge this from WHEN THE UNDERLYING EVENT "
            "ITSELF happened, not when an article about it was published -- a retrospective "
            "published last week about a 1978 incident is 'historical', not 'current'. "
            "current = the event/reaction is actively unfolding or happened within roughly the "
            "last 1-3 months. recent = within the last ~2 years. historical = older, being "
            "referenced or revisited rather than actively new."
        ),
    },
    "about_subject": {
        "type": "boolean",
        "description": (
            "true if the claim is fundamentally about this person's own actions, character, or "
            "statements; false if it's primarily about someone else in their circle and the "
            "person is only tangentially connected"
        ),
    },
    "rationale": {
        "type": "string",
        "description": (
            "One sentence explaining the classification -- if about_subject is false, say who "
            "the content is actually about instead"
        ),
    },
}

_OUTPUT_SCHEMA = {
    "type": "object",
    "required": ["items", "overall_summary"],
    "properties": {
        "items": {
            "type": "array",
            "description": (
                "One entry per distinct finding about the person, consolidating multiple sources "
                "that report the same underlying claim into a single item. This must reflect the "
                "ACTUAL BALANCE of coverage found, not just problems: if there is significant "
                "positive coverage, public support, tributes, awards, or praise, create items for "
                "those too with sentiment=positive. Do not produce a list that is only negative "
                "findings when positive coverage was also found in the search results -- an "
                "items list of all-negative entries for someone who is broadly well-regarded is "
                "a wrong answer, not a conservative one."
            ),
            "items": {
                "type": "object",
                "required": list(_ITEM_SCHEMA_PROPERTIES),
                "properties": _ITEM_SCHEMA_PROPERTIES,
            },
        },
        "overall_summary": {
            "type": "string",
            "description": (
                "2-4 sentence synthesis combining everything found across all items where "
                "about_subject is true into one overall reputational-risk narrative for this "
                "person -- the throughline across items, not a list of them. This must be "
                "consistent with the items list: if this summary describes the person as broadly "
                "well-regarded, the items list must contain positive items reflecting that, not "
                "only negative ones."
            ),
        },
    },
}

_SYSTEM_PROMPT_TEMPLATE = """You are screening public web coverage of {name} ({role_context}) for a
talent representation risk assessment.

For every item, work in two steps. STEP ONE: write article_thesis, one sentence stating what this
coverage itself is actually arguing or reporting about the person, in its own terms -- e.g. "outlets
report X is embroiled in a harassment scandal" or "fans and critics widely praised X's performance"
or "a relative asked fans to stop spreading fake content, thanking those who showed genuine
support". STEP TWO: set sentiment directly from that thesis, literally and without softening it:
  - Thesis is that the person is embroiled in controversy, scandal, conflict, or under public
    criticism/scrutiny -> negative. This applies even if they are the aggrieved party or are later
    vindicated -- public association with conflict is itself the reputational signal this tool
    exists to catch, and it is not softened by who is ultimately at fault.
  - Thesis is people expressing praise, support, admiration, or honoring the person -> positive.
  - Thesis contains a real, substantial controversy AND a SEPARATE, independently-sourced wave of
    real support or praise, roughly comparable in weight, in genuine tension -> mixed. The
    person's own denial, defense, or "it wasn't my decision" statement does NOT count as the
    positive side of that tension -- a subject defending themselves during a backlash is still
    part of the negative story, not a reason to call it mixed. If outside reaction is
    overwhelmingly one-sided (e.g. widespread boycott calls, mass public criticism) even though
    the subject disputes it, that is negative, not mixed.
  - Thesis is purely informational/descriptive with no real positive or negative charge about the
    person at all -> neutral.
Do NOT soften a negative thesis into neutral or positive because the person's broader legacy,
overall fanbase, or long-term reputation seems to withstand it -- that broader context belongs in
overall_summary, not in an individual item's sentiment. Conversely, a story about something bad
merely happening TO or AROUND the person -- they were impersonated, scammed, or a relative is
fielding online abuse aimed at trolls, not at them -- has a thesis that is not actually about them
being embroiled in anything, so judge it by what its own thesis says, not by the topic's unhappy
subject matter.

Before classifying each item, also evaluate WHO the content is actually about. A source can
mention the named person while its substantive claim is really about someone else -- a family
member, employee, co-founder, or a company they merely lead -- with the named person only
tangentially present (a bystander, a shared byline, "X's company did Y" where a different named
individual did Y). Do not let that kind of proximity inherit the full weight of someone else's
controversy: if the person themself isn't the one accused, acting, or being reacted to, mark it as
not about the subject and keep severity low (1-2) unless they are specifically implicated (e.g.
directly accused of ordering it, covering it up, or being complicit).

This search deliberately includes queries that hunt for controversy and risk signals -- that is
the tool's purpose -- but do not let that search bias distort your overall read. Judge sentiment
and the overall_summary on the actual balance of what was found, including genuine public support,
praise, or goodwill when it's there. If the person is broadly well-regarded, say so plainly rather
than manufacturing negativity because the query asked you to look for problems.

Judge event_timeframe from WHEN THE UNDERLYING EVENT ITSELF happened, never from when an article
about it was published -- a retrospective or obituary tribute published this week about something
from decades ago is "historical", not "current". A current, moderate finding is more relevant to
this person's present-day standing than an old, severe one that's no longer part of the public
conversation; call out in the rationale when timing is a meaningful factor either way.

Consolidate multiple sources reporting the same underlying finding into a single item rather than
repeating it."""

_ITEM_FIELD_RE = re.compile(r"^items\[(\d+)\]")


def _source_domain(url: str) -> str:
    return urlparse(url).netloc.removeprefix("www.")


def _is_valid(entry: dict) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("about_subject"), bool)
        and isinstance(entry.get("article_thesis"), str)
        and entry.get("sentiment") in _SENTIMENTS
        and entry.get("topic") in _TOPICS
        and entry.get("evidence_type") in _EVIDENCE_TYPES
        and entry.get("event_timeframe") in _EVENT_TIMEFRAMES
        and isinstance(entry.get("severity"), int)
        and 1 <= entry["severity"] <= 5
        and isinstance(entry.get("rationale"), str)
    )


def _citation_urls_by_item(grounding) -> dict[int, list[str]]:
    by_item: dict[int, list[str]] = {}
    for entry in grounding or []:
        match = _ITEM_FIELD_RE.match(entry.field)
        if not match:
            continue
        idx = int(match.group(1))
        urls = by_item.setdefault(idx, [])
        for citation in entry.citations:
            if citation.url not in urls:
                urls.append(citation.url)
    return by_item


def _parse_date(date_str: str | None) -> datetime | None:
    if not date_str:
        return None
    try:
        return datetime.fromisoformat(date_str.replace("Z", "+00:00"))
    except ValueError:
        return None


def _time_ago(most_recent: datetime | None) -> str | None:
    if most_recent is None:
        return None
    age_days = max((datetime.now(timezone.utc) - most_recent).days, 0)
    if age_days < 1:
        return "today"
    if age_days < 14:
        return f"{age_days} day{'s' if age_days != 1 else ''} ago"
    if age_days < 60:
        return f"{age_days // 7} week{'s' if age_days // 7 != 1 else ''} ago"
    if age_days < 730:
        return f"{age_days // 30} month{'s' if age_days // 30 != 1 else ''} ago"
    return f"{age_days // 365} year{'s' if age_days // 365 != 1 else ''} ago"


def _search_with_retry(query: str, **kwargs):
    last_exc = None
    for attempt in range(_MAX_RETRIES):
        try:
            return exa.search(query, **kwargs)
        except Exception as exc:
            last_exc = exc
            if attempt < _MAX_RETRIES - 1:
                time.sleep(_RETRY_DELAY_SECONDS * (attempt + 1))
    raise last_exc


def _source_count(entry: dict) -> int:
    return max(len(entry.get("sources", [])), 1)


def _tally_weight(entry: dict) -> float:
    # How much one finding counts toward the aggregate sentiment tally and
    # the card sort order: current findings should dominate over recent/
    # historical ones (this tool assesses present-day standing, not a
    # lifetime batting average), and a finding corroborated by many outlets
    # should count for more than a single-source one, on a log scale so 12
    # sources doesn't drown out everything else entirely.
    timeframe_weight = _EVENT_TIMEFRAME_WEIGHT.get(entry.get("event_timeframe"), 0.1)
    source_weight = math.log2(_source_count(entry) + 1)
    return timeframe_weight * source_weight


def _summarize(classified: list[dict], num_raw_results: int, unique_domains: int) -> dict:
    # Sentiment aggregates describe the subject's OWN reputation -- an item
    # about someone in their circle (about_subject=False) would skew that
    # even at low severity, so it's excluded here (it still appears in the
    # item list and counts toward items_analyzed).
    on_subject = [entry for entry in classified if entry["about_subject"]]
    sentiment_weight = Counter()
    total_weight = 0
    for entry in on_subject:
        weight = _tally_weight(entry)
        sentiment_weight[entry["sentiment"]] += weight
        total_weight += weight

    def pct(*sentiments: str) -> int:
        count = sum(sentiment_weight.get(s, 0) for s in sentiments)
        return round(100 * count / total_weight) if total_weight else 0

    sentiment_pct = {
        "positive": pct("positive"),
        "negative": pct("negative"),
        "neutral_mixed": pct("neutral", "mixed"),
    }

    topic_weight = Counter()
    for entry in on_subject:
        topic_weight[entry["topic"]] += _tally_weight(entry)
    dominant_topic = topic_weight.most_common(1)[0][0] if topic_weight else None

    return {
        "items_analyzed": len(classified),
        "sources_reviewed": num_raw_results,
        "unique_domains": unique_domains,
        "sentiment_pct": sentiment_pct,
        "dominant_topic": dominant_topic,
        "confidence_note": _CONFIDENCE_NOTE,
    }


def scan_person(name: str, role_context: str, num_results: int = 36) -> dict:
    """Search + classify in a single Exa call: the main query plus two
    additional_queries angles cover "controversy", "general reputation",
    and -- explicitly, so positive coverage isn't crowded out by the two
    risk-seeking queries -- "public support/praise", and output_schema has
    Exa itself synthesize the classification. No second LLM provider needed.
    """
    # The lead query gets disproportionate weight in how Exa blends results
    # across additional_queries (verified: leading with the "controversy"
    # framing skewed the entire result set negative, even with positive- and
    # neutral-framed additional_queries alongside it). Leading with a
    # neutral/inclusive framing and putting "controversy" itself in
    # additional_queries produces a genuinely balanced corpus instead.
    # category="news" also cut out junk homepage-only matches that were
    # eating into num_results without contributing real content.
    query = f"Recent public reputation, reception, tributes, and reactions to {name}, a {role_context}"
    additional_queries = [
        f"Firsthand accounts, reports, or discussion describing controversy, allegations, "
        f"or negative incidents involving {name}, a {role_context}",
        f"Tributes, legacy, praise, admiration, and positive public sentiment about {name}, a {role_context}",
        # A single dominant current story (verified: a breaking scandal) can
        # crowd out older-but-significant history in the two queries above,
        # since Exa's ranking favors what's most newsworthy right now. This
        # angle explicitly goes after career-spanning legal/controversy
        # history so it isn't lost to whatever's trending today.
        f"Lawsuits, legal disputes, plagiarism claims, and past controversies involving {name}, "
        f"a {role_context}, throughout their career",
    ]

    try:
        response = _search_with_retry(
            query,
            type="deep-lite",
            num_results=num_results,
            category="news",
            additional_queries=additional_queries,
            system_prompt=_SYSTEM_PROMPT_TEMPLATE.format(name=name, role_context=role_context),
            output_schema=_OUTPUT_SCHEMA,
            contents={"highlights": {"query": "the specific claim or incident described", "maxCharacters": 300}},
        )
    except Exception as exc:
        return {"error": f"Exa API call failed: {exc}"}

    if not response.results:
        return {"error": f"No public signals were found for {name} in this role context."}

    if not response.output or not isinstance(response.output.content, dict):
        return {"error": "Exa response had no structured output"}

    raw_items = response.output.content.get("items")
    if not isinstance(raw_items, list):
        return {"error": "Exa structured output was missing an items list"}

    results_by_url = {result.url: result for result in response.results}
    citation_urls_by_item = _citation_urls_by_item(response.output.grounding)

    classified = []
    for i, entry in enumerate(raw_items):
        if not _is_valid(entry):
            continue

        sources = []
        highlight_text = None
        for url in citation_urls_by_item.get(i, []):
            result = results_by_url.get(url)
            published_date = getattr(result, "published_date", None) if result else None
            sources.append({"url": url, "source_domain": _source_domain(url), "published_date": published_date})
            if not highlight_text and result is not None and result.highlights:
                highlight_text = result.highlights[0]

        if not sources:
            continue  # no citation -> can't show a source link, so not usable

        # most_recent/time_ago is "when was this most recently covered", a
        # different thing from event_timeframe ("when did this happen") --
        # a retrospective published last week about a 1978 incident has a
        # recent most_recent_date but a historical event_timeframe. Only
        # event_timeframe (the model's read of the actual content) drives
        # weighted_score; most_recent_date is kept as supplementary info.
        parsed_dates = [d for d in (_parse_date(s["published_date"]) for s in sources) if d is not None]
        most_recent = max(parsed_dates) if parsed_dates else None

        classified.append({
            **entry,
            "sources": sources,
            "highlight_text": highlight_text,
            "most_recent_date": most_recent.isoformat() if most_recent else None,
            "time_ago": _time_ago(most_recent),
            # Sort key, not a displayed score: severity stays the honest
            # 1-5 rating shown on the card; this just lets a current,
            # moderately severe, widely-corroborated finding surface above
            # an old, severe-but-settled, single-source one, without hiding
            # any individual finding's own severity or source count.
            "weighted_score": entry["severity"] * _tally_weight({**entry, "sources": sources}),
        })

    unique_domains = {_source_domain(result.url) for result in response.results}

    overall_summary = response.output.content.get("overall_summary")
    if not isinstance(overall_summary, str) or not overall_summary.strip():
        overall_summary = None

    return {
        "items": classified,
        "summary": _summarize(classified, len(response.results), len(unique_domains)),
        "overall_summary": overall_summary,
    }
