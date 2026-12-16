# Client Risk Scout

A prototype for talent agencies. Before signing a public figure (an athlete,
an actor, a creator), an agency wants to know if there's a story about them
that could hurt the agency or its other clients. Today someone does that by
googling for an afternoon. This tool does a first pass with one search and
shows its sources for every finding, so a person can check them and decide.

It is built for **public figures in a representation context**: it searches
news coverage only, and every finding links to the articles it came from.

## What it does

1. **Scan.** You enter a name and a role ("professional athlete, NBA"). One
   call to the [Exa](https://exa.ai) search API runs four queries at once:
   general reputation, controversy and allegations, praise and support, and
   past legal disputes.
2. **Classify.** Exa returns structured output: each finding gets a
   sentiment, a topic, a 1–5 severity, an evidence type (direct quote,
   reported fact, opinion, speculation) and a timeframe (current, recent,
   historical). Duplicate coverage of the same story is merged into one
   finding.
3. **Rank.** Findings are sorted by severity weighted by timeframe and number
   of sources, so a current story covered by several outlets ranks above an
   old one from a single outlet. The raw severity is still shown on every
   card.
4. **Monitor (optional).** One click creates a daily Exa monitor for the same
   person that sends new results to a webhook.

## Design choices that came from testing

- **Balanced queries.** Exa weights the lead query most heavily. When the
  lead query asked about controversy, the whole result set skewed negative,
  so the lead query is now neutral and the controversy angle is one of the
  additional queries. A separate query looks for praise so positive coverage
  isn't crowded out.
- **Career history gets its own query.** A single breaking story could push
  older but significant history (lawsuits, plagiarism claims) out of the
  results, so one query asks for it directly.
- **When the event happened, not when it was published.** A retrospective
  published last week about something from 1978 is "historical". Only the
  event's timeframe affects ranking.
- **Who the story is about.** A finding about a relative or a company the
  person runs is marked "not directly about" them, kept at low severity
  unless they're implicated, and left out of the sentiment totals.
- **No citation, no finding.** Anything the model returns without a source
  URL is dropped.
- **Plain-text rendering.** Quoted web text is escaped so stray Markdown in a
  scraped excerpt can't change the page layout.
- **Fixed categories in the prompt.** Exa's output schema doesn't support
  `enum`, so allowed values are listed in each field's description. Without
  that, `topic` drifted to free text.

## Limits

- It reads what's findable in news coverage, not a representative sample of
  public opinion. The app says so under every summary.
- Classification is done by a model and can be wrong. It's a starting point
  for a person's review, not a verdict.
- No automated tests or evaluation set yet. That's the next step: a set of
  hand-labeled public figures to measure how often severity and sentiment
  match a human reviewer.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # add your EXA_API_KEY
streamlit run app.py
```

## Layout

- `app.py`: the Streamlit interface
- `src/exa_client.py`: the search queries, the classification prompt and
  schema, validation and ranking
- `src/monitor.py`: creates the daily monitor

Built with Python, Streamlit and the Exa API.
