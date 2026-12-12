"""Semester / year-end grade proposals ("propozycje ocen") next to the
forecast.

Teachers give a proposed semester grade a few weeks before the semester ends
(late December / January) and a proposed year-end grade in May / June. Librus
carries them as grades flagged `IsSemesterProposition` / `IsFinalProposition`
(and the grades actually given as `IsSemester` / `IsFinal`) - field names from
the reference parser; the first real ones on the tested account are expected
in January 2027.

Which proposals count follows the forecast's basis: semester 1 -> semester
proposals, semester 2 -> year-end proposals. Each one is compared with the
subject's forecast grade (forecast.py): lower, the same or higher. Pure
functions over LibrusData - no Librus request.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from librus_synergia.models import GradeData, LibrusData
from librus_synergia.parsers import parse_grade_value

from .forecast import (
    BASIS_SEMESTER_1,
    HONOURS_AVERAGE,
    SubjectForecast,
    forecast_basis,
)

KIND_SEMESTER = "semester"
KIND_FINAL = "final"

COMPARISON_LOWER = "lower"
COMPARISON_SAME = "same"
COMPARISON_HIGHER = "higher"

_DIGIT_RE = re.compile(r"[1-6]")


def proposal_kind(data: LibrusData, today: date) -> str:
    """"semester" while semester 1 lasts, "final" after it."""
    basis, _semester = forecast_basis(data, today)
    return KIND_SEMESTER if basis == BASIS_SEMESTER_1 else KIND_FINAL


def _flags(kind: str) -> tuple[Callable[[GradeData], bool], Callable[[GradeData], bool]]:
    """(is a proposal, is the grade actually given) for `kind`."""
    if kind == KIND_SEMESTER:
        return (lambda g: g.is_semester_proposition), (lambda g: g.is_semester)
    return (lambda g: g.is_final_proposition), (lambda g: g.is_final)


def grade_digit(value: str | None) -> int | None:
    """The whole grade of a proposal: "5" -> 5, "4+" -> 4, "5-" -> 5;
    None for a mark that isn't a grade ("nk", "zw", ...)."""
    if not value:
        return None
    match = _DIGIT_RE.search(value)
    return int(match.group()) if match else None


def compare(proposed: str | None, forecast: SubjectForecast | None) -> str | None:
    """How the proposal stands against the forecast grade: "lower", "same" or
    "higher"; None without a forecast or for a mark that isn't a grade."""
    digit = grade_digit(proposed)
    if digit is None or forecast is None:
        return None
    if digit < forecast.predicted:
        return COMPARISON_LOWER
    if digit > forecast.predicted:
        return COMPARISON_HIGHER
    return COMPARISON_SAME


@dataclass(slots=True)
class SubjectProposal:
    subject_id: int
    subject: str
    proposed: str
    date: str | None
    teacher: str | None
    # The grade actually given for the same period, once it is.
    given: str | None
    forecast: SubjectForecast | None

    @property
    def comparison(self) -> str | None:
        return compare(self.proposed, self.forecast)

    @property
    def to_next_grade(self) -> float | None:
        """How far the average is from the next grade up (forecast thresholds)
        - "3.72 of 3.75" -> 0.03. None at 6 or without a forecast."""
        forecast = self.forecast
        if forecast is None or forecast.next_grade_at is None:
            return None
        return round(max(forecast.next_grade_at - forecast.average, 0.0), 2)

    def as_dict(self) -> dict[str, Any]:
        forecast = self.forecast
        return {
            "subject_id": self.subject_id,
            "subject": self.subject,
            "proposed": self.proposed,
            "date": self.date,
            "teacher": self.teacher,
            "given": self.given,
            "predicted": forecast.predicted if forecast else None,
            "average": forecast.average if forecast else None,
            "percentage": forecast.percentage if forecast else None,
            "comparison": self.comparison,
            "to_next_grade": self.to_next_grade,
        }


