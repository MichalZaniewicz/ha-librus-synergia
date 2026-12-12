"""Librus Synergia as a tool set for Home Assistant's conversation agents.

Registers one LLM API ("Librus Synergia") that a conversation agent (Assist
with Gemini, OpenAI, Ollama...) can turn on next to "Assist" in its
settings. The model then answers school questions - "what does he have
tomorrow?", "any grades this week?", "when is the next maths test?" - by
calling these tools instead of reading dozens of sensors.

Every tool answers from the data the coordinators already hold, so a
question never adds a Librus request. Two exceptions: a timetable date
outside the cached current+next week fetches that single week on demand
(same path the timetable calendar uses), and librus_get_full_message -
offered only when a student's entry has "Let Assist open whole messages"
on - opens one message, which marks it read in Librus. Every other tool is
read-only.

Compatibility: Home Assistant's `llm` helper changed over time - tool
parameters moved from voluptuous to probatio schemas, tools gained
`ToolResult`/`ToolAnnotations`/`integration`, and `async_register_api`
only returns an unregister callback since 2025. Each difference is
detected at runtime instead of pinning one Home Assistant version.
"""

from __future__ import annotations

import importlib
import logging
from datetime import date, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import llm
from homeassistant.util import dt as dt_util

from librus_synergia import LibrusError
from librus_synergia.models import LibrusData
from librus_synergia.parsers import plan_differences, point_grades_percentage

from .absence_budget import absence_budget
from .activities import async_activities_by_day
from .ai_summary import _compact, _cut, _dated, _day
from .catch_up import catch_up
from .const import (
    AVERAGE_MODE_ARITHMETIC,
    CONF_ASSIST_FULL_MESSAGES,
    CONF_AVERAGE_MODE,
    DEFAULT_ASSIST_FULL_MESSAGES,
    DEFAULT_AVERAGE_MODE,
    DOMAIN,
)
from .coordinator import (
    COUNT_FETCH_WEEKS,
    LibrusDataUpdateCoordinator,
    calculate_average,
    days_since_last_absence,
    days_since_last_negative_note,
    free_day_lessons,
    grade_improvements,
    infer_subject_id,
    lesson_change,
    on_demand_week_starts,
    teacher_subject_ids,
)
from .exam_prep import exam_prep, is_exam, missed_lessons
from .lesson_count import MAX_RANGE_DAYS, count_lessons, match_subjects
from .forecast import subject_forecasts
from .proposals import compare as compare_proposal
from .services import message_details

_LOGGER = logging.getLogger(__name__)

LLM_API_ID = DOMAIN
LLM_API_NAME = "Librus Synergia"
_DATA_UNREGISTER = f"{DOMAIN}_llm_api_unregister"

MAX_DAYS = 60
MAX_GRADES = 60
# The grades tool's window without a subject or `days` (see GradesTool).
_DEFAULT_GRADE_DAYS = 30


# ---------------------------------------------------------------------------
# Version-tolerant building blocks
# ---------------------------------------------------------------------------


def _schema(fields: dict[str, tuple[type, str]]) -> Any:
    """An all-optional parameter schema in whatever schema library this
    Home Assistant's `llm.Tool.parameters` uses (voluptuous, or probatio
    on newer versions). Validators stay plain `str`/`int`, which both
    libraries understand and turn into OpenAPI types; ranges are clamped
    in the tools themselves."""
    schema_cls = type(llm.Tool.parameters)
    library = importlib.import_module(schema_cls.__module__.split(".")[0])
    return schema_cls(
        {
            library.Optional(name, description=description): validator
            for name, (validator, description) in fields.items()
        }
    )


def _result(data: dict[str, Any], *, error: bool = False) -> Any:
    tool_result = getattr(llm, "ToolResult", None)
    if tool_result is None:
        return data
    return tool_result(data=data, error=error)


_STUDENT_FIELD = (
    str,
    "The student's first name. Only needed when more than one student is set up; "
    "leave it out to get every student.",
)


