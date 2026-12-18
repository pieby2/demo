from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

import contracts as c
import service as s

GUIDANCE = (
    " On forbidden, stop. On not_found, report missing data. On invalid_request, correct the input. "
    "On needs_clarification, ask the caller before retrying."
)

# Model, guidance, adapter. Each adapter receives only validated arguments and trusted context.
TOOLS = {
    "list_students": (
        c.Students,
        "Find accessible student IDs by optional partial name. If several match, ask which one before acting. Never infer an ID.",
        lambda state, call, ids, a: s.list_students(ids, a),
    ),
    "get_roadmap": (
        c.Student,
        "Read goals and milestones for one student. A missing roadmap does not mean all goals are complete.",
        lambda state, call, ids, a: s.get_roadmap(a),
    ),
    "list_sessions": (
        c.Sessions,
        "Find session IDs, times and family summaries. Ask for upcoming to find the next booking, past for history, or omit status to include cancellations.",
        lambda state, call, ids, a: s.list_sessions(state, a),
    ),
    "get_progress": (
        c.Progress,
        "Read dated progress for one student. Both date limits are optional and inclusive. An empty list means no entries in that range.",
        lambda state, call, ids, a: s.get_progress(a),
    ),
    "search_faqs": (
        c.Search,
        "Look up current program policies by topic. Use only returned answers. If results are empty, ask for more detail or offer escalation.",
        lambda state, call, ids, a: s.search_faqs(call.role, a),
    ),
    "reschedule_session": (
        c.Move,
        "Move a specific upcoming booking only after the caller chooses a session and confirms a new time with offset. Check list_sessions first. Never retry a successful move.",
        s.reschedule_session,
    ),
    "escalate_to_coach": (
        c.Escalation,
        "Create a task for the assigned coach when human follow-up is requested. Supply the issue and factual summary. No message is sent.",
        lambda state, call, ids, a: s.escalate_to_coach(state, call, a),
    ),
    "log_feedback": (
        c.Feedback,
        "Record a complaint or feedback once for the selected student. This does not create a follow-up task or send messages.",
        lambda state, call, ids, a: s.log_feedback(state, call, a),
    ),
}


def error(code, message):
    return {"ok": False, "error": {"code": code, "message": message}}


def create_app(path=s.ROOT / "actions_log.jsonl"):
    app = FastAPI()
    state = s.State(path)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request, exc):
        return JSONResponse(
            error("invalid_request", "Supply caller_id, role and an args object.")
        )

    @app.get("/tools")
    def catalog():
        return [
            {
                "name": name,
                "description": description + GUIDANCE,
                "parameters": model.model_json_schema(),
            }
            for name, (model, description, _) in TOOLS.items()
        ]

    @app.post("/reset")
    def reset():
        with state.lock:
            state.reset()
        return {"ok": True, "data": {}}

    @app.post("/tools/{name}")
    def invoke(name: str, call: c.Call):
        try:
            ids = s.visible_ids(call)
            c.require(name in TOOLS, "Unknown tool.", "not_found")
            model, _, handler = TOOLS[name]
            args = model.model_validate(call.args)
            if isinstance(args, c.Student):
                c.require(args.student_id in ids, s.DENIED, "forbidden")
            with state.lock:
                return {"ok": True, "data": handler(state, call, ids, args)}
        except c.ToolError as exc:
            return error(exc.code, exc.message)
        except ValidationError as exc:
            missing = any(item["type"] == "missing" for item in exc.errors())
            if missing:
                return error(
                    "needs_clarification",
                    "Ask for the missing required arguments listed in the tool schema.",
                )
            return error(
                "invalid_request", "Check the argument names, types and allowed values."
            )
        except (ValueError, OverflowError):
            return error(
                "invalid_request", "Check the calendar date, time and UTC offset."
            )

    app.mount("/demo", StaticFiles(directory=s.ROOT / "docs", html=True), name="demo")
    return app


app = create_app()
