# grants-radar

[![CI](https://github.com/gsalesga/grants-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/gsalesga/grants-radar/actions/workflows/ci.yml)

**A deterministic, auditable radar for public grant calls, designed for AI-agent workflows.**

grants-radar collects grant calls from Spain's public **BDNS API** (National Grants Database) and from official RSS/Atom feeds such as the **BOE**. It scores each call against a profile you write in a config file and hands only the relevant calls to an AI or human reviewer. Then it publishes alerts and a self-contained HTML dashboard.

Plain Python does everything it can (collect, deduplicate, score, fingerprint, validate and render). The reviewer, often an LLM agent, is used only where judgement is needed. SHA-256 fingerprints skip work whose inputs have not changed, so a weekly run with no news costs nothing.

- Pure Python 3.10+ standard library, no dependencies
- Profile, weights and thresholds come only from config; no rules are hardcoded
- Offline mode with fixtures, and a fully fictional demo
- JSON Schemas for every data file, with a built-in validator
- Append-only run log with input and output fingerprints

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

## CLI reference

```
python3 -m grants_radar [--dir DIR] [--config FILE] [--sources FILE] [--today YYYY-MM-DD] [--json] <command>
```

| Command | Description |
|---------|-------------|
| `init [--force]` | Create the working directory with config, sources and empty data files |
| `fetch [--offline-fixture FILE] [--since DATE]` | Collect calls from BDNS and feeds, or from a local fixture |
| `pre [--force]` | Rule scoring and review queue (skipped if inputs unchanged) |
| `post [--force]` | Validate, sync tracking, alerts, dashboard JSON and HTML (skipped if unchanged) |
| `validate` | Check every data file against the JSON Schemas (exit code 1 on errors) |
| `alerts` | Print current alerts |
| `render-dashboard [--output FILE]` | Render `reports/dashboard.json` as a static HTML page with no scripts or external assets |

Exit codes: `0` ok, `1` validation errors, `2` configuration or runtime error.

Environment variables: `GRANTS_RADAR_DIR`, `GRANTS_RADAR_CONFIG`, `GRANTS_RADAR_SOURCES`, `GRANTS_RADAR_DATA_DIR`, `GRANTS_RADAR_REPORTS_DIR`, `GRANTS_RADAR_TODAY`, `GRANTS_RADAR_SCHEMAS`. CLI flags take precedence.

## Repository layout

```
grants_radar/          package: bdns.py, feeds.py, scoring.py, alerts.py, pipeline.py,
                       dashboard.py, schema.py, config.py, cli.py
grants_radar/schemas/  grant, evaluation, tracking and run_log JSON Schemas
config.example.json    example scoring profile (generic)
sources.example.json   public national sources (BDNS, BOE) and data reuse notice
examples/              fictional fixture, fictional RSS feed and end-to-end demo
tests/                 offline unittest suite (mocked HTTP and XML)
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
