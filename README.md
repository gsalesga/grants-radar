# grants-radar

[![CI](https://github.com/gsalesga/grants-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/gsalesga/grants-radar/actions/workflows/ci.yml)

**A deterministic, auditable radar for public grant calls, designed for AI-agent workflows.**

grants-radar collects grant calls from Spain's public **BDNS API** (National Grants Database) and from official RSS/Atom feeds such as the **BOE**. It scores each call against a profile you write in a config file and hands only the relevant calls to an AI or human reviewer. Then it publishes alerts and a self-contained HTML dashboard.

Plain Python does everything it can (collect, deduplicate, score, fingerprint, validate and render). The reviewer, often an LLM agent, is used only where judgement is needed. SHA-256 fingerprints skip work whose inputs have not changed, so a weekly run with no news costs nothing.

- Pure Python 3.10+ standard library, no dependencies
- Profile, weights and thresholds come only from config; no rules are hardcoded
- Offline mode with fixtures, and a fully fictional demo
- Optional AI review with the xAI (Grok) API, off by default, with a no-network `--dry-run`
- JSON Schemas for every data file, with a built-in validator
- Append-only run log with input and output fingerprints

## What's new in 0.2.0

- Optional AI review with the xAI (Grok) API: `review --provider xai`, with a no-network `--dry-run`, a per-run `--limit` and the API key read only from the environment.
- Fixed response format: requests use structured outputs (`response_format` with `type: json_schema`), and every reply is validated locally against `schemas/review_result.schema.json`.
- New section: [How I use it day to day with Grok Bot](#how-i-use-it-day-to-day-with-grok-bot).
- The default pipeline (`fetch`, `pre`, `post`) is unchanged and stays offline and deterministic.

## How it works

```mermaid
flowchart LR
    A[BDNS public API] --> F[fetch]
    B[RSS / Atom feeds] --> F
    F -->|data/grants.json| P[pre: rules scoring<br/>SHA-256 input fingerprint]
    P -->|reports/review_queue.json| R{{AI or human review}}
    R -->|data/evaluations.json| Q[post: validate, tracking,<br/>alerts, dashboard]
    Q -->|unchanged fingerprint| S[skip regeneration]
    Q --> D[reports/dashboard.html<br/>reports/alerts.json]
```

| Step | What it does | Deterministic |
|------|--------------|---------------|
| `fetch` | BDNS sweep by configurable segments (administration, regions, keywords) plus feeds, deduplicated by call number | yes |
| `pre` | 0-100 rule score (eligibility, interest, urgency, effort), writes the review queue. Skipped when the input fingerprint has not changed | yes |
| review | An AI agent or a person confirms or overrides each queued decision | no (your choice) |
| `post` | Validates schemas, syncs tracking, builds alerts and the dashboard. Skips writing when the dashboard fingerprint has not changed | yes |

### Scoring

```
score = w_eligibility * eligibility + w_interest * interest + w_urgency * urgency + w_effort * (100 - effort)
```

- **Eligibility** is based on region and beneficiary type matches, excluded keywords and a minimum budget. Unknown fields get partial credit.
- **Interest** adds up the weighted keyword hits and caps them at `interest_saturation`.
- **Urgency** uses configurable bands of days left. An unknown deadline gets a neutral value.
- **Effort** takes the highest-effort keyword found (for example, `consortium`).
- Decision: `pursue` at or above `thresholds.pursue`, `watch` at or above `thresholds.watch`, otherwise `discard`. An ineligible or closed call always scores 0.

### Alerts

`deadline_critical`, `deadline_warning`, `expired_while_pursuing`, `stale_review`, `review_outdated` (the grant changed after it was reviewed, detected by SHA-256) and `unreliable_open_flag` (the source says "open" but the deadline has passed).

## Quickstart (offline, fictional data)

```bash
git clone https://github.com/gsalesga/grants-radar.git
cd grants-radar
python3 examples/fictional_workflow.py          # full flow in a temp folder
python3 -m unittest discover -s tests -v        # offline test suite
```

Step by step:

```bash
export GRANTS_RADAR_TODAY=2026-03-02            # fixed date so the demo is reproducible
python3 -m grants_radar --dir demo init
python3 -m grants_radar --dir demo fetch --offline-fixture examples/fictional_grants.json
python3 -m grants_radar --dir demo pre          # -> demo/reports/review_queue.json
# review: write demo/data/evaluations.json (see grants_radar/schemas/evaluation.schema.json)
python3 -m grants_radar --dir demo post         # -> demo/reports/dashboard.html
python3 -m grants_radar --dir demo alerts
```

## Quickstart (live)

```bash
python3 -m grants_radar --dir radar init
# edit radar/config.json (your profile) and radar/sources.json (segments, feeds)
python3 -m grants_radar --dir radar fetch --since 2026-01-01
python3 -m grants_radar --dir radar pre
# let your AI agent or a person review radar/reports/review_queue.json
python3 -m grants_radar --dir radar post
```

BDNS texts are in Spanish, so write keyword segments and profile keywords in Spanish when you run against live data. Feeds are disabled by default in `sources.example.json`. Enable them once you have checked each source's terms.

## Optional AI Review with Grok (xAI API)

**The default pipeline stays offline and deterministic.** Nothing in `fetch`, `pre` or `post` calls a language model or needs an API key. The `review` command is an opt-in shortcut for the "AI or human review" step: it sends the calls waiting in `reports/review_queue.json` to the xAI API (OpenAI-compatible `https://api.x.ai/v1/chat/completions`) and writes standard `evaluation` records (`reviewer: "ai"`) to `data/evaluations.json`, ready for `post`.

```bash
# 1. Preview exactly what would be sent. No network call, no API key needed.
python3 -m grants_radar --dir demo review --provider xai --dry-run --limit 2

# 2. Real review (needs a key from the xAI console)
export XAI_API_KEY="your-key"                      # read from the environment only
export GRANTS_RADAR_XAI_MODEL="grok-4.7"           # optional; --model wins over this variable
python3 -m grants_radar --dir demo review --provider xai --limit 5
python3 -m grants_radar --dir demo post            # publish the reviewed evaluations
python3 -m grants_radar --dir demo validate
```

How it behaves:

- **Key handling:** `XAI_API_KEY` is read from the environment, sent only in the `Authorization` header, and never written to disk, printed or included in error messages. Without it, `review` stops with a clear error before sending anything (`--dry-run` does not need it).
- **Model:** `--model` first, then `GRANTS_RADAR_XAI_MODEL`, then the documented default `grok-4.7`. Check the [xAI model list](https://docs.x.ai/docs/models) and override the default whenever you like.
- **Cost control:** `--limit` defaults to 10 calls per run. Reviewed calls leave the queue, so you can repeat the command.
- **What the model decides:** the four sub-scores (eligibility, interest, urgency, effort), a decision and short reasons. The final 0-100 score is **recomputed locally** with your `config.json` weights, an ineligible or closed call is always forced to `discard`, and every record is validated against `evaluation.schema.json` before it is saved.
- **Fixed response format:** every request asks for [structured outputs](https://docs.x.ai/docs/guides/structured-outputs) with `response_format: {"type": "json_schema", "json_schema": {"name": "grant_review", "strict": true, "schema": ...}}`. The schema is [`grants_radar/schemas/review_result.schema.json`](grants_radar/schemas/review_result.schema.json): four integer sub-scores from 0 to 100, a `decision` (`pursue`, `watch` or `discard`) and 1 to 6 short `reasons`, with no extra fields. The parsed reply is still checked locally against the same schema; a reply that does not match is treated as a bad reply.
- **Bad replies:** a malformed or invalid reply skips only that call (it stays in the queue and the command exits with code 2). A network or API error aborts the run (exit code 2); reviews already completed in that run are kept.
- **What is sent:** the generic profile from `config.json` and the public fields of each call (title, organisation, purpose, regions, beneficiaries, budget, dates, URL). Call text is treated as untrusted data in the prompt. Do not put private information in your profile.
- **Audit trail:** each real run appends a `review` entry to `data/run_log.json`.
- Standard library only (`urllib.request`, `json`, `os`). The tests mock `urlopen`, so the suite stays 100 % offline.

## How I use it day to day with Grok Bot

I run my grant tracking through a Grok Bot assistant. It follows written instructions kept as plain files, and it does the routine work with this command-line tool: collect new calls, score them against my profile, and publish alerts and the dashboard. The deterministic steps stay in Python, so the assistant only spends effort where judgement is needed.

The assistant is also the reviewer. It reads the calls waiting in the review queue, decides which ones to pursue, watch or discard, and writes the evaluations that `post` publishes. The reviewed calls are then followed as tickets in an [agent-ticket-ledger](https://github.com/gsalesga/agent-ticket-ledger): each grant becomes a ticket with its deadlines, follow-up items and notes, so the state of every application lives in one auditable place.

The optional `review` command with the xAI API is the way to get the same kind of Grok review without Grok Bot. It asks the API for a fixed JSON response, checks it locally and saves standard evaluation records, so the rest of the pipeline does not care who did the review.

## CLI reference

```
python3 -m grants_radar [--dir DIR] [--config FILE] [--sources FILE] [--today YYYY-MM-DD] [--json] <command>
```

| Command | Description |
|---------|-------------|
| `init [--force]` | Create the working directory with config, sources and empty data files |
| `fetch [--offline-fixture FILE] [--since DATE]` | Collect calls from BDNS and feeds, or from a local fixture |
| `pre [--force]` | Rule scoring and review queue (skipped if inputs unchanged) |
| `review --provider xai [--dry-run] [--model NAME] [--limit N]` | Optional AI review of the queued calls with the xAI (Grok) API (see above) |
| `post [--force]` | Validate, sync tracking, alerts, dashboard JSON and HTML (skipped if unchanged) |
| `validate` | Check every data file against the JSON Schemas (exit code 1 on errors) |
| `alerts` | Print current alerts |
| `render-dashboard [--output FILE]` | Render `reports/dashboard.json` as a static HTML page with no scripts or external assets |

Exit codes: `0` ok, `1` validation errors, `2` configuration or runtime error.

Environment variables: `GRANTS_RADAR_DIR`, `GRANTS_RADAR_CONFIG`, `GRANTS_RADAR_SOURCES`, `GRANTS_RADAR_DATA_DIR`, `GRANTS_RADAR_REPORTS_DIR`, `GRANTS_RADAR_TODAY`, `GRANTS_RADAR_SCHEMAS`. For the optional review: `XAI_API_KEY` and `GRANTS_RADAR_XAI_MODEL`. CLI flags take precedence.

## Repository layout

```
grants_radar/          package: bdns.py, feeds.py, scoring.py, alerts.py, pipeline.py,
                       dashboard.py, schema.py, config.py, cli.py,
                       grok_reviewer.py (optional xAI review)
grants_radar/schemas/  grant, evaluation, tracking and run_log JSON Schemas
config.example.json    example scoring profile (generic)
sources.example.json   public national sources (BDNS, BOE) and data reuse notice
examples/              fictional fixture, fictional RSS feed and end-to-end demo
tests/                 offline unittest suite (mocked HTTP, XML and xAI API)
```

A working directory contains `config.json`, `sources.json`, `data/` (grants, evaluations, tracking, state, run log) and `reports/` (review queue, alerts, dashboard).

## Public data reuse

Grant data comes from the **Base de Datos Nacional de Subvenciones (BDNS)**, published by Spain's Ministry of Finance (IGAE) on the public [InfoSubvenciones](https://www.infosubvenciones.es) portal, and from official gazettes such as the [BOE](https://www.boe.es). You may reuse it under each source's terms: cite the source, keep the meaning of the data intact and do not imply endorsement. grants-radar is an independent project and is not affiliated with any public administration. Always check the official call before you apply.

## Known limitations of the BDNS API

- The `abierto` (open) flag is **not reliable on its own**. Calls can stay flagged as open after their deadline. grants-radar stores the flag as `raw_open_flag`, works out status from the dates and raises `unreliable_open_flag` alerts.
- Many deadlines are given only as free text (for example, "15 business days from publication"). In that case `close_date` is `null` and the text is kept in `deadline_text` for the reviewer.
- Beneficiary tagging is inconsistent, so filtering searches by beneficiary type can drop relevant calls. Use broad segments and let the profile decide.
- The API has no formal versioned contract. The client retries with backoff, records errors per segment and never fails the whole sweep because one segment failed.
- Some official sites reject requests without a browser User-Agent. The client sends an identifying User-Agent, and you can plug in your own transport.

## Fictional data

Every record in `examples/` and `tests/` is **invented**: codes such as `BDNS-000001`, organisations such as *Example Foundation* and *Sample Municipality*, and regions such as *RegionA*. None of them describe a real grant call.

## Recommended topics

`public-grants` `bdns` `python` `deterministic-ai` `ai-agents` `grok-bot` `open-data`

## License

[MIT](LICENSE)
