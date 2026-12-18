from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Call(Model):
    caller_id: Text
    role: Literal["teen", "parent", "coach"]
    args: dict


class Students(Model):
    name: Text | None = Field(
        None, description="Optional full or partial student name."
    )


class Student(Model):
    student_id: Text = Field(description="Exact ID obtained from list_students.")


class Sessions(Student):
    status: Literal["upcoming", "past"] | None = Field(
        None, description="Omit for all recorded sessions."
    )


class Progress(Student):
    start: Day | None = Field(
        None, alias="from", description="Inclusive first date, YYYY-MM-DD."
    )
    to: Day | None = Field(None, description="Inclusive last date, YYYY-MM-DD.")


class Search(Model):
    query: Text = Field(
        description="A specific program question or topic, such as refund policy."
    )


class Move(Model):
    session_id: Text = Field(
        description="Exact ID from list_sessions for the intended student."
    )
    new_datetime: Text = Field(
        description="ISO 8601 timestamp with UTC offset or Z.",
        json_schema_extra={"format": "date-time"},
    )


class Escalation(Student):
    reason: Text = Field(description="Issue category, e.g. mentor_change.")
    summary: Text = Field(
        description="Concise facts and requested outcome for the assigned coach."
    )


class Feedback(Student):
    text: Text = Field(
        description="The caller's feedback or complaint in their own words."
    )


class ToolError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message


def require(condition, message, code="invalid_request"):
    if not condition:
        raise ToolError(code, message)
