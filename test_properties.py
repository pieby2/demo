from contextlib import contextmanager
from datetime import UTC, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from main import create_app
from service import NOW, load
from test_service import call, move, sessions

students = load("students")
profiles = {s["student_id"]: {s["student_id"]} for s in students}
for role, filename in [("parent", "parents"), ("coach", "coaches")]:
    profiles.update({p[role + "_id"]: set(p["student_ids"]) for p in load(filename)})


@contextmanager
def isolated():
    with TemporaryDirectory() as folder:
        path = Path(folder) / "log.jsonl"
        with TestClient(create_app(path)) as client:
            yield client, path


@pytest.mark.parametrize("user", profiles)
def test_directory_scope(user):
    with isolated() as (client, _):
        rows = call(client, user, "list_students")["data"]["students"]
        assert {s["student_id"] for s in rows} == profiles[user]


@settings(max_examples=45, deadline=None)
@given(st.sampled_from(list(profiles)), st.sampled_from(students))
def test_relationship_boundary(user, student):
    sid = student["student_id"]
    with isolated() as (client, path):
        for name, args in [
            ("get_progress", {}),
            ("get_roadmap", {}),
            ("list_sessions", {}),
            ("log_feedback", {"text": "test"}),
            ("escalate_to_coach", {"reason": "support", "summary": "help"}),
        ]:
            result = call(client, user, name, student_id=sid, **args)
            if sid not in profiles[user]:
                assert result["error"]["code"] == "forbidden"
                assert not path.exists()
            elif sid == "ST015" and name == "get_roadmap":
                assert result["error"]["code"] == "not_found"
            else:
                assert result["ok"]


@settings(max_examples=20, deadline=None)
@given(
    st.lists(
        st.sampled_from(["P006", "P007", "ST008", "C01", "P001"]),
        min_size=4,
        max_size=7,
    )
)
def test_shared_quota_and_reset(users):
    with isolated() as (client, path):
        original = sessions(client, "ST008", "ST008")
        count = 0
        for i, user in enumerate(users):
            before = sessions(client, "ST008", "ST008")
            target = NOW + timedelta(days=i + 1)
            result = move(client, user, "S044", target.isoformat())
            assert result["ok"] == (user != "P001" and count < 3)
            if result["ok"]:
                count += 1
            else:
                assert sessions(client, "ST008", "ST008") == before
            assert (
                len(path.read_bytes().splitlines()) if path.exists() else 0
            ) == count
        client.post("/reset")
        assert sessions(client, "ST008", "ST008") == original
        assert path.read_bytes() == b""


@settings(max_examples=25, deadline=None)
@given(st.integers(-60, 60))
def test_overlap_in_utc(minutes):
    # S002 occupies 10:30–11:15 UTC with the same mentor as S001.
    with isolated() as (client, _):
        start = NOW.replace(day=26, hour=16) + timedelta(minutes=minutes)
        result = move(client, "P001", "S001", start.astimezone(UTC).isoformat())
        assert result["ok"] == (abs(minutes) >= 45)