def _teacher(data: LibrusData, teacher_id: Any) -> str | None:
    if teacher_id is None:
        return None
    return data.teachers.get(teacher_id, str(teacher_id))


def subject_proposals(
    data: LibrusData,
    today: date,
    forecasts: list[SubjectForecast],
    *,
    kind: str | None = None,
) -> list[SubjectProposal]:
    """One entry per subject with a proposal of `kind` (default: the one the
    current semester calls for), lower-than-forecast first, then by
    subject."""
    kind = kind or proposal_kind(data, today)
    is_proposal, is_given = _flags(kind)
    by_subject = {f.subject_id: f for f in forecasts}
    given: dict[Any, str] = {}
    for grade in data.grades:
        if is_given(grade) and grade.subject_id is not None:
            given.setdefault(grade.subject_id, grade.value)
    result: list[SubjectProposal] = []
    seen: set[Any] = set()
    # The newest proposal wins when a teacher changed it (a second entry).
    for grade in sorted(data.grades, key=lambda g: g.add_date or "", reverse=True):
        if not is_proposal(grade) or grade.subject_id is None or grade.subject_id in seen:
            continue
        seen.add(grade.subject_id)
        result.append(
            SubjectProposal(
                subject_id=grade.subject_id,
                subject=data.subjects.get(grade.subject_id, str(grade.subject_id)),
                proposed=grade.value,
                date=(grade.add_date or "")[:10] or None,
                teacher=_teacher(data, grade.teacher_id),
                given=given.get(grade.subject_id),
                forecast=by_subject.get(grade.subject_id),
            )
        )
    order = {COMPARISON_LOWER: 0, None: 1, COMPARISON_SAME: 1, COMPARISON_HIGHER: 2}
    result.sort(key=lambda p: (order[p.comparison], p.subject.lower()))
    return result


def proposals_summary(
    data: LibrusData,
    today: date,
    forecasts: list[SubjectForecast],
) -> dict[str, Any]:
    """Everything the Proposed grades sensor shows."""
    kind = proposal_kind(data, today)
    proposals = subject_proposals(data, today, forecasts, kind=kind)
    with_proposal = {p.subject_id for p in proposals}
    values = [
        value
        for p in proposals
        if (value := parse_grade_value(p.proposed, data.grading_system)) is not None
    ]
    average = round(sum(values) / len(values), 2) if values else None
    dates = [p.date for p in proposals if p.date]
    return {
        "kind": kind,
        "count": len(proposals),
        "subjects": [p.as_dict() for p in proposals],
        # Subjects with a forecast (so with counted grades) still waiting
        # for a proposal.
        "without_proposal": sorted(
            (f.subject for f in forecasts if f.subject_id not in with_proposal),
            key=str.lower,
        ),
        "lower_than_forecast": [p.subject for p in proposals if p.comparison == COMPARISON_LOWER],
        "higher_than_forecast": [
            p.subject for p in proposals if p.comparison == COMPARISON_HIGHER
        ],
        # Same as the forecast, but the average is within 0.1 of the next
        # grade up - worth asking the teacher about.
        "close_to_next_grade": [
            p.subject
            for p in proposals
            if p.comparison == COMPARISON_SAME
            and p.to_next_grade is not None
            and p.to_next_grade <= 0.1
        ],
        # Mean of the proposed grades - the report card average if they all
        # stand (behaviour isn't part of it).
        "average": average,
        "honours_average": average is not None and average >= HONOURS_AVERAGE,
        "latest_date": max(dates) if dates else None,
    }


def proposal_for(data: LibrusData, grade: GradeData) -> str | None:
    """The proposal made for the subject and period of a given semester /
    year-end grade - "proposed 5, given 4"."""
    if grade.is_semester:
        is_proposal = _flags(KIND_SEMESTER)[0]
    elif grade.is_final:
        is_proposal = _flags(KIND_FINAL)[0]
    else:
        return None
    candidates = [
        g for g in data.grades if g.subject_id == grade.subject_id and is_proposal(g)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda g: g.add_date or "").value
