"""Single-process state. Only successful actions may mutate the working schedule."""

import json
import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4

import faq
from contracts import ToolError, require

ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / "data" / f"{name}.json").read_text(encoding="utf8"))


def index(name, key):
    rows = {}
    for row in load(name):
        ident = row[key]
        if ident in rows and rows[ident] != row:
            raise ValueError(f"Conflicting {name} records for {ident}")
        rows[ident] = row
    return rows


NOW = datetime.fromisoformat(load("meta")["now"])
STUDENTS = index("students", "student_id")
PARENTS = index("parents", "parent_id")
COACHES = index("coaches", "coach_id")
ROADMAPS = index("roadmaps", "student_id")
PROGRESS = load("progress_logs")
for entry in PROGRESS:
    if "/" in entry["date"]:
        entry["date"] = datetime.strptime(entry["date"], "%d/%m/%Y").date().isoformat()
FAQS = load("faqs")


def search_faqs(role, args):
    return {"results": faq.search(FAQS, role, args.query)}


DENIED = "This caller cannot access that record."


def visible_ids(call):
    user = call.caller_id
    if call.role == "teen":
        require(user in STUDENTS, DENIED, "forbidden")
        return {user}
    parent = call.role == "parent"
    profile = (PARENTS if parent else COACHES).get(user)
    require(profile, DENIED, "forbidden")
    return {
        sid
        for sid in profile["student_ids"]
        if sid in STUDENTS
        and (
            user in STUDENTS[sid]["parent_ids"]
            if parent
            else user == STUDENTS[sid]["coach_id"]
        )
    }


def pick(row, fields):
    return {key: row[key] for key in fields.split()}


def normalized(text):
    return " ".join(text.casefold().split())


def list_students(ids, args):
    name = normalized(args.name or "")
    rows = []
    for sid in sorted(ids):
        student = STUDENTS[sid]
        if name in normalized(student["name"]):
            row = pick(student, "student_id name grade coach_id status")
            row["name"] = " ".join(row["name"].split())
            rows.append(row)
    return {"students": rows}


def get_roadmap(args):
    roadmap = ROADMAPS.get(args.student_id)
    require(roadmap, "No roadmap is recorded for this student.", "not_found")
    return roadmap


def get_progress(args):
    first = date.fromisoformat(args.start) if args.start else date.min
    last = date.fromisoformat(args.to) if args.to else date.max
    require(first <= last, "The start date must be on or before the end date.")
    entries = [
        pick(row, "log_id student_id date text")
        for row in PROGRESS
        if row["student_id"] == args.student_id
        and first <= date.fromisoformat(row["date"]) <= last
    ]
    return {"entries": sorted(entries, key=lambda row: row["date"])}


def start(row):
    return datetime.fromisoformat(row["start"])


def session_view(row):
    result = pick(
        row, "session_id student_id type mentor_name start duration_min status"
    )
    result["summary"] = row["summary_for_family"] or None
    return result


def list_sessions(state, args):
    def matches(row):
        if row["student_id"] != args.student_id:
            return False
        if args.status == "upcoming":
            return row["status"] == "scheduled" and start(row) > NOW
        if args.status == "past":
            return start(row) <= NOW and row["status"] != "cancelled"
        return True

    rows = filter(matches, state.sessions.values())
    return {"sessions": [session_view(row) for row in sorted(rows, key=start)]}


class State:
    def __init__(self, path):
        self.lock = Lock()
        self.path = path
        self.sessions = index("sessions", "session_id")
        self.moves = Counter()
        if path.exists():
            for line in path.read_text(encoding="utf8").splitlines():
                self.apply(json.loads(line))

    def reset(self):
        original = index("sessions", "session_id")
        self.save_log(b"")
        self.sessions = original
        self.moves.clear()

    def apply(self, event):
        if event["tool"] == "reschedule_session":
            row = self.sessions[event["args"]["session_id"]]
            row["start"] = event["args"]["new_datetime"]
            if event["at"][:7] == NOW.strftime("%Y-%m"):
                self.moves[row["student_id"]] += 1

    def save_log(self, entry):
        # Replace the small assessment log atomically before updating memory.
        pending = self.path.with_suffix(".jsonl.tmp")
        try:
            previous = self.path.read_bytes() if entry and self.path.exists() else b""
            pending.write_bytes(previous + entry)
            pending.replace(self.path)
        except OSError as exc:
            raise ToolError(
                "invalid_request",
                "Could not save changes. Check local storage before retrying.",
            ) from exc
        finally:
            pending.unlink(missing_ok=True)

    def record(self, tool, call, args, result):
        event = {
            "tool": tool,
            "at": NOW.isoformat(),
            "role": call.role,
            "caller_id": call.caller_id,
            "args": args,
            "data": result,
        }
        self.save_log((json.dumps(event) + "\n").encode("utf8"))
        self.apply(event)
        return result


def reschedule_session(state, call, ids, args):
    row = state.sessions.get(args.session_id)
    require(row and row["student_id"] in ids, DENIED, "forbidden")
    sid = row["student_id"]
    require(
        STUDENTS[sid]["status"] == "active",
        "The student's program is paused.",
        "forbidden",
    )
    require(
        row["status"] == "scheduled" and start(row) > NOW,
        "Only future scheduled sessions can move.",
    )
    require(
        start(row) - NOW >= timedelta(hours=12),
        "At least 12 hours of notice is required.",
    )
    require(state.moves[sid] < 3, "Monthly reschedule limit reached.", "forbidden")
    require(
        re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?",
            args.new_datetime,
        ),
        "Use an ISO 8601 date and time.",
    )
    target = datetime.fromisoformat(args.new_datetime)
    require(target.tzinfo, "Specify a UTC offset or Z.", "needs_clarification")
    target = target.astimezone(NOW.tzinfo)
    require(target > NOW and target != start(row), "Choose a different future time.")
    end = target + timedelta(minutes=row["duration_min"])
    break_start = datetime(2026, 12, 30, tzinfo=NOW.tzinfo)
    break_end = datetime(2027, 1, 4, tzinfo=NOW.tzinfo)
    require(
        end <= break_start or target >= break_end, "Choose a time outside winter break."
    )
    for other in state.sessions.values():
        if other is row or other["status"] != "scheduled":
            continue
        if other["student_id"] == sid or other["mentor_id"] == row["mentor_id"]:
            begins = start(other)
            finishes = begins + timedelta(minutes=other["duration_min"])
            require(
                end <= begins or target >= finishes,
                "That time is unavailable. Choose another slot.",
            )
    change = {"session_id": args.session_id, "new_datetime": target.isoformat()}
    result = {"session": session_view({**row, "start": change["new_datetime"]})}
    return state.record("reschedule_session", call, change, result)


def escalate_to_coach(state, call, args):
    coach = STUDENTS[args.student_id]["coach_id"]
    require(
        args.student_id in COACHES.get(coach, {}).get("student_ids", []),
        "No verified coach assignment.",
        "needs_clarification",
    )
    task = {
        "task_id": f"T-{uuid4().hex}",
        "student_id": args.student_id,
        "coach_id": coach,
        "reason": args.reason,
    }
    return state.record("escalate_to_coach", call, args.model_dump(), {"task": task})


def log_feedback(state, call, args):
    feedback = {"feedback_id": f"FB-{uuid4().hex}", "student_id": args.student_id}
    return state.record("log_feedback", call, args.model_dump(), {"feedback": feedback})
