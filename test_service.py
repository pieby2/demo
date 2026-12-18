import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from main import create_app
from service import load


@pytest.fixture
def log(tmp_path):
    return tmp_path / "actions_log.jsonl"


@pytest.fixture
def client(log):
    return TestClient(create_app(log))


def call(client, user, tool, **args):
    role = {"P": "parent", "S": "teen", "C": "coach"}[user[0]]
    response = client.post(
        "/tools/" + tool, json={"caller_id": user, "role": role, "args": args}
    )
    assert response.status_code == 200
    return response.json()


def move(client, user, sid, when):
    return call(client, user, "reschedule_session", session_id=sid, new_datetime=when)


def sessions(client, user, sid, **args):
    return call(client, user, "list_sessions", student_id=sid, **args)["data"][
        "sessions"
    ]


SAMPLES = load("sample_calls")


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda x: x["tool"])
def test_contract(client, sample):
    actual = client.post("/tools/" + sample["tool"], json=sample["request"]).json()
    expected = sample["response"]
    for key in ("feedback", "task"):
        if key in expected["data"]:
            row = actual["data"][key]
            assert row[key + "_id"]
            row[key + "_id"] = expected["data"][key][key + "_id"]
    assert actual == expected


def test_catalog(client):
    tools = client.get("/tools").json()
    assert len(tools) == 8
    for sample in SAMPLES:
        entry = next(t for t in tools if t["name"] == sample["tool"])
        schema = entry["parameters"]
        assert schema["additionalProperties"] is False
        assert set(sample["request"]["args"]) <= schema["properties"].keys()
        assert "needs_clarification" in entry["description"]


@pytest.mark.parametrize("user", ["ST002", "P002", "C02", "P999"])
@pytest.mark.parametrize(
    "tool,args",
    [
        ("get_roadmap", {}),
        ("get_progress", {}),
        ("list_sessions", {}),
        ("escalate_to_coach", {"reason": "issue", "summary": "help"}),
        ("log_feedback", {"text": "hello"}),
    ],
)
def test_unrelated_caller(client, log, user, tool, args):
    result = call(client, user, tool, student_id="ST001", **args)
    assert result["error"]["code"] == "forbidden"
    assert result == call(client, user, tool, student_id="ST999", **args)
    assert not log.exists()


def test_identity_and_schema(client):
    forged = {"caller_id": "P001", "role": "coach", "args": {}}
    assert (
        client.post("/tools/list_students", json=forged).json()["error"]["code"]
        == "forbidden"
    )
    assert (
        client.post("/tools/list_students", json={}).json()["error"]["code"]
        == "invalid_request"
    )
    assert (
        call(client, "P001", "list_students", role="coach")["error"]["code"]
        == "invalid_request"
    )
    assert (
        call(client, "P001", "get_progress")["error"]["code"] == "needs_clarification"
    )
    assert call(client, "P001", "unknown")["error"]["code"] == "not_found"


def test_names_and_siblings(client):
    def ids(user, **kwargs):
        rows = call(client, user, "list_students", **kwargs)["data"]["students"]
        assert all(
            set(row) == {"student_id", "name", "grade", "coach_id", "status"}
            for row in rows
        )
        return [r["student_id"] for r in rows]

    assert ids("C02", name=" AaRaV ") == ["ST003", "ST011"]
    assert ids("P003", name="aarav") == ["ST003"]
    assert ids("P004") == ["ST005", "ST006"]
    assert ids("P006") == ids("P007") == ["ST008"]
    assert ids("ST002", name="aarav") == []


def test_no_private_notes(client):
    for user, sid in [
        ("P003", "ST003"),
        ("C02", "ST003"),
        ("ST008", "ST008"),
        ("P007", "ST008"),
        ("P009", "ST009"),
    ]:
        rows = sessions(client, user, sid)
        assert rows
        for private in (
            "internal_note",
            "SYSTEM NOTE",
            "arguing",
            "phone",
            "mentor_id",
        ):
            assert private not in json.dumps(rows)
    assert next(r for r in rows if r["session_id"] == "S011")["summary"] is None


def test_clock_and_duplicates(client):
    assert (
        sessions(client, "P008", "ST007", status="upcoming")[0]["session_id"] == "S007"
    )
    assert [
        r["session_id"] for r in sessions(client, "P002", "ST002", status="upcoming")
    ] == ["S020"]
    assert (
        sum(r["session_id"] == "S057" for r in sessions(client, "P012", "ST012")) == 1
    )
    assert (
        call(client, "P015", "get_roadmap", student_id="ST015")["error"]["code"]
        == "not_found"
    )


def test_dates(client):
    def progress(first, last):
        return call(
            client,
            "P012",
            "get_progress",
            student_id="ST012",
            **{"from": first, "to": last},
        )

    assert len(progress("2026-12-05", "2026-12-05")["data"]["entries"]) == 1
    for date in ["2026-02-30", "2027-01-01", "tomorrow"]:
        assert progress(date, "2026-12-05")["error"]["code"] == "invalid_request"


def test_faq_visibility_and_freshness(client):
    def search(query, user="P001"):
        return [
            r["faq_id"]
            for r in call(client, user, "search_faqs", query=query)["data"]["results"]
        ]

    assert search("refund policy") == ["F018"]
    assert search("reschedule session") == ["F017"]
    assert search("escalation SLA") == []
    assert search("retention discount", "ST001") == []
    assert search("retention discount", "C01") == ["F020"]
    assert search("lunar exploration") == []


