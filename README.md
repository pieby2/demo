# Alcovia assistant tools

[Try the recorded walkthrough](https://pieby2.github.io/demo/) or open the [local interactive UI](http://127.0.0.1:8000/demo/) after startup. Run `python capture_demo.py` to refresh the hosted examples from an isolated test client.

Run from the repository root with Python 3.11 and [uv](https://docs.astral.sh/uv/). No API keys or external services are needed.

```sh
uv run --no-project --with-requirements requirements.txt python -m uvicorn main:app
```

With pip, install once with `python -m pip install -r requirements.txt`, then run `python -m uvicorn main:app`. Use one worker. Inspect [GET /tools](http://127.0.0.1:8000/tools) for schemas and guidance. POST JSON to `/tools/{name}`. Tool outcomes use HTTP 200 and the assignment's `ok` envelope.

## Verify

```sh
uv run --no-project --with-requirements requirements.txt python -m pytest -q
```

Start with **test_two_families_restart_and_reset**. P001 tries to move S005 and learns nothing about it. P014 moves it successfully. The test checks the schedule, one log entry, restart recovery and reset. Tests use temporary logs.

GitHub Actions checks Python 3.11 and 3.12, Ruff and 90% minimum statement coverage. Hypothesis generates caller combinations, quota sequences and UTC overlaps. Three progress dates use DD/MM/YYYY. Normalize them to ISO before filtering and sorting.

## Decisions driven by the data

| Finding | Behavior and test |
|---|---|
| Two Aaravs, siblings and a student with two parents | Check both sides of each relationship before matching names. Return every visible match. See `test_names_and_siblings`. |
| S010 contains instructions in an internal note. S011 lacks a family summary. | Expose only family summaries to all roles, with null for missing text. Never substitute internal notes. See `test_no_private_notes`. |
| S006 is stale, S007 uses UTC and S057 repeats | Compare instants against meta.json. Upcoming means future and scheduled. Past excludes cancellations. Unfiltered lists include them. Collapse identical IDs. See `test_clock_and_duplicates`. |
| ST015 has no roadmap | Return not_found only after authorization. Missing and unrelated IDs both yield forbidden. |
| FAQ versions disagree | Filter internal entries to coaches, then keep the newest per question. Rank by inverse-frequency weighted keyword overlap and return an empty list without a supported match. See `test_faq_visibility_and_freshness`. |
| F017 and winter break | Require 12 hours before the original start. Count three successful moves per student per IST request month across callers, starting at zero. Keep S068 visible but reject slots overlapping Dec 30–Jan 3 inclusive. See `test_notice_boundary`, `test_quota_shared_by_family` and `test_winter_break`. |

Only active students' future scheduled bookings can move. Require an explicit offset and reject student or mentor overlaps. Adjacent slots are valid. A process lock serializes checks, appends and reset. Successful actions append to local `actions_log.jsonl`. No notifications are sent. POST `/reset` empties the log and restores source data.

**Trust boundary.** The calling app authenticates the supplied identity. Keep this assessment service local. Reset is unrestricted for the test runner, and the log can contain private feedback.