class _LibrusTool(llm.Tool):
    """Read-only, idempotent, no side effects outside Home Assistant."""

    integration = DOMAIN

    def __init__(self) -> None:
        annotations = getattr(llm, "ToolAnnotations", None)
        if annotations is not None:
            self.annotations = annotations(
                read_only=True, destructive=False, idempotent=True, open_world=False
            )

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> Any:
        args = tool_input.tool_args or {}
        students = _students(hass)
        if not students:
            return _result({"error": "No Librus Synergia data is available yet."}, error=True)
        wanted = args.get("student")
        if wanted:
            picked = [s for s in students if _name_matches(s[0], str(wanted))]
            if not picked:
                return _result(
                    {
                        "error": f"No student matching {wanted!r}.",
                        "students": [name for name, _ in students],
                    },
                    error=True,
                )
            students = picked
        today = dt_util.now().date()
        results = []
        for name, coordinator in students:
            body = await self._async_for_student(coordinator, coordinator.data, today, args)
            results.append({"student": name, **body})
        if len(results) == 1:
            return _result({"today": _dated(today), **results[0]})
        return _result({"today": _dated(today), "students": results})

    async def _async_for_student(
        self,
        coordinator: LibrusDataUpdateCoordinator,
        data: LibrusData,
        today: date,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        raise NotImplementedError


def _students(hass: HomeAssistant) -> list[tuple[str, LibrusDataUpdateCoordinator]]:
    """(student name, coordinator) for every loaded entry with data."""
    found = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is None or coordinator.data is None:
            continue
        name = coordinator.data.me.display_name or entry.title
        found.append((name, coordinator))
    return found


def _name_matches(name: str, wanted: str) -> bool:
    wanted = wanted.casefold().strip()
    return any(part.casefold().startswith(wanted) for part in name.split()) or (
        wanted in name.casefold()
    )


def _int_arg(args: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(args.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _weighted(coordinator: LibrusDataUpdateCoordinator) -> bool:
    entry = coordinator.config_entry
    mode = entry.options.get(CONF_AVERAGE_MODE, DEFAULT_AVERAGE_MODE) if entry else None
    return mode != AVERAGE_MODE_ARITHMETIC


def _subject_name(data: LibrusData, subject_id: Any) -> str | None:
    return data.subjects.get(subject_id) if subject_id is not None else None


def _teacher_name(data: LibrusData, teacher_id: Any) -> str | None:
    return data.teachers.get(teacher_id) if teacher_id is not None else None


# coordinator.lesson_change kinds in the words the tools use.
_CHANGE_WORDS = {
    "canceled": "cancelled",
    "substitution": "substitution",
    "room_change": "room change",
    "moved": "moved from another day or lesson",
}


def _change_kind(day: date, lesson: Any, data: LibrusData) -> str | None:
    """What changed about a lesson (None for an ordinary one)."""
    kind = lesson_change(day, lesson, data)["kind"]
    return _CHANGE_WORDS.get(kind, kind) if kind else None


def _matching_subject_ids(data: LibrusData, wanted: str | None) -> set[Any] | None:
    """Subject ids whose name contains `wanted` (case-insensitive); None
    when no filter was given."""
    if not wanted:
        return None
    needle = wanted.casefold().strip()
    return {sid for sid, name in data.subjects.items() if needle in str(name).casefold()}


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


class TimetableTool(_LibrusTool):
    name = "librus_get_timetable"
    description = (
        "Lessons for a day or a few days: lesson number, start and end time, subject, "
        "teacher, classroom, and whether a lesson is cancelled or a substitution. "
        "Also says when a day is a day off, and lists activities outside the timetable "
        "(`other_activities`): Librus's extra activities and events of the family's own "
        "calendars picked for this student (a club, day-care, a sports class), with their "
        "times and the calendar they come from. They are not lessons, but count them when "
        "asked when the child is busy or when the day really ends. Use it for 'what does he "
        "have tomorrow', 'when does school start on Friday', 'is any lesson cancelled', "
        "'what does she have after school on Monday'."
    )
    parameters = _schema(
        {
            "date": (str, "First day, YYYY-MM-DD. Defaults to today."),
            "days": (int, "How many days from that date, 1-7. Defaults to 1."),
            "student": _STUDENT_FIELD,
        }
    )

    async def _async_for_student(self, coordinator, data, today, args):
        start = _day(str(args.get("date") or "")) or today
        days = _int_arg(args, "days", 1, 1, 7)
        wanted = [start + timedelta(days=i) for i in range(days)]
        # The polled weeks come from the data; others from the coordinator's
        # on-demand week cache (shared with the timetable calendar), fetched
        # when missing. Never raises - an unavailable week has no lessons.
        timetable = dict(data.timetable)
        timetable.update(
            await coordinator.async_get_timetable_weeks(
                sorted({d - timedelta(days=d.weekday()) for d in wanted})
            )
        )
        # After the weeks above: an on-demand week brings its Librus
        # activities along (coordinator.extra_activities_between).
        activities = await async_activities_by_day(coordinator, wanted[0], wanted[-1])
        result_days = []
        for day in wanted:
            free = next(
                (
                    f.name
                    if f.whole_day
                    else f"{f.name} (only lessons {free_day_lessons(f)} off)"
                    for f in data.free_days
                    if (_day(f.date_from) or date.max) <= day <= (_day(f.date_to) or date.min)
                ),
                None,
            )
            lessons = [
                _compact(
                    {
                        "no": lesson.lesson_no,
                        "from": lesson.hour_from,
                        "to": lesson.hour_to,
                        "subject": _subject_name(data, lesson.subject_id),
                        "teacher": _teacher_name(data, lesson.teacher_id),
                        "room": data.classrooms.get(lesson.classroom_id)
                        if lesson.classroom_id is not None
                        else None,
                        "cancelled": True if lesson.is_canceled else None,
                        # What a substituted lesson changes: Librus flags a
                        # room change and a moved lesson as a substitution
                        # too, so `is_substitution` alone told the model
                        # "another teacher" for a lesson that only moved.
                        "change": _change_kind(day, lesson, data),
                    }
                )
                for lesson in sorted(
                    timetable.get(day, []), key=lambda l: (l.lesson_no or 0, l.hour_from or "")
                )
            ]
            result_days.append(
                _compact(
                    {
                        "date": _dated(day),
                        "day_off": free,
                        "lessons": lessons,
                        "no_lessons": True if not lessons and not free else None,
                        "other_activities": activities.get(day),
                    }
                )
            )
        return {"days": result_days}


def _point_grade_summary(data: Any, subject_ids: set[Any] | None, since: date | None) -> dict[str, Any]:
    """Point grades (schools grading in points out of a maximum): the picked
    ones newest first and the percentage per subject over the whole year.
    Empty at a school without them."""
    every = [g for g in data.point_grades if subject_ids is None or g.subject_id in subject_ids]
    if not every:
        return {}
    by_subject: dict[str, list[Any]] = {}
    for grade in every:
        by_subject.setdefault(_subject_name(data, grade.subject_id) or "?", []).append(grade)
    picked = sorted(
        (g for g in every if since is None or (_day(g.add_date) or date.min) >= since),
        key=lambda g: g.add_date or "",
        reverse=True,
    )
    return {
        "point_grades": [
            _compact(
                {
                    "date": _dated(g.add_date),
                    "subject": _subject_name(data, g.subject_id),
                    "points": g.points,
                    "max_points": g.max_points,
                    "percent": g.percentage,
                    "value": g.value if g.points is None else None,
                    "category": g.category,
                    "weight": g.weight,
                    "counts_to_average": False if not g.counts_to_average else None,
                    "comment": _cut("; ".join(g.comments)),
                    "teacher": _teacher_name(data, g.teacher_id),
                }
            )
            for g in picked[:MAX_GRADES]
        ]
        or None,
        "points_percent_by_subject": {
            name: point_grades_percentage(grades)
            for name, grades in sorted(by_subject.items())
            if point_grades_percentage(grades) is not None
        }
        or None,
    }


class GradesTool(_LibrusTool):
    name = "librus_get_grades"
    description = (
        "Grades with date, subject, value, category (e.g. sprawdzian, kartkówka), weight, "
        "teacher and comment, newest first, plus the current averages. Polish scale 1-6; "
        "'+' adds 0.5 and '-' takes 0.25; marks such as np, bz, + or - alone do not count "
        "towards the average. Also a forecast of the report-card grade per subject (from the "
        "average and the school's thresholds - the teacher decides the real grade) with how "
        "many 6s lift it and how many 1s drop it. Also grades a teacher gave as text "
        "(text_grades), descriptive grades, and point grades (points out of a maximum, "
        "with the percentage per subject) at schools that use them. Filter by subject and "
        "by how many days back."
    )
    parameters = _schema(
        {
            "subject": (str, "Part of a subject name, e.g. 'matem' or 'angiel'."),
            "days": (
                int,
                "Only grades from the last N days. Defaults to the last "
                f"{_DEFAULT_GRADE_DAYS} days, or the whole school year when a subject is given.",
            ),
            "student": _STUDENT_FIELD,
        }
    )

    async def _async_for_student(self, coordinator, data, today, args):
        subject_ids = _matching_subject_ids(data, args.get("subject"))
        days = args.get("days")
        if days:
            since = today - timedelta(days=_int_arg(args, "days", 0, 0, 400))
        elif subject_ids is None:
            # Without a subject the whole year's grades (hundreds by June)
            # filled the model's context for a "how is school going"
            # question; the averages and the forecast below still cover the
            # whole year.
            since = today - timedelta(days=_DEFAULT_GRADE_DAYS)
        else:
            since = None
        weighted = _weighted(coordinator)
        improves, improved = grade_improvements(data.grades)
        picked = [
            g
            for g in data.grades
            if (subject_ids is None or g.subject_id in subject_ids)
            and (since is None or (_day(g.add_date) or date.min) >= since)
        ]
        picked.sort(key=lambda g: g.add_date or "", reverse=True)
        grades = []
        for g in picked[:MAX_GRADES]:
            category = data.grade_categories.get(g.category_id) if g.category_id is not None else None
            grades.append(
                _compact(
                    {
                        "date": _dated(g.add_date),
                        "subject": _subject_name(data, g.subject_id),
                        "value": g.value,
                        "category": category.name if category else None,
                        "weight": category.weight if category else None,
                        "counts_to_average": False
                        if category and not category.count_to_average
                        else None,
                        "teacher": _teacher_name(data, g.teacher_id),
                        "comment": _cut("; ".join(g.comments)),
                        "semester_or_final": "proposed semester"
                        if g.is_semester_proposition
                        else "semester"
                        if g.is_semester
                        else "proposed final"
                        if g.is_final_proposition
                        else "final"
                        if g.is_final
                        else None,
                        "corrects_grade": improves.get(g.id),
                        "was_corrected": True if g.id in improved else None,
                    }
                )
            )
        subjects_for_avg = (
            subject_ids
            if subject_ids is not None
            else {g.subject_id for g in data.grades if g.subject_id is not None}
        )
        averages = {}
        for sid in sorted(subjects_for_avg, key=lambda s: str(_subject_name(data, s))):
            avg = calculate_average(data.grades, data.grade_categories, subject_id=sid, weighted=weighted,
                grading=data.grading_system)
            if avg is not None:
                averages[_subject_name(data, sid) or str(sid)] = avg
        return _compact(
            {
                "average_mode": "weighted" if weighted else "arithmetic",
                "overall_average": calculate_average(
                    data.grades, data.grade_categories, weighted=weighted,
                    grading=data.grading_system
                )
                if subject_ids is None
                else None,
                "subject_averages": averages,
                # What the averages point to on the report card, with what it
                # takes to move a grade (thresholds from the options).
                "forecast": [
                    _compact(
                        {
                            "subject": f.subject,
                            "forecast_grade": f.predicted,
                            "sixes_needed_for_next_grade": f.sixes_to_next,
                            "ones_until_grade_drops": f.ones_to_drop,
                            "at_risk_of_failing": True if f.at_risk else None,
                            "dropped_recently": True if f.declining else None,
                            "teacher_proposed": f.proposed,
                            # lower / same / higher than forecast_grade.
                            "teacher_proposed_vs_forecast": compare_proposal(f.proposed, f),
                        }
                    )
                    for f in subject_forecasts(
                        data,
                        today,
                        coordinator.grade_thresholds,
                        weighted=weighted,
                        owner=coordinator.memo_owner,
                        point_thresholds=coordinator.point_grade_thresholds,
                    )
                    if subject_ids is None or f.subject_id in subject_ids
                ]
                or None,
                "grades": grades,
                "text_grades": [
                    _compact(
                        {
                            "date": _dated(t.date),
                            "subject": _subject_name(data, t.subject_id),
                            "value": _cut(t.value),
                            "category": t.category,
                            "teacher": _teacher_name(data, t.teacher_id),
                        }
                    )
                    for t in sorted(data.text_grades, key=lambda t: t.date or "", reverse=True)
                    if (subject_ids is None or t.subject_id in subject_ids)
                    and (since is None or (_day(t.date) or date.min) >= since)
                ][:20]
                or None,
                "descriptive_grades": [
                    _compact(
                        {
                            "date": _dated(d.date or d.add_date),
                            "subject": _subject_name(data, d.subject_id),
                            "value": _cut(d.value),
                            "skill": d.skill,
                            "teacher": _teacher_name(data, d.teacher_id if d.teacher_id is not None else d.teacher_lid),
                            "comment": _cut(" / ".join(d.comments)) if d.comments else None,
                        }
                    )
                    for d in sorted(
                        data.descriptive_grades,
                        key=lambda d: d.date or d.add_date or "",
                        reverse=True,
                    )
                    if subject_ids is None or d.subject_id in subject_ids
                ][:10]
                or None,
                **_point_grade_summary(data, subject_ids, since),
                "more_grades_not_shown": len(picked) - MAX_GRADES if len(picked) > MAX_GRADES else None,
                "no_grades": True if not picked else None,
            }
        )


class UpcomingTool(_LibrusTool):
    name = "librus_get_upcoming"
    description = (
        "What is coming up: tests, quizzes, trips and other agenda entries (terminarz) with "
        "their category, homework with its due date, school trips, how the timetable differs "
        "from the usual plan (cancelled lessons, substitutions, another room, extra or missing "
        "lessons), and days off. For each test it lists the topics to revise: the lessons "
        "taught in that subject since the previous test, marking the ones the student missed. "
        "Use it for 'any tests this week', 'what should she revise for maths', 'what homework "
        "is due', 'is Friday a day off', 'any changes in the timetable'."
    )
    parameters = _schema(
        {
            "days": (int, "How many days ahead, from today. Defaults to 14, at most 60."),
            "subject": (str, "Only entries for this subject (part of its name)."),
            "student": _STUDENT_FIELD,
        }
    )

    async def _async_for_student(self, coordinator, data, today, args):
        until = today + timedelta(days=_int_arg(args, "days", 14, 1, MAX_DAYS))
        subject_ids = _matching_subject_ids(data, args.get("subject"))

        def in_range(value: str | None) -> bool:
            day = _day(value)
            return day is not None and today <= day <= until

        by_teacher = teacher_subject_ids(data.timetable)
        revision = {prep.item.id: prep for prep in exam_prep(data, today, until=until)}
        agenda = []
        for item in sorted(data.homeworks, key=lambda h: h.date or ""):
            if not in_range(item.date) or (subject_ids is not None and item.subject_id not in subject_ids):
                continue
            prep = revision.get(item.id)
            agenda.append(
                _compact(
                    {
                        "date": _dated(item.date),
                        "time": item.time_from,
                        "subject": _subject_name(data, item.subject_id),
                        "category": data.homework_categories.get(item.category_id)
                        if item.category_id is not None
                        else None,
                        "content": _cut(item.content),
                        "is_test": True if is_exam(data, item) else None,
                        "topics_to_revise": [
                            _compact(
                                {
                                    "date": _dated(t.date),
                                    "topic": _cut(t.topic, 160),
                                    "student_was_absent": True if t.absent else None,
                                }
                            )
                            for t in prep.topics
                        ]
                        if prep and prep.topics
                        else None,
                        "revise_since_previous_test_on": _dated(prep.since)
                        if prep and prep.since
                        else None,
                    }
                )
            )
        homework = []
        for item in sorted(data.homework_assignments, key=lambda h: h.due_date or ""):
            if not in_range(item.due_date):
                continue
            sid = infer_subject_id(item.teacher_id, by_teacher)
            if subject_ids is not None and sid not in subject_ids:
                continue
            homework.append(
                _compact(
                    {
                        "due": _dated(item.due_date),
                        "subject": _subject_name(data, sid),
                        "teacher": _teacher_name(data, item.teacher_id),
                        "topic": _cut(item.topic, 120),
                        "text": _cut(item.text),
                        "attached_files": [f.filename or "file" for f in item.attachments]
                        or None,
                    }
                )
            )
        changes = [
            _compact(
                {
                    "date": _dated(day),
                    "no": lesson.lesson_no,
                    "subject": _subject_name(data, lesson.subject_id),
                    "change": _change_kind(day, lesson, data),
                    "teacher": _teacher_name(data, lesson.teacher_id)
                    if lesson.is_substitution
                    else None,
                }
            )
            for day, lessons in sorted(data.timetable.items())
            if today <= day <= until
            for lesson in lessons
            if (lesson.is_canceled or lesson.is_substitution)
            and (subject_ids is None or lesson.subject_id in subject_ids)
        ]
        # Against the standing weekly plan: also a lesson in another room,
        # an extra or a missing lesson, a weekday without lessons.
        plan = [
            _compact(
                {
                    "date": _dated(diff.date),
                    "no": diff.lesson_no,
                    "difference": diff.kind,
                    "subject": _subject_name(data, diff.subject_id),
                    "usual_subject": _subject_name(data, diff.planned_subject_id),
                    "room": data.classrooms.get(diff.classroom_id) if diff.classroom_id is not None else None,
                    "usual_room": diff.planned_classroom,
                    "day_off": diff.free_day,
                }
            )
            for diff in plan_differences(data.timetable, data.standing_timetable, data.free_days)
            if today <= diff.date <= until and diff.kind != "cancelled"
        ]
        trips = [
            _compact(
                {
                    "from": _dated(trip.date_from),
                    "to": _dated(trip.date_to) if trip.date_to != trip.date_from else None,
                    "destination": _cut(trip.destination, 160),
                    "transport": trip.transport or None,
                    "coordinator": trip.coordinator,
                }
            )
            for trip in data.school_trips
            if (_day(trip.date_from) or date.max) <= until and (_day(trip.date_to) or date.min) >= today
        ]
        free_days = [
            _compact(
                {
                    "name": f.name,
                    "from": _dated(f.date_from),
                    "to": _dated(f.date_to),
                    # Only these lessons are off, not the whole day.
                    "only_lessons": free_day_lessons(f),
                }
            )
            for f in data.free_days
            if (_day(f.date_from) or date.max) <= until and (_day(f.date_to) or date.min) >= today
        ]
        return _compact(
            {
                "until": _dated(until),
                "agenda": agenda,
                "homework_due": homework,
                "timetable_changes": changes,
                "differences_from_usual_plan": plan or None,
                "school_trips": trips or None,
                "days_off": free_days,
                "nothing_planned": True
                if not (agenda or homework or changes or plan or trips or free_days)
                else None,
            }
        )


def _absences_left(data: LibrusData, today: date) -> dict[str, Any] | None:
    """The six tightest subjects of the absence allowance (absence_budget.py)."""
    budget = absence_budget(data, today)
    if budget is None or not budget.subjects:
        return None
    return {
        "semester": budget.semester,
        "semester_ends": budget.end.isoformat(),
        "note": "An estimate from the timetable; a negative number means already over half.",
        "subjects_fewest_first": {
            b.subject: {"absences_left": b.left, "absences_so_far": b.absent, "lessons_in_semester": b.expected}
            for b in budget.subjects[:6]
        },
    }


class AttendanceTool(_LibrusTool):
    name = "librus_get_attendance"
    description = (
        "Attendance: absences (excused and not yet excused), late arrivals, attendance "
        "percentage overall and per subject (below 50% in a subject risks not being "
        "classified), the dates of absences that still need an excuse, the "
        "justifications the parent sent with the school's decision, and what to catch "
        "up on after the latest absence (missed lessons with their topics, homework "
        "given meanwhile), and an estimate of how many more lessons can be missed in "
        "each subject this semester before more than half of them are missed."
    )
    parameters = _schema(
        {
            "days": (int, "Only the last N days. Defaults to the whole school year."),
            "student": _STUDENT_FIELD,
        }
    )

    async def _async_for_student(self, coordinator, data, today, args):
        # Imported here: sensor.py pulls in the whole entity platform.
        from .sensor import _SUBJECT_ATTENDANCE_MIN_RECORDS, _subject_attendance  # noqa: PLC0415

        since = today - timedelta(days=_int_arg(args, "days", 0, 0, 400)) if args.get("days") else None
        counts = {"present": 0, "late": 0, "absent_excused": 0, "absent_unexcused": 0}
        unexcused_dates: set[str] = set()
        recent = []
        for record in sorted(data.attendances, key=lambda a: a.date or "", reverse=True):
            kind = data.attendance_types.get(record.type_id) if record.type_id is not None else None
            day = _day(record.date)
            if kind is None or (since is not None and (day is None or day < since)):
                continue
            if kind.is_presence_kind:
                late = "późn" in kind.name.lower()
                counts["late" if late else "present"] += 1
                if not late:
                    continue
            elif kind.is_excused_absence:
                counts["absent_excused"] += 1
            else:
                counts["absent_unexcused"] += 1
                if day:
                    unexcused_dates.add(day.isoformat())
            if len(recent) < 15:
                sid = data.lesson_subjects.get(record.lesson_id) if record.lesson_id is not None else None
                recent.append(
                    _compact(
                        {
                            "date": _dated(day),
                            "lesson_no": record.lesson_no,
                            "subject": _subject_name(data, sid),
                            "type": kind.name,
                        }
                    )
                )
        total = sum(counts.values())
        per_subject = {
            name: s
            for name, s in _subject_attendance(data, coordinator.memo_owner).items()
            if s["total"] >= _SUBJECT_ATTENDANCE_MIN_RECORDS
        }
        return _compact(
            {
                "counts": counts,
                "attendance_percentage": round(
                    100 * (counts["present"] + counts["late"]) / total, 1
                )
                if total
                else None,
                "unexcused_absence_dates": sorted(unexcused_dates),
                "recent_absences_and_lates": recent,
                "subjects_lowest_first": dict(list(per_subject.items())[:6]) if since is None else None,
                "days_without_absence": days_since_last_absence(
                    data.attendances, data.attendance_types, data.school_class, today
                ),
                "justifications_sent": [
                    _compact(
                        {
                            "sent": _dated(j.posted),
                            "from": _dated(j.date_from),
                            "to": _dated(j.date_to),
                            "status": "accepted"
                            if j.is_accepted
                            else "rejected"
                            if j.is_rejected
                            else "waiting for the school",
                            "lessons": j.justified_absences or None,
                        }
                    )
                    for j in data.justifications[:8]
                ]
                or None,
                "catch_up_after_latest_absence": _catch_up_summary(data, today),
                "absences_left_this_semester": _absences_left(data, today),
            }
        )


def _catch_up_summary(data: LibrusData, today: date) -> dict[str, Any] | None:
    period = catch_up(data, today)
    if period is None:
        return None
    return _compact(
        {
            "absent_from": period["from"],
            "absent_to": period["to"],
            "school_days": period["days"],
            "back_on": period["back_on"],
            "missed_lessons": [
                _compact({**lesson, "topic": _cut(lesson["topic"], 160)})
                for lesson in period["lessons"][:25]
            ],
            "homework_given_meanwhile": [
                _compact(
                    {
                        "given": item["date"],
                        "due": item["due_date"],
                        "subject": item["subject"],
                        "topic": _cut(item["topic"], 120),
                    }
                )
                for item in period["homework"]
            ]
            or None,
        }
    )


class BehaviourTool(_LibrusTool):
    name = "librus_get_behaviour"
    description = (
        "Behaviour: teachers' notes (uwagi) with whether they are positive, negative or "
        "neutral, their category and text, and the formal behaviour grade (ocena z "
        "zachowania)."
    )
    parameters = _schema(
        {
            "days": (int, "Only notes from the last N days. Defaults to the whole school year."),
            "student": _STUDENT_FIELD,
        }
    )

    async def _async_for_student(self, coordinator, data, today, args):
        since = today - timedelta(days=_int_arg(args, "days", 0, 0, 400)) if args.get("days") else None
        notes = [
            _compact(
                {
                    "date": _dated(note.date),
                    "sentiment": note.sentiment,
                    "category": data.note_categories.get(note.category_id)
                    if note.category_id is not None
                    else None,
                    "teacher": _teacher_name(data, note.teacher_id),
                    "text": _cut(note.text),
                }
            )
            for note in sorted(data.notes, key=lambda n: n.date or "", reverse=True)
            if since is None or (_day(note.date) or date.min) >= since
        ][:20]
        behaviour = None
        if data.behaviour_grades:
            latest = max(data.behaviour_grades, key=lambda b: b.add_date or "")
            behaviour = _compact(
                {
                    "grade": latest.display or None,
                    "name": latest.name,
                    "date": _dated(latest.add_date),
                    "comment": _cut("; ".join(c.strip() for c in latest.comments)),
                }
            )
        return _compact(
            {
                "notes": notes,
                "no_notes": True if not notes else None,
                "behaviour_grade": behaviour,
                "days_without_negative_note": days_since_last_negative_note(
                    data.notes, data.school_class, today
                ),
            }
        )


def _plan_change_summary(data: Any) -> dict[str, Any]:
    """Cancelled lessons and substitutions this school year, per subject."""
    per_subject: dict[str, dict[str, int]] = {}
    for change in data.plan_changes:
        name = data.subjects.get(change.original_subject_id, "?")
        counts = per_subject.setdefault(name, {"cancelled": 0, "substitutions": 0})
        counts["cancelled" if change.kind == "cancelled" else "substitutions"] += 1
    return {
        "cancelled": sum(c["cancelled"] for c in per_subject.values()),
        "substitutions": sum(c["substitutions"] for c in per_subject.values()),
        "per_subject": per_subject,
    }


class SchoolInfoTool(_LibrusTool):
    name = "librus_get_school_info"
    description = (
        "The student's school and class: class name, homeroom teacher, school name and "
        "address, the student's number in the class register, today's lucky number "
        "(szczęśliwy numerek: the student with that number is not asked to answer that "
        "day) and whether it is theirs, the semester and school-year end dates, the "
        "documents the school shares with parents (forms, regulations), the books lent "
        "by the school library, and how many lessons were cancelled or covered by a "
        "substitute this school year (per subject)."
    )
    parameters = _schema({"student": _STUDENT_FIELD})

    async def _async_for_student(self, coordinator, data, today, args):
        from .sensor import _student_number  # noqa: PLC0415

        number, _source = _student_number(coordinator)
        cls = data.school_class
        school = data.school
        lucky = data.lucky_number
        return _compact(
            {
                "class": cls.display_name if cls else None,
                "homeroom_teacher": _teacher_name(data, cls.tutor_id) if cls else None,
                "school": _compact(
                    {
                        "name": school.name,
                        "town": school.town,
                        "street": school.street,
                    }
                )
                if school
                else None,
                "student_number": number,
                "lucky_number": _compact(
                    {
                        "number": lucky.number,
                        "for_day": _dated(lucky.day),
                        "is_the_students_number": (lucky.number == number)
                        if number is not None
                        else None,
                    }
                )
                if lucky
                else None,
                "first_semester_ends": _dated(cls.end_first_semester) if cls else None,
                "school_year_ends": _dated(cls.end_school_year) if cls else None,
                "school_documents": [
                    _compact({"name": _cut(f.name, 160), "added": _dated(f.added)})
                    for f in data.school_files[:15]
                ]
                or None,
                "library_books": [
                    _compact(
                        {"title": _cut(b.title, 160), "author": b.author, "lent_on": _dated(b.lent_on)}
                    )
                    for b in data.library_lendings[:30]
                ]
                or None,
                "plan_changes_this_year": _plan_change_summary(data) if data.plan_changes else None,
            }
        )


class MessagesTool(_LibrusTool):
    name = "librus_get_messages"
    description = (
        "Recent private messages from teachers and the school (sender, subject line, the "
        "start of the text, whether it is unread), messages the parent sent (to whom) and "
        "school announcements. Listing does not mark anything as read. Each message has an "
        "id for librus_get_full_message, when that tool is available."
    )
    parameters = _schema(
        {
            "days": (int, "Only the last N days. Defaults to 14."),
            "student": _STUDENT_FIELD,
        }
    )

    async def _async_for_student(self, coordinator, data, today, args):
        since = today - timedelta(days=_int_arg(args, "days", 14, 1, MAX_DAYS))
        messages = [
            _compact(
                {
                    "id": m.id,
                    "date": _dated(m.send_date),
                    "from": m.sender_name,
                    "topic": _cut(m.topic, 120),
                    "text": _cut(m.content, 400),
                    "unread": True if not m.read_date else None,
                    "attachment": True if m.has_attachment else None,
                }
            )
            for m in sorted(data.messages, key=lambda m: m.send_date or "", reverse=True)
            if (_day(m.send_date) or date.min) >= since
        ][:15]
        sent = [
            _compact(
                {
                    "id": m.id,
                    "date": _dated(m.send_date),
                    "to": m.receiver_name,
                    "topic": _cut(m.topic, 120),
                    "text": _cut(m.content, 200),
                }
            )
            for m in sorted(data.sent_messages, key=lambda m: m.send_date or "", reverse=True)
            if (_day(m.send_date) or date.min) >= since
        ][:10]
        announcements = [
            _compact(
                {
                    "date": _dated(n.start_date or n.creation_date),
                    "topic": _cut(n.subject, 120),
                    "text": _cut(n.content, 400),
                    "unread": True if not n.was_read else None,
                }
            )
            for n in sorted(
                data.school_notices, key=lambda n: n.creation_date or n.start_date or "", reverse=True
            )
            if (_day(n.creation_date or n.start_date) or date.min) >= since
        ][:10]
        return _compact(
            {
                "messages_available": True if data.messages_available else None,
                "unread_messages": data.unread_message_count,
                "messages": messages,
                "sent_messages": sent,
                "announcements": announcements,
            }
        )


_FULL_MESSAGE_MAX = 6000


def _full_text(text: str | None) -> str | None:
    """The message body with its line breaks (lists of what to bring),
    blank-line runs squeezed, cut at _FULL_MESSAGE_MAX."""
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    kept: list[str] = []
    for line in lines:
        if line or (kept and kept[-1]):
            kept.append(line)
    body = "\n".join(kept).strip()
    if not body:
        return None
    return body if len(body) <= _FULL_MESSAGE_MAX else body[: _FULL_MESSAGE_MAX - 1].rstrip() + "\u2026"


def full_messages_allowed(coordinator: LibrusDataUpdateCoordinator) -> bool:
    """Whether this student's entry lets Assist open whole messages (read
    live: the option doesn't reload the integration)."""
    return bool(
        coordinator.config_entry.options.get(
            CONF_ASSIST_FULL_MESSAGES, DEFAULT_ASSIST_FULL_MESSAGES
        )
    )


class FullMessageTool(_LibrusTool):
    """The one tool that changes something in Librus: opening a message in
    Wiadomości marks it read there (CONFIRMED live 2026-09-06), exactly like
    opening it in the Librus app. Offered only when a student's entry has
    "Let Assist open whole messages" on (CONF_ASSIST_FULL_MESSAGES), and
    only for message ids on that student's own lists - never a guessed id
    or a topic, which could open (and mark read) the wrong message."""

    name = "librus_get_full_message"
    description = (
        "The whole text of one message, by the id librus_get_messages gives it - use it "
        "when the start of the text there is not enough, e.g. what to bring or wear for an "
        "event. Opening a message marks it as read in Librus, so open only messages the "
        "question is really about."
    )
    parameters = _schema(
        {
            "message_id": (str, "The message's id from librus_get_messages."),
            "student": _STUDENT_FIELD,
        }
    )

    def __init__(self) -> None:
        super().__init__()
        annotations = getattr(llm, "ToolAnnotations", None)
        if annotations is not None:
            self.annotations = annotations(
                read_only=False, destructive=False, idempotent=True, open_world=True
            )

    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> Any:
        args = tool_input.tool_args or {}
        message_id = str(args.get("message_id") or "").strip()
        if not message_id:
            return _result({"error": "message_id is required."}, error=True)
        students = _students(hass)
        wanted = args.get("student")
        if wanted:
            students = [s for s in students if _name_matches(s[0], str(wanted))]
            if not students:
                return _result(
                    {
                        "error": f"No student matches {str(wanted)!r}. Students: "
                        + ", ".join(name for name, _ in _students(hass))
                    },
                    error=True,
                )
        found = [
            (name, coordinator, hit)
            for name, coordinator in students
            if (hit := coordinator.find_message(message_id)) is not None
        ]
        if len(found) > 1:
            return _result(
                {
                    "error": f"Message id {message_id!r} is on the lists of several"
                    " students (" + ", ".join(name for name, _, _ in found) + ")."
                    " Call again with student."
                },
                error=True,
            )
        if not found:
            return _result(
                {
                    "error": f"No message with id {message_id!r} on the lists"
                    " librus_get_messages shows. Use an id from there."
                },
                error=True,
            )
        name, coordinator, (mailbox, listed) = found[0]
        if not full_messages_allowed(coordinator):
            return _result(
                {
                    "error": f"Opening whole messages is turned off for {name}"
                    " (Librus Synergia -> Configure)."
                },
                error=True,
            )
        try:
            raw = await coordinator.async_open_message(mailbox, message_id)
        except LibrusError as err:
            return _result({"error": f"Librus did not open the message: {err}"}, error=True)
        details = message_details(raw, mailbox, message_id)
        if details is None:
            return _result({"error": "Librus sent back no message."}, error=True)
        return _result(
            {
                "today": _dated(dt_util.now().date()),
                "student": name,
                "message": _compact(
                    {
                        "id": message_id,
                        "sent_by_parent": True if mailbox == "outbox" else None,
                        "date": _dated(details.get("send_date")),
                        "from": details.get("sender") if mailbox != "outbox" else None,
                        "to": [r["name"] for r in details.get("receivers") or [] if r.get("name")]
                        if mailbox == "outbox"
                        else None,
                        "topic": details.get("topic"),
                        "text": _full_text(details.get("content")),
                        "attachments": [
                            a["filename"] for a in details.get("attachments") or [] if a.get("filename")
                        ],
                        "was_unread": True if mailbox != "outbox" and not listed.read_date else None,
                    }
                ),
            }
        )


class LessonTopicsTool(_LibrusTool):
    name = "librus_get_lesson_topics"
    description = (
        "What was taught: the topic of every lesson held, by date and lesson number, with "
        "whether the student missed it. Use it for 'what was in maths yesterday', 'what did "
        "she miss while ill', 'what have they covered in history this month'."
    )
    parameters = _schema(
        {
            "date": (str, "Only this day, YYYY-MM-DD."),
            "days": (int, "How many days back from today. Defaults to 7, at most 60."),
            "subject": (str, "Only this subject (part of its name)."),
            "student": _STUDENT_FIELD,
        }
    )

    async def _async_for_student(self, coordinator, data, today, args):
        only = _day(str(args.get("date") or ""))
        since = today - timedelta(days=_int_arg(args, "days", 7, 1, MAX_DAYS))
        subject_ids = _matching_subject_ids(data, args.get("subject"))
        missed = missed_lessons(data)
        lessons = []
        for t in sorted(data.lesson_topics, key=lambda t: (t.date or "", t.lesson_no or 0)):
            day = _day(t.date)
            if day is None or (only is not None and day != only) or (only is None and day < since):
                continue
            if subject_ids is not None and t.subject_id not in subject_ids:
                continue
            absent = (day.isoformat(), t.lesson_no) in missed
            lessons.append(
                _compact(
                    {
                        "date": _dated(day),
                        "no": t.lesson_no,
                        "subject": _subject_name(data, t.subject_id),
                        "topic": _cut(t.topic, 200),
                        "trip": True if t.is_trip else None,
                        "student_was_absent": True if absent else None,
                    }
                )
            )
        return _compact(
            {
                "lessons": lessons[-80:],
                "missed_by_student": sum(1 for l in lessons if l.get("student_was_absent")) or None,
                "no_topics": True if not lessons else None,
            }
        )


class CountLessonsTool(_LibrusTool):
    name = "librus_count_lessons"
    description = (
        "How many lessons of a subject fall between two dates, with each lesson's date and "
        "number. Days off and cancelled lessons are left out. Weeks up to 3 weeks ahead "
        "come from the real timetable, later ones from the standard weekly plan. Use it for "
        "'how many maths lessons until the test' (find the test's date with "
        "librus_get_upcoming first) or 'how many PE lessons are left before the holidays'."
    )
    parameters = _schema(
        {
            "subject": (str, "The subject: its name or part of it, several separated by commas."),
            "date_from": (str, "First day counted, YYYY-MM-DD. Defaults to today."),
            "date_to": (str, "Last day counted (included), YYYY-MM-DD."),
            "student": _STUDENT_FIELD,
        }
    )

    async def _async_for_student(self, coordinator, data, today, args):
        start = _day(str(args.get("date_from") or "")) or today
        end = _day(str(args.get("date_to") or ""))
        if end is None:
            return {"error": "date_to (YYYY-MM-DD) is needed."}
        if end < start or (end - start).days > MAX_RANGE_DAYS:
            return {"error": f"date_to must be after date_from and within {MAX_RANGE_DAYS} days."}
        subjects = match_subjects(data, str(args.get("subject") or ""))
        if not subjects:
            return {
                "error": f"No subject matches {args.get('subject')!r}.",
                "subjects": sorted(data.subjects.values()),
            }
        timetable = dict(data.timetable)
        weeks = on_demand_week_starts(start, end)
        if weeks:
            timetable.update(
                await coordinator.async_get_timetable_weeks(weeks, fetch_weeks=COUNT_FETCH_WEEKS)
            )
        lessons = count_lessons(data, timetable, set(subjects), start, end, today)
        from_plan = sum(1 for lesson in lessons if lesson.source == "plan")
        return _compact(
            {
                "subjects": sorted(subjects.values()),
                "from": _dated(start),
                "to": _dated(end),
                "count": len(lessons),
                "counted_from_the_standard_plan": from_plan or None,
                "lessons": [
                    _compact(
                        {
                            "date": _dated(lesson.day),
                            "no": lesson.lesson_no,
                            "subject": subjects.get(lesson.subject_id),
                        }
                    )
                    for lesson in lessons[:60]
                ],
            }
        )


TOOLS: tuple[type[_LibrusTool], ...] = (
    TimetableTool,
    CountLessonsTool,
    GradesTool,
    UpcomingTool,
    LessonTopicsTool,
    AttendanceTool,
    BehaviourTool,
    SchoolInfoTool,
    MessagesTool,
)


# ---------------------------------------------------------------------------
# The API and its registration
# ---------------------------------------------------------------------------


class LibrusLLMAPI(llm.API):
    """The tool set a conversation agent turns on as "Librus Synergia"."""

    async def async_get_api_instance(self, llm_context: llm.LLMContext) -> llm.APIInstance:
        students = _students(self.hass)
        if students:
            who = "; ".join(
                f"{name} (class {coordinator.data.school_class.display_name})"
                if coordinator.data.school_class
                else name
                for name, coordinator in students
            )
        else:
            who = "no student data loaded yet"
        tools: list[llm.Tool] = [tool() for tool in TOOLS]
        full_messages = any(full_messages_allowed(c) for _, c in students)
        if full_messages:
            tools.append(FullMessageTool())
            changes = (
                "The tools only read data, except librus_get_full_message: opening a message "
                "marks it read in Librus, so open only the messages the question is about - "
                "for 'what to bring or wear' questions, the ones about that event. Nothing "
                "is ever sent."
            )
        else:
            changes = "The tools only read data; nothing is changed or sent."
        prompt = (
            "Librus Synergia is the Polish school e-register. Use the librus_* tools to "
            "answer questions about school for: "
            f"{who}. Today is {_dated(dt_util.now().date())}. Every date in tool results "
            "comes with its weekday; trust those weekdays instead of working them out. "
            "For 'tomorrow' or a weekday, pass that date to librus_get_timetable. "
            f"{changes} Answer in the user's language and keep subject names as "
            "Librus writes them."
        )
        return llm.APIInstance(
            api=self,
            api_prompt=prompt,
            llm_context=llm_context,
            tools=tools,
        )


@callback
def async_setup_llm_api(hass: HomeAssistant) -> None:
    """Register the API once per Home Assistant run (it looks up loaded
    entries on every call, so later entries need nothing more)."""
    if _DATA_UNREGISTER in hass.data:
        return
    try:
        unregister = llm.async_register_api(
            hass, LibrusLLMAPI(hass=hass, id=LLM_API_ID, name=LLM_API_NAME)
        )
    except Exception as err:  # noqa: BLE001 - never block the integration over this
        _LOGGER.warning("Could not register the Librus Synergia LLM API: %s", err)
        return
    # Home Assistant before 2025 returns None and cannot unregister; the
    # API then stays registered until restart and simply finds no students.
    hass.data[_DATA_UNREGISTER] = unregister


@callback
def async_unload_llm_api(hass: HomeAssistant) -> None:
    """Remove the API with the last entry, where Home Assistant allows it."""
    unregister = hass.data.get(_DATA_UNREGISTER)
    if callable(unregister):
        unregister()
        hass.data.pop(_DATA_UNREGISTER)