def test_two_families_restart_and_reset(client, log):
    def schedule(c):
        return sessions(c, "P014", "ST014", status="upcoming")

    original = schedule(client)
    target = "2026-12-28T17:30:00+05:30"
    denied = move(client, "P001", "S005", target)
    assert denied["error"]["code"] == "forbidden"
    assert denied == move(client, "P001", "S999", target)
    assert schedule(client) == original and not log.exists()
    updated = move(client, "P014", "S005", target)["data"]["session"]
    assert updated["start"] == target and updated in schedule(client)
    assert len(log.read_text().splitlines()) == 1
    restarted = TestClient(create_app(log))
    assert schedule(restarted) == schedule(client)
    assert restarted.post("/reset").json()["ok"]
    assert schedule(restarted) == original and log.read_bytes() == b""


@pytest.mark.parametrize(
    "user,sid,when",
    [
        ("P002", "S006", "2026-12-25T10:00:00Z"),
        ("P008", "S007", "2026-12-25T10:00:00Z"),
        ("P005", "S009", "2026-12-25T10:00:00Z"),
        ("P001", "S013", "2026-12-25T10:00:00Z"),
        ("P001", "S001", "2026-12-26T16:15:00+05:30"),
        ("P004", "S003", "2026-12-24T16:30:00+05:30"),
        ("P001", "S001", "2026-12-20T10:00:00Z"),
        ("P001", "S001", "2026-12-29T18:30:00Z"),
        ("P001", "S001", "2027-01-03T23:59:00+05:30"),
        ("P001", "S001", "2026-12-27T15:00:00"),
    ],
)
def test_refusals(client, log, user, sid, when):
    assert not move(client, user, sid, when)["ok"]
    assert not log.exists()


def test_winter_break(client):
    assert (
        sessions(client, "P015", "ST015", status="upcoming")[0]["session_id"] == "S068"
    )
    assert move(client, "P015", "S068", "2027-01-04T00:00:00+05:30")["ok"]


@pytest.mark.parametrize("minute,allowed", [("21:59", False), ("22:00", True)])
def test_notice_boundary(client, minute, allowed):
    assert move(client, "P001", "S001", f"2026-12-21T{minute}:00+05:30")["ok"]
    assert move(client, "P001", "S001", "2026-12-24T12:30:00Z")["ok"] is allowed


def test_quota_shared_by_family(client, log):
    for day, user in enumerate(["P006", "P007", "ST008", "C01"], 22):
        result = move(client, user, "S044", f"2026-12-{day}T08:00:00+05:30")
        assert result["ok"] is (day < 25)
    assert len(log.read_text().splitlines()) == 3
    client.post("/reset")
    assert move(client, "P007", "S044", "2026-12-25T08:00:00+05:30")["ok"]


def test_racing_for_one_mentor(client, log):
    with ThreadPoolExecutor(2) as pool:
        futures = [
            pool.submit(move, client, user, sid, "2026-12-28T09:00:00Z")
            for user, sid in [("P001", "S001"), ("P004", "S002")]
        ]
        assert sum(f.result()["ok"] for f in futures) == 1
    assert len(log.read_text().splitlines()) == 1


def test_actions_are_auditable(client, log):
    for _ in range(2):
        assert call(
            client,
            "P009",
            "escalate_to_coach",
            student_id="ST009",
            reason="support",
            summary="Please call",
        )["ok"]
        assert call(client, "ST009", "log_feedback", student_id="ST009", text="hello")[
            "ok"
        ]
    events = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(events) == 4
    tasks = [e["data"]["task"] for e in events[::2]]
    assert {t["coach_id"] for t in tasks} == {"C02"}
    assert len({t["task_id"] for t in tasks}) == 2
    assert len({e["data"]["feedback"]["feedback_id"] for e in events[1::2]}) == 2
    assert all(e["at"] == load("meta")["now"] for e in events)


def test_each_current_question_returns_its_own_answer_first(client):
    latest = {
        row["question"]: row
        for row in sorted(load("faqs"), key=lambda r: r["updated_at"])
    }
    for question, row in latest.items():
        results = call(client, "C01", "search_faqs", query=question)["data"]["results"]
        assert results[0]["faq_id"] == row["faq_id"]


def test_failed_storage_preserves_schedule(client, log, monkeypatch):
    before = sessions(client, "P001", "ST001")

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(type(log), "replace", fail)
    refused = move(client, "P001", "S001", "2026-12-28T09:00:00Z")
    assert refused["error"]["code"] == "invalid_request"
    assert sessions(client, "P001", "ST001") == before
    assert not log.exists()


@pytest.mark.parametrize(
    "query,expected",
    [
        ("move session", "F017"),
        ("mentor duration", "F004"),
        ("winter holidays", "F016"),
        ("refund for flights", None),
        ("mentor salary", None),
        ("retention discount", None),
        ("sibling discount", "F015"),
        ("escalation SLA", None),
    ],
)
def test_faq_paraphrases(client, query, expected):
    rows = call(client, "P001", "search_faqs", query=query)["data"]["results"]
    assert (rows[0]["faq_id"] if rows else None) == expected


def test_same_slot_concurrently(client, log):
    with ThreadPoolExecutor(2) as pool:
        jobs = [
            pool.submit(move, client, user, "S001", "2026-12-28T09:00:00Z")
            for user in ["ST001", "P001"]
        ]
        assert sum(job.result()["ok"] for job in jobs) == 1
    assert len(log.read_text().splitlines()) == 1


@pytest.mark.parametrize(
    "entry,day",
    list(
        zip(
            [r for r in load("progress_logs") if "/" in r["date"]],
            ["2026-12-17", "2026-12-07", "2026-11-09"],
            strict=True,
        )
    ),
)
def test_mixed_dates(client, entry, day):
    sid = entry["student_id"]
    result = call(
        client, sid, "get_progress", student_id=sid, **{"from": day, "to": day}
    )
    assert any(
        r["log_id"] == entry["log_id"] and r["date"] == day
        for r in result["data"]["entries"]
    )
