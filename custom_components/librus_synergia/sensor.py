"""Sensor platform for the Librus Synergia (unofficial) integration."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable, Hashable
from datetime import date, datetime, timedelta
from typing import Any, TypeVar

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from librus_synergia.models import (
    AttendanceTypeData,
    BehaviourGradeData,
    GradeData,
    GradingSystemData,
    LessonData,
    LibrusData,
    MessageData,
    PointGradeData,
)
from librus_synergia.parsers import justified_dates, plan_differences, point_grades_percentage

from . import LibrusConfigEntry, librus_device_info
from .ai_summary import MAX_STATE_LENGTH, LibrusWeeklySummary
from .calendar_feed import feed_url
from .lesson_count import lessons_before
from .const import (
    CONF_CALENDAR_FEED_ENABLED,
    CONF_CALENDAR_FEED_TOKEN,
    DEFAULT_CALENDAR_FEED_ENABLED,
    CONF_MESSAGE_SENDING_ENABLED,
    DEFAULT_MESSAGE_SENDING_ENABLED,
    ATTR_SUBJECT_ID,
    AVERAGE_MODE_ARITHMETIC,
    AVERAGE_MODE_WEIGHTED,
    CONF_ANNOUNCEMENTS_ENABLED,
    CONF_AVERAGE_MODE,
    CONF_BEHAVIOUR_GRADES_ENABLED,
    CONF_DESCRIPTIVE_GRADES_ENABLED,
    CONF_EXTRA_CALENDARS,
    CONF_HIDE_EMPTY_SUBJECTS,
    CONF_STATUS_RULES,
    CONF_STUDENT_NUMBER,
    CONF_SUBJECT_COLORS,
    DEFAULT_ANNOUNCEMENTS_ENABLED,
    DEFAULT_AVERAGE_MODE,
    DEFAULT_BEHAVIOUR_GRADES_ENABLED,
    DEFAULT_DESCRIPTIVE_GRADES_ENABLED,
    DEFAULT_HIDE_EMPTY_SUBJECTS,
    DOMAIN,
    EVENT_CHILD_STATUS_CHANGED,
    STATUS_OPTIONS,
)
from .coordinator import (
    LibrusDataUpdateCoordinator,
    _days_since,
    days_since_last_negative_note,
    good_grade_streak,
    grade_improvements,
    infer_subject_id,
    lesson_change,
    school_file_url,
    teacher_subject_ids,
)
from .coordinator import (
    behaviour_month as _behaviour_month,
    calculate_average as _calculate_average,
)
from .absence_budget import MIN_HELD, AbsenceBudget, absence_budget
from .absence_days import is_late_type_name
from .catch_up import catch_up
from .lesson_topics import topic_rows
from .semester_summary import semester_summary
from .exam_prep import ExamPrep, exam_kind, exam_prep, topics_as_dicts, week_load
from .binary_sensor import exam_moments
from .child_status import (
    STATUS_LEVELS,
    STATUS_RULES,
    StatusInputs,
    StatusResult,
    evaluate as evaluate_status,
)
from .average_history import (
    points_statistic_id,
    statistic_id_prefix,
    subject_statistic_id,
)
from .forecast import (
    HONOURS_AVERAGE,
    DataMemo,
    SubjectForecast,
    current_semester,
    forecast_basis,
    overall_with_points,
    point_sums,
    report_average,
    subject_forecasts,
)
from .other_calendars import OtherActivity, async_other_activities
from .proposals import proposals_summary
from .subject_colors import palette_slots, parse_subject_colors, student_subjects
from .school_day import (
    SchoolDay,
    SchoolDayRefresh,
    SkipUnchangedUpdates,
    next_end,
    next_start,
    school_days,
)

_T = TypeVar("_T")

# Shared per coordinator data object (see forecast.DataMemo): every subject
# average sensor needs its subject's grades and the grade corrections, and
# the Next/Current lesson sensors the sorted timetable - worked out once per
# update instead of once per entity and property.
_GRADES_BY_SUBJECT = DataMemo()
_GRADE_IMPROVEMENTS = DataMemo()
_SORTED_LESSONS = DataMemo()
_TEXT_GRADES_BY_SUBJECT = DataMemo()
_POINT_GRADES_BY_SUBJECT = DataMemo()
_SUBJECT_AVERAGES = DataMemo()
# One pass over the attendance records for the Attendance, Unexcused
# absences, Subject attendance and Attendance streak sensors.
_ATTENDANCE = DataMemo()


def _grades_by_subject(
    data: LibrusData, owner: Hashable | None = None
) -> dict[Any, list[GradeData]]:
    """subject id -> that subject's grades, in the order Librus sent them."""

    def group() -> dict[Any, list[GradeData]]:
        result: dict[Any, list[GradeData]] = {}
        for grade in data.grades:
            result.setdefault(grade.subject_id, []).append(grade)
        return result

    return _GRADES_BY_SUBJECT.get(data, None, group, owner=owner)


def _grade_improvements(
    data: LibrusData, owner: Hashable | None = None
) -> tuple[dict[int, str], set[int]]:
    """`coordinator.grade_improvements` over all grades, once per data."""
    return _GRADE_IMPROVEMENTS.get(
        data, None, lambda: grade_improvements(data.grades), owner=owner
    )


def _latest_grade(grades: list[GradeData], *, subject_id: int | None = None) -> GradeData | None:
    candidates = [
        g
        for g in grades
        if not g.is_semester_proposition
        and not g.is_final_proposition
        and not g.is_semester
        and not g.is_final
        and (subject_id is None or g.subject_id == subject_id)
        and g.add_date
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda g: g.add_date)


# ----------------------------------------------------------------------
# Timetable-derived helpers (shared by the Next/Current lesson sensors and
# the School sensor's bell-schedule attribute). All client-side over the
# coordinator's already-fetched current+next-week timetable - no extra API
# calls.
# ----------------------------------------------------------------------


def _lesson_bounds(day: date, lesson: LessonData) -> tuple[datetime, datetime] | None:
    """Local-timezone (start, end) datetimes for one lesson, or None if it
    has no usable HourFrom/HourTo (mirrors calendar.py's `_lesson_to_event`
    parsing)."""
    if not lesson.hour_from or not lesson.hour_to:
        return None
    try:
        start_t = datetime.strptime(lesson.hour_from, "%H:%M").time()
        end_t = datetime.strptime(lesson.hour_to, "%H:%M").time()
    except ValueError:
        return None
    return (
        dt_util.as_local(datetime.combine(day, start_t)),
        dt_util.as_local(datetime.combine(day, end_t)),
    )


def _sorted_lessons(
    data: LibrusData, owner: Hashable | None = None
) -> list[tuple[datetime, datetime, date, LessonData]]:
    """Every timetable lesson with a valid time, flattened and sorted by
    start. Keeps parallel-group lessons (a single period split into two
    language classes, say) - both appear, ordered by start then arbitrarily.
    Shared between callers (keyed by the local date, like
    `school_day.school_days`) - don't modify it."""
    return _SORTED_LESSONS.get(
        data, dt_util.now().date(), lambda: _sort_lessons(data), owner=owner
    )


def _sort_lessons(data: LibrusData) -> list[tuple[datetime, datetime, date, LessonData]]:
    out: list[tuple[datetime, datetime, date, LessonData]] = []
    for day, lessons in data.timetable.items():
        for lesson in lessons:
            bounds = _lesson_bounds(day, lesson)
            if bounds is not None:
                out.append((bounds[0], bounds[1], day, lesson))
    out.sort(key=lambda item: item[0])
    return out


def _lesson_subject(lesson: LessonData, data: LibrusData) -> str:
    if lesson.subject_id is None:
        return "Lekcja"
    return data.subjects.get(lesson.subject_id, f"Lekcja {lesson.subject_id}")


def _has_parallel_group(day: date, lesson: LessonData, data: LibrusData) -> bool:
    """Whether `lesson`'s own period slot (same day + LessonNo) holds MORE
    than one lesson - parallel groups, e.g. split language subgroups,
    CONFIRMED real (see `merge_timetables`' docstring). Librus's API
    doesn't expose which group the logged-in student is actually in
    anywhere this project has found, so there's no way to pick the "right"
    one - `LibrusNextLessonSensor`/`LibrusCurrentLessonSensor`'s `_pick()`
    just takes the first lesson in `_sorted_lessons`' flattened order,
    which may or may not be the student's real group. This makes that
    ambiguity visible (via the `has_parallel_group` attribute) instead of
    silently showing a subject that might be wrong (code review).

    Kindergarten lessons have no LessonNo at all (always None) - comparing
    None to None would flag every lesson of the day, so those match on the
    same start time instead."""
    if lesson.lesson_no is None:
        return (
            sum(1 for other in data.timetable.get(day, []) if other.hour_from == lesson.hour_from)
            > 1
        )
    return sum(1 for other in data.timetable.get(day, []) if other.lesson_no == lesson.lesson_no) > 1


def _lesson_attrs(
    start: datetime, end: datetime, day: date, lesson: LessonData, data: LibrusData
) -> dict[str, Any]:
    return {
        ATTR_SUBJECT_ID: lesson.subject_id,
        "subject": _lesson_subject(lesson, data),
        "lesson_no": lesson.lesson_no,
        "date": day.isoformat(),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "teacher": data.teachers.get(lesson.teacher_id) if lesson.teacher_id is not None else None,
        "classroom": (
            data.classrooms.get(lesson.classroom_id) if lesson.classroom_id is not None else None
        ),
        "is_substitution": lesson.is_substitution,
        "has_parallel_group": _has_parallel_group(day, lesson, data),
        **_lesson_change_attrs(day, lesson, data),
    }


def _lesson_change_attrs(day: date, lesson: LessonData, data: LibrusData) -> dict[str, Any]:
    """`change` (substitution / room_change / moved) and the original
    subject, teacher and room of a substituted lesson."""
    change = lesson_change(day, lesson, data)
    return {
        "change": change["kind"],
        "room_changed": change["room_changed"],
        "original_classroom": change["original_classroom"],
        "original_subject": change["original_subject"],
        "original_teacher": change["original_teacher"],
    }


def _bell_schedule(timetable: dict[date, list[LessonData]]) -> list[dict[str, Any]]:
    """A period-number -> {start, end} table derived from whatever times
    actually appear in the timetable. Per lesson number, the most commonly
    seen HourFrom/HourTo pair wins (handles the odd shortened day without
    letting it redefine the normal bell times)."""
    seen: dict[int, dict[tuple[str, str], int]] = {}
    for lessons in timetable.values():
        for lesson in lessons:
            if lesson.lesson_no is None or not lesson.hour_from or not lesson.hour_to:
                continue
            slot = seen.setdefault(lesson.lesson_no, {})
            key = (lesson.hour_from, lesson.hour_to)
            slot[key] = slot.get(key, 0) + 1
    schedule: list[dict[str, Any]] = []
    for lesson_no in sorted(seen):
        (hour_from, hour_to), _count = max(seen[lesson_no].items(), key=lambda kv: kv[1])
        schedule.append({"lesson_no": lesson_no, "start": hour_from, "end": hour_to})
    return schedule


def _subject_teachers(data: LibrusData) -> dict[str, list[str]]:
    """subject name -> sorted list of distinct teacher names, derived from
    every current+next-week timetable lesson - the closest thing to a
    "who teaches what" directory this API exposes. A subject taught by more
    than one teacher (parallel groups, e.g. split language classes) lists
    all of them. Previously the homeroom teacher (Class sensor) was the
    only teacher surfaced anywhere - subject teachers never were."""
    seen: dict[str, set[str]] = {}
    for lessons in data.timetable.values():
        for lesson in lessons:
            if lesson.subject_id is None or lesson.teacher_id is None:
                continue
            teacher_name = data.teachers.get(lesson.teacher_id)
            if not teacher_name:
                continue
            subject_name = data.subjects.get(lesson.subject_id, f"Lekcja {lesson.subject_id}")
            seen.setdefault(subject_name, set()).add(teacher_name)
    return {subject: sorted(names) for subject, names in sorted(seen.items())}


# A grade's edit as the coordinator noticed it (grade_edit): kind, grade id
# -> {"changed_at", "previous"} or None.
type _EditLookup = Callable[[str, Any], dict[str, Any] | None]


def _edit_attrs(edits: _EditLookup | None, source: str, grade_id: Any) -> dict[str, Any]:
    """`changed_at` / `previous` for a grade edited in Librus after it was
    given (issue #28: the cards put it back at the top) - nothing for one
    never edited, so other grades keep their attributes as they were."""
    if edits is None:
        return {}
    return edits(source, grade_id) or {}


def _point_grade_log(
    data: LibrusData, grades: list[PointGradeData], edits: _EditLookup | None = None
) -> list[dict[str, Any]]:
    """Point grades newest first, for attributes."""
    return [
        {
            "value": g.value,
            "points": g.points,
            "max_points": g.max_points,
            "percentage": g.percentage,
            "category": g.category,
            "weight": g.weight,
            "counts_to_average": g.counts_to_average,
            "date": g.add_date,
            # The semester Librus files the grade under (1 or 2) - not always
            # the one its date falls in (a grade entered after the semester
            # boundary for work done before it), so cards split by this.
            "semester": g.semester,
            "subject": data.subjects.get(g.subject_id) if g.subject_id is not None else None,
            "teacher": data.teachers.get(g.teacher_id) if g.teacher_id is not None else None,
            "comments": list(g.comments),
            **_edit_attrs(edits, "point_grades", g.id),
        }
        for g in sorted(grades, key=lambda g: g.add_date or "", reverse=True)
    ]


def _by_subject(items: list[Any]) -> dict[Any, list[Any]]:
    out: dict[Any, list[Any]] = {}
    for item in items:
        out.setdefault(item.subject_id, []).append(item)
    return out


def _text_grade_attrs(
    data: LibrusData,
    subject_id: int,
    owner: Hashable | None = None,
    edits: _EditLookup | None = None,
) -> dict[str, Any]:
    """A subject's text grades (free text instead of a number) - only when
    it has any. Grouped by subject once per data object, not filtered out
    of every text grade by every subject sensor."""
    grades = _TEXT_GRADES_BY_SUBJECT.get(
        data, None, lambda: _by_subject(data.text_grades), owner=owner
    ).get(subject_id)
    if not grades:
        return {}
    return {
        "text_grades": [
            {
                "value": g.value,
                "category": g.category,
                "date": g.date,
                "semester": g.semester,
                "teacher": data.teachers.get(g.teacher_id) if g.teacher_id is not None else None,
                **_edit_attrs(edits, "text_grades", g.id),
            }
            for g in grades
        ]
    }


def _point_grade_attrs(
    data: LibrusData,
    subject_id: int,
    owner: Hashable | None = None,
    edits: _EditLookup | None = None,
) -> dict[str, Any]:
    """A subject's point grades and their percentage - only when it has any,
    so 1-6 schools see no extra attributes."""
    grades = _POINT_GRADES_BY_SUBJECT.get(
        data, None, lambda: _by_subject(data.point_grades), owner=owner
    ).get(subject_id)
    if not grades:
        return {}
    earned, possible = point_sums(grades)
    return {
        "points_percentage": point_grades_percentage(grades),
        # The weighted sums behind it (cards add a score to them).
        "points_earned": earned,
        "points_possible": possible,
        # Each semester's own percentage (Semester comparison card).
        "points_percentage_semester_1": point_grades_percentage(
            [g for g in grades if g.semester == 1]
        ),
        "points_percentage_semester_2": point_grades_percentage(
            [g for g in grades if g.semester == 2]
        ),
        "point_grades": _point_grade_log(data, grades, edits),
    }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LibrusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Librus Synergia sensors from a config entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            LibrusOverallAverageSensor(coordinator, entry),
            LibrusGradeForecastSensor(coordinator, entry),
            LibrusProposedGradesSensor(coordinator, entry),
            LibrusAttendanceSensor(coordinator, entry),
            LibrusUnexcusedAbsencesSensor(coordinator, entry),
            LibrusJustificationsSensor(coordinator, entry),
            LibrusLessonTopicsSensor(coordinator, entry),
            LibrusPlanChangesSensor(coordinator, entry),
            LibrusSchoolTripsSensor(coordinator, entry),
            LibrusSchoolDocumentsSensor(coordinator, entry),
            LibrusLibraryBooksSensor(coordinator, entry),
            LibrusCancelledLessonsSensor(coordinator, entry),
            LibrusSubjectAttendanceSensor(coordinator, entry),
            LibrusChildStatusSensor(coordinator, entry),
            LibrusNextLessonSensor(coordinator, entry),
            LibrusCurrentLessonSensor(coordinator, entry),
            LibrusSchoolStartSensor(coordinator, entry),
            LibrusSchoolEndSensor(coordinator, entry),
            LibrusSchoolDayEndSensor(coordinator, entry),
            LibrusNextExamSensor(coordinator, entry),
            LibrusLuckyNumberSensor(coordinator, entry),
            LibrusUnreadAnnouncementsSensor(coordinator, entry),
            LibrusBehaviourNoticesSensor(coordinator, entry),
            LibrusUnreadMessagesSensor(coordinator, entry),
            LibrusSchoolSensor(coordinator, entry),
            LibrusClassSensor(coordinator, entry),
            LibrusHomeworkAssignmentsSensor(coordinator, entry),
            LibrusBehaviourGradeSensor(coordinator, entry),
            LibrusDescriptiveGradesSensor(coordinator, entry),
            LibrusAttendanceStreakSensor(coordinator, entry),
            LibrusBehaviourStreakSensor(coordinator, entry),
            LibrusGoodGradeStreakSensor(coordinator, entry),
            LibrusRankSensor(coordinator, entry),
            LibrusStatusSensor(coordinator, entry),
            LibrusLastUpdateSensor(coordinator, entry),
        ]
    )

    # Point grades: only at schools that use them.
    if coordinator.point_grades_enabled or (
        coordinator.data is not None and coordinator.data.point_grades
    ):
        async_add_entities([LibrusPointGradesSensor(coordinator, entry)])

    # The calendar feed's link - only while "Calendar link for others" is on.
    if entry.options.get(CONF_CALENDAR_FEED_ENABLED, DEFAULT_CALENDAR_FEED_ENABLED) and entry.data.get(
        CONF_CALENDAR_FEED_TOKEN
    ):
        async_add_entities([LibrusCalendarFeedSensor(coordinator, entry)])
    elif entity_id := er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_calendar_feed"
    ):
        er.async_get(hass).async_remove(entity_id)

    # The weekly AI summary exists only while an ai_task entity is picked in
    # the options.
    if coordinator.weekly_summary is not None:
        async_add_entities([LibrusWeeklySummarySensor(coordinator.weekly_summary, entry)])
    elif entity_id := er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_weekly_summary"
    ):
        er.async_get(hass).async_remove(entity_id)

    # Subjects are only known from live account data - discover new ones as
    # the coordinator sees them and add an average sensor per subject.
    known_subject_ids: set[int] = set()
    hide_empty = bool(entry.options.get(CONF_HIDE_EMPTY_SUBJECTS, DEFAULT_HIDE_EMPTY_SUBJECTS))

    def _add_new_subjects() -> None:
        data = coordinator.data
        if data is None:
            return
        graded_ids = {
            g.subject_id
            for g in (*data.grades, *data.point_grades, *data.text_grades)
            if g.subject_id is not None
        }
        # Fall back to subject ids seen on grades even if the (unverified)
        # Subjects lookup hasn't resolved a name for it yet. With "hide
        # subjects without grades" on, only subjects that have a grade.
        seen_ids = graded_ids if hide_empty else set(data.subjects) | graded_ids
        new_ids = seen_ids - known_subject_ids
        if not new_ids:
            return
        known_subject_ids.update(new_ids)
        async_add_entities(
            LibrusSubjectAverageSensor(coordinator, entry, subject_id) for subject_id in new_ids
        )

    data = coordinator.data
    # Subject sensors that no longer belong: with "hide subjects without
    # grades" on, a subject that still has no grade (turning the option on
    # reloads the entry); and either way, a subject that is gone - not in
    # Subjects any more and without a grade (a new school year, another
    # class). Those used to stay forever as `unknown` entities. Only when
    # Subjects actually answered: an empty lookup (a failed fetch) would
    # otherwise remove every subject sensor.
    if data is not None and (hide_empty or data.subjects):
        graded = {
            str(g.subject_id)
            for g in (*data.grades, *data.point_grades, *data.text_grades)
            if g.subject_id is not None
        }
        keep = graded if hide_empty else graded | {str(sid) for sid in data.subjects}
        registry = er.async_get(hass)
        prefix, suffix = f"{entry.entry_id}_subject_", "_average"
        for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
            uid = reg_entry.unique_id
            if uid.startswith(prefix) and uid.endswith(suffix):
                if uid[len(prefix) : -len(suffix)] not in keep:
                    registry.async_remove(reg_entry.entity_id)

    _add_new_subjects()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_subjects))


class LibrusSensorBase(
    SkipUnchangedUpdates, CoordinatorEntity[LibrusDataUpdateCoordinator], SensorEntity
):
    """Common bits for every Librus Synergia sensor.

    Lists and per-item breakdowns in attributes are kept out of the recorder
    (`_unrecorded_attributes` on each sensor): they change with every new
    record, and storing a copy each time grows the database for no use -
    history graphs only need the state. Templates and cards still read them
    from the live state."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry, key: str
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = librus_device_info(entry)
        self._entry = entry
        self._librus_memo: dict[str, tuple[object, Hashable, Any]] = {}

    def _cached(self, name: str, key: Hashable, compute: Callable[[], _T]) -> _T:
        """`compute()` once per coordinator data object (and `key`, e.g.
        today's date): Home Assistant reads the state, the attributes and
        sometimes the icon separately on every write, and they often need
        the same figure. Only for values that depend on nothing but the
        data and `key` - the coordinator builds a new data object on every
        refresh, it never edits one in place."""
        data = self.coordinator.data
        held = self._librus_memo.get(name)
        if held is not None and held[0] is data and held[1] == key:
            return held[2]  # type: ignore[no-any-return]
        value = compute()
        self._librus_memo[name] = (data, key, value)
        return value

    @property
    def _weighted(self) -> bool:
        """Whether average sensors report the weighted average as their
        state (the default) or the plain arithmetic one - the options
        flow's average mode."""
        mode = self._entry.options.get(CONF_AVERAGE_MODE, DEFAULT_AVERAGE_MODE)
        return mode != AVERAGE_MODE_ARITHMETIC

    @property
    def _grading(self) -> GradingSystemData | None:
        """The school's grade scale ("+"/"-" values, whether 0 counts)."""
        return self.coordinator.data.grading_system if self.coordinator.data else None


class LibrusOverallAverageSensor(LibrusSensorBase):
    """Average across every subject - weighted unless the options flow's
    average mode says arithmetic."""

    _attr_translation_key = "overall_average"
    _attr_suggested_display_precision = 2
    _unrecorded_attributes = frozenset({"semester_summary"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "overall_average")

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return _calculate_average(
            self.coordinator.data.grades,
            self.coordinator.data.grade_categories,
            weighted=self._weighted, grading=self._grading,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        grades = self.coordinator.data.grades
        cats = self.coordinator.data.grade_categories
        weighted = self._weighted
        return {
            # Both figures regardless of which one the state shows; the
            # per-semester ones follow the selected mode, like the state.
            "average_mode": AVERAGE_MODE_WEIGHTED if weighted else AVERAGE_MODE_ARITHMETIC,
            "average_weighted": _calculate_average(grades, cats, grading=self._grading),
            "average_arithmetic": _calculate_average(grades, cats, weighted=False,
                grading=self._grading),
            "average_semester_1": _calculate_average(grades, cats, semester=1, weighted=weighted,
                grading=self._grading),
            "average_semester_2": _calculate_average(grades, cats, semester=2, weighted=weighted,
                grading=self._grading),
            # Both semesters in numbers, for the Semester in numbers card.
            "semester_summary": self._semester_summary(weighted),
            # The daily average since the first grade in long-term statistics
            # (average_history.py) - the Grade trend card charts it; the state
            # history only goes back as far as the recorder keeps it.
            "statistic_id": statistic_id_prefix(self._entry.entry_id),
        }

    def _semester_summary(self, weighted: bool) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None:
            return None
        today = dt_util.now().date()
        achievements = self.coordinator.achievements
        return self._cached(
            "semester_summary",
            (today, weighted, tuple((a["key"], a["date"]) for a in achievements)),
            lambda: semester_summary(
                data,
                today,
                weighted=weighted,
                grading=data.grading_system,
                achievements=achievements,
            ),
        )


def _subject_averages(
    data: LibrusData, weighted: bool, owner: Hashable | None = None
) -> dict[Any, dict[str, float | None]]:
    """Every subject's averages - the state's (in the selected mode), both
    modes, and per semester - worked out once per data object for all
    subject sensors together, from each subject's own grades. Each sensor
    used to compute five averages per write, every one of them over every
    grade of every subject."""

    def compute() -> dict[Any, dict[str, float | None]]:
        categories = data.grade_categories
        grading = data.grading_system
        out: dict[Any, dict[str, float | None]] = {}
        for subject_id, grades in _grades_by_subject(data, owner).items():
            out[subject_id] = {
                "average_weighted": _calculate_average(grades, categories, grading=grading),
                "average_arithmetic": _calculate_average(
                    grades, categories, weighted=False, grading=grading
                ),
                "average_semester_1": _calculate_average(
                    grades, categories, semester=1, weighted=weighted, grading=grading
                ),
                "average_semester_2": _calculate_average(
                    grades, categories, semester=2, weighted=weighted, grading=grading
                ),
            }
        return out

    return _SUBJECT_AVERAGES.get(data, ("subject_averages", weighted), compute, owner=owner)


def _summary_grade(grades: list[GradeData], flag: str) -> str | None:
    """The value of a subject's grade with `flag` set (the newest one, if
    Librus lists several)."""
    flagged = [g for g in grades if getattr(g, flag)]
    if not flagged:
        return None
    return max(flagged, key=lambda g: g.add_date or "").value


class LibrusSubjectAverageSensor(LibrusSensorBase):
    """Average for a single subject (same mode as the overall one),
    discovered dynamically."""

    _attr_translation_key = "subject_average"
    _unrecorded_attributes = frozenset(
        {"grades", "latest_grade_comments", "point_grades", "text_grades"}
    )
    _attr_suggested_display_precision = 2

    def __init__(
        self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry, subject_id: int
    ) -> None:
        super().__init__(coordinator, entry, f"subject_{subject_id}_average")
        self._subject_id = subject_id

    @property
    def _subject_name(self) -> str:
        if self.coordinator.data is None:
            return str(self._subject_id)
        return self.coordinator.data.subjects.get(self._subject_id, str(self._subject_id))

    @property
    def translation_placeholders(self) -> dict[str, str]:
        return {"subject": self._subject_name}

    def _own_grades(self) -> list[GradeData]:
        """This subject's grades only."""
        assert self.coordinator.data is not None
        by_subject = _grades_by_subject(self.coordinator.data, self.coordinator.memo_owner)
        return by_subject.get(self._subject_id, [])

    def _averages(self) -> dict[str, float | None]:
        assert self.coordinator.data is not None
        return _subject_averages(
            self.coordinator.data, self._weighted, self.coordinator.memo_owner
        ).get(self._subject_id, {})

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data is None:
            return None
        averages = self._averages()
        return averages.get("average_weighted" if self._weighted else "average_arithmetic")

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        data = self.coordinator.data
        owner = self.coordinator.memo_owner
        grades = self._own_grades()
        latest = _latest_grade(grades, subject_id=self._subject_id)
        subject_grades = [
            g
            for g in grades
            if not g.is_semester_proposition
            and not g.is_final_proposition
            and not g.is_semester
            and not g.is_final
        ]
        categories = data.grade_categories
        # Over ALL grades: a correction points at the grade it improves by id.
        improves, improved = _grade_improvements(data, owner)
        # Full per-grade list for this one subject - lets a dashboard card
        # show the actual grade log, not just the computed average. Sorted
        # newest-first; date is a plain "YYYY-MM-DD"-prefixed string from
        # Librus so lexicographic sort matches chronological order.
        grade_log = [
            {
                "value": g.value,
                "category": categories[g.category_id].name if g.category_id in categories else None,
                # From the grade's category: Librus's "Licz do śr." - False
                # for a grade that doesn't count towards the average.
                "weight": categories[g.category_id].weight if g.category_id in categories else None,
                "counts_to_average": (
                    categories[g.category_id].count_to_average
                    if g.category_id in categories
                    else None
                ),
                "date": g.add_date,
                # Librus's own semester for the grade (see _point_grade_log).
                "semester": g.semester,
                "comments": g.comments,
                "teacher": data.teachers.get(g.teacher_id) if g.teacher_id is not None else None,
                # Corrections: `improves` is the earlier grade's value on a
                # correction, `improved` marks the earlier grade itself.
                "improves": improves.get(g.id),
                "improved": g.id in improved,
                # Edited in Librus after it was given (issue #28).
                **_edit_attrs(self.coordinator.grade_edit, "grades", g.id),
            }
            for g in sorted(subject_grades, key=lambda g: g.add_date or "", reverse=True)
        ]
        return {
            ATTR_SUBJECT_ID: self._subject_id,
            # A clean, language-independent name for dashboard cards to key
            # off - the friendly_name is built from a per-language
            # translation string ("{subject} average" vs "Średnia -
            # {subject}"), which is fragile to parse back apart in JS.
            "subject": self._subject_name,
            # The name from Librus, also when Subject names under Configure
            # renamed it ("Matematyka" for "Maths") - for cards that know
            # subjects by their Polish names (the Hero card's groups).
            "subject_librus": self.coordinator.original_subjects.get(
                self._subject_id, self._subject_name
            ),
            "latest_grade": latest.value if latest else None,
            "latest_grade_date": latest.add_date if latest else None,
            "latest_grade_comments": latest.comments if latest else [],
            "grade_count": len(subject_grades),
            "grades": grade_log,
            # The teacher's propositions and the real grades once posted.
            # `final_grade` used to hold the PROPOSED year-end grade; it is
            # the real one now, and the proposition is `proposed_final_grade`.
            "proposed_semester_grade": _summary_grade(grades, "is_semester_proposition"),
            "semester_grade": _summary_grade(grades, "is_semester"),
            "proposed_final_grade": _summary_grade(grades, "is_final_proposition"),
            "final_grade": _summary_grade(grades, "is_final"),
            **self._averages(),
            **self._forecast_attrs(),
            **_point_grade_attrs(data, self._subject_id, owner, self.coordinator.grade_edit),
            **_text_grade_attrs(data, self._subject_id, owner, self.coordinator.grade_edit),
        }

    def _forecast_attrs(self) -> dict[str, Any]:
        attrs = self._forecast_values()
        # The scale this subject's point grades are judged on (its own, or
        # the general one) - cards map single point grades with it.
        scales = self.coordinator.point_grade_thresholds
        data = self.coordinator.data
        has_points = data is not None and any(
            g.subject_id == self._subject_id for g in data.point_grades
        )
        if scales and (values := scales.for_subject(self._subject_id)) and has_points:
            attrs["point_thresholds"] = list(values)
        if self.coordinator.config_entry is not None and not has_points:
            # The daily 1-6 average series (see the overall sensor's).
            attrs["statistic_id"] = subject_statistic_id(
                self.coordinator.config_entry.entry_id, self._subject_id
            )
        if has_points and self.coordinator.config_entry is not None:
            # The daily percentage series in long-term statistics (see
            # average_history.py) - the Grade trend card charts it.
            attrs["points_statistic_id"] = points_statistic_id(
                self.coordinator.config_entry.entry_id, self._subject_id
            )
        return attrs

    def _forecast_values(self) -> dict[str, Any]:
        forecast = next(
            (
                f
                for f in subject_forecasts(
                    self.coordinator.data,
                    dt_util.now().date(),
                    self.coordinator.grade_thresholds,
                    weighted=self._weighted,
                    owner=self.coordinator.memo_owner,
                    point_thresholds=self.coordinator.point_grade_thresholds,
                )
                if f.subject_id == self._subject_id
            ),
            None,
        )
        if forecast is None:
            return {"predicted_grade": None}
        return {
            # The average and weight total the forecast is computed on
            # (this semester, or the whole year in semester 2).
            "forecast_average": forecast.average,
            "forecast_weight": forecast.weight_total,
            "predicted_grade": forecast.predicted,
            "next_grade_at": forecast.next_grade_at,
            "sixes_to_next_grade": forecast.sixes_to_next,
            "ones_to_drop_grade": forecast.ones_to_drop,
            "forecast_declining": forecast.declining,
            # Point-graded subject: the weighted points on the forecast's
            # basis (this semester or the year), for the exact percentage.
            **(
                {
                    "forecast_points_earned": forecast.points_earned,
                    "forecast_points_possible": forecast.points_possible,
                }
                if forecast.percentage is not None
                else {}
            ),
        }


class LibrusGradeForecastSensor(LibrusSensorBase):
    """The report card the averages point to: state = the mean of every
    subject's forecast grade, attributes = the forecast per subject (worst
    first), subjects at risk of a 1 and subjects whose forecast fell by a
    grade in the last two weeks. See forecast.py."""

    _attr_translation_key = "grade_forecast"
    _unrecorded_attributes = frozenset({"subjects"})
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "grade_forecast")

    def _forecasts(self) -> list[SubjectForecast]:
        return subject_forecasts(
            self.coordinator.data,
            dt_util.now().date(),
            self.coordinator.grade_thresholds,
            weighted=self._weighted,
            owner=self.coordinator.memo_owner,
            point_thresholds=self.coordinator.point_grade_thresholds,
        )

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return report_average(self._forecasts())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None:
            return None
        forecasts = self._forecasts()
        average = report_average(forecasts)
        basis, _semester = forecast_basis(data, dt_util.now().date())
        return {
            "basis": basis,
            "thresholds": list(self.coordinator.grade_thresholds),
            # Percentages for a 2..6 in point-graded subjects - None when not
            # set (those subjects are then left out) - and the per-subject
            # scales, by subject name, plus entries that matched no subject
            # or had unusable numbers.
            "point_thresholds": (
                list(points.default)
                if (points := self.coordinator.point_grade_thresholds) and points.default
                else None
            ),
            "point_thresholds_by_subject": {
                data.subjects.get(subject_id, str(subject_id)): list(values)
                for subject_id, values in (points.by_subject if points else ())
            },
            "point_thresholds_unmatched": self.coordinator.point_grade_thresholds_unmatched,
            # Only the average part of "świadectwo z wyróżnieniem" - the
            # behaviour grade must be at least very good as well.
            "honours_average": average is not None and average >= HONOURS_AVERAGE,
            "at_risk": [f.subject for f in forecasts if f.at_risk],
            "declining": [f.subject for f in forecasts if f.declining],
            "subjects": [f.as_dict() for f in forecasts],
        }



class LibrusProposedGradesSensor(LibrusSensorBase):
    """The teachers' proposed semester / year-end grades next to the
    forecast: state = how many subjects have a proposal (0 most of the
    year), attributes = each proposal with the forecast grade and whether it
    is lower, the same or higher, the subjects still without one, and the
    mean of the proposals. Semester proposals during semester 1, year-end
    ones after it. See proposals.py."""

    _attr_translation_key = "proposed_grades"
    _unrecorded_attributes = frozenset(
        {
            "subjects",
            "without_proposal",
            "lower_than_forecast",
            "higher_than_forecast",
            "close_to_next_grade",
        }
    )

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "proposed_grades")

    def _summary(self) -> dict[str, Any]:
        data = self.coordinator.data
        today = dt_util.now().date()
        weighted = self._weighted
        thresholds = self.coordinator.grade_thresholds
        points = self.coordinator.point_grade_thresholds

        def compute() -> dict[str, Any]:
            forecasts = subject_forecasts(
                data,
                today,
                thresholds,
                weighted=weighted,
                owner=self.coordinator.memo_owner,
                point_thresholds=points,
            )
            return proposals_summary(data, today, forecasts)

        return self._cached("proposals", (today, weighted, thresholds, points), compute)

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return int(self._summary()["count"])

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return {k: v for k, v in self._summary().items() if k != "count"}

def _attendance_type(data: LibrusData, type_id: int | str | None) -> AttendanceTypeData | None:
    # type_id can now be a str (see AttendanceData.type_id) - `.get()` on
    # the int-keyed `attendance_types` dict just misses (None) for one,
    # same as any other genuinely-unknown type id.
    return data.attendance_types.get(type_id) if type_id is not None else None


# Whether a non-presence type is an EXCUSED absence lives on the model now
# (`AttendanceTypeData.is_excused_absence`) - Librus has no separate API
# flag for it, so it's a best-effort match on "uspr." in the type name.
# Found live: a parent excused a real absence and it kept showing
# identically to an unexcused one in every summary/tile view, with no way
# to tell "already resolved" from "still needs attention".




# Same three-way status used by the companion cards' own attendanceStatus()
# (good=present, warn=excused absence, bad=unexcused absence) - computed
# once here so a per-day heatmap card doesn't need to re-derive it from
# raw type names itself.
_STATUS_RANK = {"good": 0, "warn": 1, "bad": 2}


def _record_status(attendance_type: AttendanceTypeData | None) -> str:
    if attendance_type is None:
        return "good"  # unknown type - no evidence to flag it as concerning
    if attendance_type.is_presence_kind:
        return "good"
    return "warn" if attendance_type.is_excused_absence else "bad"


def _attendance_summary(data: LibrusData, owner: Hashable | None = None) -> dict[str, Any]:
    """Everything the attendance sensors show, from one pass over the
    records, once per data object (see `_compute_attendance`)."""
    return _ATTENDANCE.get(data, None, lambda: _compute_attendance(data), owner=owner)


def _compute_attendance(data: LibrusData) -> dict[str, Any]:
    """One pass over every attendance record: the per-type breakdown, real
    absences (excused or not), statuses per day, per semester, weekday and
    subject, and every subject's own attendance. Four sensors each walked
    every record several times per write before."""
    breakdown: dict[str, int] = {}
    presence_by_type: dict[str, bool] = {}
    absence_dates: list[str] = []
    unexcused_dates: set[str] = set()
    excused = unexcused = presence_records = late = 0
    by_date: dict[str, str] = {}
    by_semester: dict[str, dict[str, Any]] = {}
    by_weekday: dict[str, dict[str, int]] = {}
    by_subject: dict[str, dict[str, int]] = {}
    subject_attendance: dict[str, dict[str, Any]] = {}
    marks: list[dict[str, Any]] = []
    for a in data.attendances:
        t = _attendance_type(data, a.type_id)
        name = t.name if t is not None else str(a.type_id)
        breakdown[name] = breakdown.get(name, 0) + 1
        if t is not None:
            presence_by_type[name] = t.is_presence_kind
            if t.is_presence_kind:
                presence_records += 1
                if is_late_type_name(t.name):
                    late += 1
            else:
                if a.date:
                    absence_dates.append(a.date)
                if t.is_excused_absence:
                    excused += 1
                else:
                    unexcused += 1
                    if a.date:
                        unexcused_dates.add(a.date)
        # One status per calendar DATE (not per record - a single day can
        # carry several period-level records), for a "year at a glance"
        # heatmap card. A day with multiple records takes its WORST status
        # (bad > warn > good) - one unexcused-absence period that day is
        # what a parent needs to see, even if the other periods were
        # present.
        if a.date:
            status = _record_status(t)
            existing = by_date.get(a.date)
            if existing is None or _STATUS_RANK[status] > _STATUS_RANK[existing]:
                by_date[a.date] = status
        if a.semester is not None:
            bucket = by_semester.setdefault(
                str(a.semester), {"total": 0, "present": 0, "late": 0}
            )
            bucket["total"] += 1
            if t is not None and t.is_presence_kind:
                bucket["present"] += 1
                if is_late_type_name(t.name):
                    bucket["late"] += 1
        if t is None:
            continue
        # The excused/unexcused/late split, by weekday and by subject (see
        # the Attendance sensor's attribute comments below).
        if t.is_presence_kind:
            split = "late" if is_late_type_name(t.name) else None
        else:
            split = "excused" if t.is_excused_absence else "unexcused"
        if split and a.date:
            try:
                weekday = date.fromisoformat(a.date).isoweekday()
            except ValueError:
                weekday = None
            if weekday is not None:
                day_bucket = by_weekday.setdefault(
                    str(weekday), {"excused": 0, "unexcused": 0, "late": 0}
                )
                day_bucket[split] += 1
        subject_id = data.lesson_subjects.get(a.lesson_id) if a.lesson_id is not None else None
        subject_name = data.subjects.get(subject_id) if subject_id is not None else None
        if split and a.date:
            marks.append(
                {
                    "date": a.date,
                    "lesson_no": a.lesson_no,
                    "subject": subject_name,
                    "kind": split,
                    "type": t.name,
                }
            )
        if not subject_name:
            continue
        if split:
            subject_bucket = by_subject.setdefault(
                subject_name, {"excused": 0, "unexcused": 0, "late": 0}
            )
            subject_bucket[split] += 1
        attended = subject_attendance.setdefault(subject_name, {"total": 0, "present": 0})
        attended["total"] += 1
        if t.is_presence_kind:
            attended["present"] += 1
    for bucket in by_semester.values():
        bucket["percentage"] = (
            round(100 * bucket["present"] / bucket["total"], 1) if bucket["total"] else None
        )
    for bucket in subject_attendance.values():
        bucket["absent"] = bucket["total"] - bucket["present"]
        bucket["percentage"] = round(100 * bucket["present"] / bucket["total"], 1)
    total = len(data.attendances)
    marks.sort(key=lambda m: (m["date"], m["lesson_no"] or 0), reverse=True)
    return {
        "recent_marks": marks[:_RECENT_ABSENCES],
        "breakdown": breakdown,
        "presence_by_type": presence_by_type,
        "absence_dates": absence_dates,
        "unexcused_dates": unexcused_dates,
        "excused": excused,
        "unexcused": unexcused,
        "late": late,
        "total_records": total,
        "percentage": round(100 * presence_records / total, 1) if total else None,
        "by_date": by_date,
        "by_semester": by_semester,
        "by_weekday": by_weekday,
        "by_subject": by_subject,
        "subject_attendance": dict(
            sorted(subject_attendance.items(), key=lambda kv: (kv[1]["percentage"], kv[0]))
        ),
    }


def _late_this_semester(data: LibrusData, summary: dict[str, Any]) -> int | None:
    semester = current_semester(data, dt_util.now().date())
    if semester is None:
        return None
    return summary["by_semester"].get(str(semester), {}).get("late", 0)


# Absences and late arrivals listed in the Attendance sensor's `recent`.
_RECENT_ABSENCES = 30


class LibrusAttendanceSensor(LibrusSensorBase):
    """Count of real absences - excludes "present"/"late"/"excused" marks.

    CONFIRMED live: the overwhelming majority of attendance records are
    ordinary "Obecność" (present) marks (`IsPresenceKind: true`), so a raw
    total-record count mostly just tracks how many lessons happened, not
    anything a parent cares about. This counts only types the school itself
    classifies as NOT a presence kind (real absences, excused or not); the
    full breakdown (including presence marks) is still in attributes.
    """

    _attr_translation_key = "attendance"
    _unrecorded_attributes = frozenset(
        {
            "breakdown",
            "presence_by_type",
            "by_date",
            "by_semester",
            "by_weekday",
            "by_subject",
            "recent",
        }
    )
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "attendance")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        summary = _attendance_summary(self.coordinator.data, self.coordinator.memo_owner)
        return summary["excused"] + summary["unexcused"]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        summary = _attendance_summary(self.coordinator.data, self.coordinator.memo_owner)
        absence_dates = summary["absence_dates"]
        return {
            "breakdown": summary["breakdown"],
            # Whether each breakdown NAME counts as a presence, per the
            # school's own AttendanceTypes[].IsPresenceKind - not every
            # "sounds like an absence" name actually is one (e.g.
            # "Spóźnienie"/late and "Zwolnienie"/excused-release both count
            # as present) and, in the other direction, "Nieobecność"
            # contains "obecność" as a literal substring, so a consumer
            # guessing from the name text alone (a real bug found live in
            # the companion cards) gets it wrong.
            "presence_by_type": summary["presence_by_type"],
            "total_records": summary["total_records"],
            # Most recent real-absence date, for a "days since last absence"
            # streak card - date strings are "YYYY-MM-DD"-prefixed so a
            # plain max() over them matches chronological order.
            "last_absence_date": max(absence_dates) if absence_dates else None,
            # Computed here rather than relying on Librus's own UI showing
            # it (some schools disable theirs).
            "percentage": summary["percentage"],
            "by_semester": summary["by_semester"],
            # The state (both still count as "not present") split into
            # excused/unexcused - found live: an excused absence kept
            # showing identically to an unexcused one in every summary/tile
            # view. There's also a dedicated `sensor.*_unexcused_absences`.
            "excused_count": summary["excused"],
            "unexcused_count": summary["unexcused"],
            # Late arrivals ("Spóźnienie" - a presence kind, so not in the
            # state): this school year, and in the current semester (from
            # the class's first-semester end date; 0 before any record).
            "late_count": summary["late"],
            "late_this_semester": _late_this_semester(self.coordinator.data, summary),
            # One worst status per calendar date (good/warn/bad).
            "by_date": summary["by_date"],
            # Excused/unexcused/late RECORDS per ISO weekday (1=Monday..
            # 7=Sunday, string keys for JSON) - unlike by_date, a day with
            # two late periods counts twice.
            "by_weekday": summary["by_weekday"],
            # The same split per SUBJECT NAME ("which subject is missed most
            # often"). Attendances carry no Subject field of their own;
            # resolved via lesson_id -> Lessons' subject_id -> Subjects'
            # name (CONFIRMED live 2026-09-23). A record whose lesson_id
            # doesn't resolve is skipped rather than guessed at.
            "by_subject": summary["by_subject"],
            # The latest absences and late arrivals, newest first: date,
            # lesson number, subject (None when the lesson doesn't resolve),
            # `kind` (unexcused / excused / late) and the school's type name
            # - the companion Recent activity card lists them (issue #28).
            "recent": summary["recent_marks"],
        }


class LibrusUnexcusedAbsencesSensor(LibrusSensorBase):
    """Just the unexcused real-absence count, as its own entity - the one
    number a parent actually needs to act on (the Attendance sensor blends
    excused and unexcused into its state). Pairs with the
    `librus_synergia_new_absence` event. `recent_dates` in attributes
    lists the days still needing a justification; `awaiting_justification`
    leaves out the days a justification was already sent for (and not
    rejected), `justification_sent` lists those."""

    _attr_translation_key = "unexcused_absences"
    _unrecorded_attributes = frozenset(
        {"recent_dates", "awaiting_justification", "justification_sent"}
    )
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "unexcused_absences")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return _attendance_summary(self.coordinator.data, self.coordinator.memo_owner)["unexcused"]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        data = self.coordinator.data
        summary = _attendance_summary(data, self.coordinator.memo_owner)
        recent_dates = sorted(summary["unexcused_dates"], reverse=True)[:10]
        covered = justified_dates(data.justifications)
        return {
            "excused_count": summary["excused"],
            "recent_dates": recent_dates,
            "awaiting_justification": [d for d in recent_dates if d[:10] not in covered],
            "justification_sent": [d for d in recent_dates if d[:10] in covered],
        }


class LibrusJustificationsSensor(LibrusSensorBase):
    """Absence justifications the parent submitted: the state is how many
    are still waiting for the school's decision. `recent` lists them
    (newest first) with their status; `accepted`/`rejected`/`pending` are
    the counts. Pairs with `librus_synergia_justification_status`."""

    _attr_translation_key = "justifications"
    _unrecorded_attributes = frozenset({"recent"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "justifications")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return sum(1 for j in self.coordinator.data.justifications if j.is_pending)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        items = self.coordinator.data.justifications
        return {
            "accepted": sum(1 for j in items if j.is_accepted),
            "rejected": sum(1 for j in items if j.is_rejected),
            "pending": sum(1 for j in items if j.is_pending),
            "recent": [
                {
                    "id": j.id,
                    "status": j.status,
                    # The school's decision, from `status` (whose raw
                    # values differ between Librus versions).
                    "decision": "accepted"
                    if j.is_accepted
                    else "rejected"
                    if j.is_rejected
                    else "pending",
                    "posted": j.posted,
                    "date_from": j.date_from,
                    "date_to": j.date_to,
                    "lessons": [{"date": day, "lesson_no": number} for day, number in j.lessons],
                    "justified_absences": j.justified_absences,
                    "message": j.message[:300],
                    "teachers": j.teachers,
                    "has_attachment": j.has_attachment,
                }
                for j in items[:10]
            ],
        }


# Below this share of attended lessons a student can be left unclassified
# ("nieklasyfikowany") in a subject - absences over half of the lessons.
_SUBJECT_ATTENDANCE_RISK_PERCENTAGE = 50.0

# A subject needs at least this many attendance records to count toward the
# state/`subject`/`at_risk`. CONFIRMED live (2026-10-03): some teachers
# don't take attendance in Librus at all - a subject taught twice a week
# had 2 records after a month, both absences, which made it "0%" and
# pinned the sensor there. Still listed in `subjects` either way.
_SUBJECT_ATTENDANCE_MIN_RECORDS = 5


def _subject_attendance(
    data: LibrusData, owner: Hashable | None = None
) -> dict[str, dict[str, Any]]:
    """subject name -> {total, present, absent, percentage}, lowest
    percentage first. Same lesson_id -> Lessons -> Subjects resolution as
    the Attendance sensor's `by_subject` (unresolvable records skipped), but
    counting EVERY record, presence marks included, so there's a
    denominator. Excused and unexcused absences both count as absent."""
    return _attendance_summary(data, owner)["subject_attendance"]


class LibrusSubjectAttendanceSensor(LibrusSensorBase):
    """Attendance percentage of the subject with the LOWEST one - the
    figure that matters for the 50% "nieklasyfikowany" rule. `subjects` in
    attributes has every subject's own percentage, `at_risk` the ones
    already under 50%. Only subjects with at least
    `_SUBJECT_ATTENDANCE_MIN_RECORDS` records count for the state,
    `subject` and `at_risk`."""

    _attr_translation_key = "subject_attendance"
    _unrecorded_attributes = frozenset({"subjects", "absence_budget"})
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "subject_attendance")

    @staticmethod
    def _counted(subjects: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return {
            name: bucket
            for name, bucket in subjects.items()
            if bucket["total"] >= _SUBJECT_ATTENDANCE_MIN_RECORDS
        }

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data is None:
            return None
        counted = self._counted(
            _subject_attendance(self.coordinator.data, self.coordinator.memo_owner)
        )
        return next(iter(counted.values()))["percentage"] if counted else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        subjects = _subject_attendance(self.coordinator.data, self.coordinator.memo_owner)
        counted = self._counted(subjects)
        budget = self._budget()
        # The headline leaves out subjects with too few records this
        # semester, like the state does (a teacher who doesn't take
        # attendance would make it look alarming).
        tightest = (
            next(
                (b for b in budget.subjects if b.held >= MIN_HELD),
                None,
            )
            if budget
            else None
        )
        return {
            "subject": next(iter(counted), None),
            "subjects": subjects,
            "at_risk": [
                name
                for name, bucket in counted.items()
                if bucket["percentage"] < _SUBJECT_ATTENDANCE_RISK_PERCENTAGE
            ],
            "min_records": _SUBJECT_ATTENDANCE_MIN_RECORDS,
            # How many more lessons can be missed this semester before more
            # than half are missed - an estimate, see absence_budget.py.
            "absence_budget": (
                {b.subject: b.as_dict() for b in budget.subjects} if budget else None
            ),
            "absence_budget_semester": budget.semester if budget else None,
            "absence_budget_until": budget.end.isoformat() if budget else None,
            "fewest_absences_left": tightest.left if tightest else None,
            "fewest_absences_left_subject": tightest.subject if tightest else None,
        }

    def _budget(self) -> AbsenceBudget | None:
        data = self.coordinator.data
        if data is None:
            return None
        today = dt_util.now().date()
        return self._cached("absence_budget", today, lambda: absence_budget(data, today))


class LibrusChildStatusSensor(RestoreEntity, LibrusSensorBase):
    """The student at a glance: `ok`, `attention` or `problem` - the worst
    level among the reasons in `reasons` (child_status.py has the rules).
    For a lamp, a dashboard badge or "tell me when something needs a
    parent". Which rules count is picked under Configure.

    Re-checked on every update, at midnight (date-based rules) and by a
    timer at the next moment the result can change on its own (a test
    entering or leaving the 24-hour window, a message turning two days
    unread). A move between levels fires `librus_synergia_child_status_
    changed` - also when it happened while Home Assistant was off (the last
    state is restored), never for the very first state."""

    _attr_translation_key = "child_status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(STATUS_LEVELS)
    _unrecorded_attributes = frozenset({"reasons"})
    _unsub_timer: CALLBACK_TYPE | None = None
    _last_level: str | None = None

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "child_status")

    def _rules(self) -> tuple[str, ...]:
        picked = self._entry.options.get(CONF_STATUS_RULES)
        if picked is None:
            return STATUS_RULES
        return tuple(r for r in STATUS_RULES if r in picked)

    def _side_state(self) -> Any:
        # The rules are a live option: switching one re-evaluates at once.
        return self._rules()

    def _inputs(self, data: LibrusData) -> StatusInputs:
        today = dt_util.now().date()
        forecasts = subject_forecasts(
            data,
            today,
            self.coordinator.grade_thresholds,
            weighted=self.coordinator.weighted_average,
            owner=self.coordinator.memo_owner,
            point_thresholds=self.coordinator.point_grade_thresholds,
        )
        attendance = LibrusSubjectAttendanceSensor._counted(
            _subject_attendance(data, self.coordinator.memo_owner)
        )
        summary = _attendance_summary(data, self.coordinator.memo_owner)
        covered = justified_dates(data.justifications)
        budget = self._cached("absence_budget", today, lambda: absence_budget(data, today))
        return StatusInputs(
            grade_risk=[f.subject for f in forecasts if f.at_risk],
            attendance_at_risk=[
                name
                for name, bucket in attendance.items()
                if bucket["percentage"] < _SUBJECT_ATTENDANCE_RISK_PERCENTAGE
            ],
            awaiting_justification=[
                d for d in summary["unexcused_dates"] if d[:10] not in covered
            ],
            absences_left=(
                {b.subject: b.left for b in budget.subjects if b.held >= MIN_HELD}
                if budget
                else {}
            ),
            exams=[
                (
                    moment,
                    data.subjects.get(item.subject_id) if item.subject_id is not None else None,
                    exam_kind(data, item),
                )
                for moment, item in exam_moments(data, self.coordinator.memo_owner)
            ],
        )

    def _result(self) -> StatusResult | None:
        data = self.coordinator.data
        if data is None:
            return None
        # State, attributes and the event read it within one write - worked
        # out once per second.
        now = dt_util.now().replace(microsecond=0)
        rules = self._rules()
        return self._cached(
            "child_status",
            (now, rules),
            lambda: evaluate_status(data, now, self._inputs(data), rules),
        )

    @property
    def native_value(self) -> str | None:
        result = self._result()
        return result.level if result else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        result = self._result()
        if result is None:
            return None
        language = self.hass.config.language if self.hass else None
        return {
            "problems": result.problems,
            "attentions": result.attentions,
            "reasons": [r.as_dict(language) for r in result.reasons],
            "rules": list(self._rules()),
        }

    async def async_added_to_hass(self) -> None:
        last = await self.async_get_last_state()
        if last is not None and last.state in STATUS_LEVELS:
            self._last_level = last.state
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_timer)

    @callback
    def _cancel_timer(self) -> None:
        if self._unsub_timer is not None:
            self._unsub_timer()
            self._unsub_timer = None

    @callback
    def async_write_ha_state(self) -> None:
        result = self._result()
        self._arm_timer(result)
        super().async_write_ha_state()
        if result is None:
            return
        previous, self._last_level = self._last_level, result.level
        if previous is None or previous == result.level:
            return
        data = self.coordinator.data
        language = self.hass.config.language if self.hass else None
        self.coordinator.async_fire_event(
            EVENT_CHILD_STATUS_CHANGED,
            {
                "entry_id": self._entry.entry_id,
                "student": data.me.display_name if data else None,
                "from": previous,
                "to": result.level,
                "problems": result.problems,
                "attentions": result.attentions,
                "reasons": [r.as_dict(language) for r in result.reasons],
            },
        )

    @callback
    def _arm_timer(self, result: StatusResult | None) -> None:
        self._cancel_timer()
        if self.hass is None or result is None or result.next_change is None:
            return
        self._unsub_timer = async_track_point_in_time(
            self.hass, self._async_timer, result.next_change + timedelta(seconds=1)
        )

    @callback
    def _async_timer(self, _now: datetime) -> None:
        self._unsub_timer = None
        self.async_write_ha_state()


# ----------------------------------------------------------------------
# Gamification - "passy" (streaks) and a cosmetic rank derived from data
# already fetched every cycle. Deliberately NOT an invented points/scoring
# system (see coordinator.py's own note on this) - every number here is a
# plain, honest count or day-tally a student/parent can verify by hand.
# ----------------------------------------------------------------------


class LibrusAttendanceStreakSensor(LibrusSensorBase):
    """Days since the last real absence - "passa obecności". Falls back to
    days since the school year started for a student with a perfect
    record so far, rather than showing `unknown`."""

    _attr_translation_key = "attendance_streak"
    _attr_native_unit_of_measurement = UnitOfTime.DAYS

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "attendance_streak")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        data = self.coordinator.data
        # Same as coordinator.days_since_last_absence, from the shared
        # one-pass attendance summary.
        return _days_since(
            _attendance_summary(data, self.coordinator.memo_owner)["absence_dates"],
            data.school_class,
            dt_util.now().date(),
        )


class LibrusBehaviourStreakSensor(LibrusSensorBase):
    """Days since the last negative behaviour note - "passa dobrego
    zachowania". Same start-of-school-year fallback as the attendance
    streak above."""

    _attr_translation_key = "behaviour_streak"
    _attr_native_unit_of_measurement = UnitOfTime.DAYS

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "behaviour_streak")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        data = self.coordinator.data
        return days_since_last_negative_note(data.notes, data.school_class, dt_util.now().date())


class LibrusGoodGradeStreakSensor(LibrusSensorBase):
    """Consecutive most-recent numeric grades of 4 ("dobry") or better -
    "passa dobrych ocen", point grades included once their subject has a
    scale (`point_grade_thresholds`). A non-numeric mark (bz/np/...) doesn't
    break the streak, only an actual low grade does - see
    `coordinator.good_grade_streak`'s own docstring for why."""

    _attr_translation_key = "good_grade_streak"

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "good_grade_streak")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        data = self.coordinator.data
        return good_grade_streak(
            data.grades,
            data.grading_system,
            data.point_grades,
            self.coordinator.point_grade_thresholds,
        )


# Tiers for LibrusRankSensor, ordered highest-first so the first threshold
# an average clears wins. Purely cosmetic and entirely this integration's
# own invention (Librus has no rank/tier concept) - a bit of extra polish
# on top of the Overall average sensor's own raw number. `SensorDeviceClass
# .ENUM` + these internal (untranslated) keys, with the actual display text
# coming from `entity.sensor.rank.state.<key>` in strings.json/en/pl, is
# the idiomatic HA way to get a properly localized state value here. Each
# tier's icon is in icons.json.
_RANK_TIERS: list[tuple[float, str]] = [
    (5.0, "diamond"),
    (4.0, "gold"),
    (3.0, "silver"),
    (0.0, "bronze"),
]


def _rank_for_average(average: float | None) -> str | None:
    if average is None:
        return None
    for threshold, key in _RANK_TIERS:
        if average >= threshold:
            return key
    return None  # unreachable - the last tier's threshold is 0.0


class LibrusRankSensor(LibrusSensorBase):
    """A cosmetic Bronze/Silver/Gold/Diamond tier derived from the Overall
    average sensor's own state - turns a raw number into
    something a bit more game-like on a dashboard. No extra API calls.
    Point-graded subjects count too once they have a scale
    (`point_grade_thresholds`): each at its forecast grade, weighing as much
    as a typical 1-6 subject - the same average the Hero card shows."""

    _attr_translation_key = "rank"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [key for _, key in _RANK_TIERS]
    _unrecorded_attributes = frozenset({"achievements", "badges"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "rank")

    def _side_state(self) -> Any:
        # Badges are worked out by the coordinator each cycle (new list,
        # compared by value) and achievements are kept across restarts.
        return (list(self.coordinator.badges), self.coordinator.achievements)

    def _average(self) -> float | None:
        data = self.coordinator.data
        if data is None:
            return None
        # Read by the state and the attributes on every write.
        weighted = self._weighted
        scales = self.coordinator.point_grade_thresholds
        today = dt_util.now().date()

        def compute() -> float | None:
            overall = _calculate_average(
                data.grades, data.grade_categories, weighted=weighted, grading=data.grading_system
            )
            if not scales:
                return overall
            forecasts = subject_forecasts(
                data,
                today,
                self.coordinator.grade_thresholds,
                weighted=weighted,
                owner=self.coordinator.memo_owner,
                point_thresholds=scales,
            )
            return overall_with_points(overall, data, forecasts)

        return self._cached("average", (weighted, scales, today), compute)

    @property
    def native_value(self) -> str | None:
        return _rank_for_average(self._average())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        # Earned achievements (key + title) ride along here - the companion
        # Achievements card reads them, also before there's an average.
        achievements = self.coordinator.achievements
        badges = _badges(self.coordinator)
        average = self._average()
        if average is None:
            return {"achievements": achievements, "badges": badges}
        # How far above the CURRENT tier's own threshold, and how much
        # more average is needed to reach the next one up - `None` once
        # already at Diamond, the top tier.
        next_threshold = next((t for t, _ in reversed(_RANK_TIERS) if t > average), None)
        return {
            "average": average,
            "points_to_next_tier": round(next_threshold - average, 2)
            if next_threshold is not None
            else None,
            "achievements": achievements,
            "badges": badges,
        }


def _badges(coordinator: LibrusDataUpdateCoordinator) -> list[dict[str, Any]]:
    """Every badge for the Achievements card: tiers, the date each earned
    key was earned (kept across restarts, never revoked) and the progress
    towards the next tier."""
    earned = {item["key"]: item["date"] for item in coordinator.achievements}
    return [
        {
            "key": badge.key,
            "title": badge.title,
            "icon": badge.icon,
            "tiers": list(badge.tiers) or None,
            "earned": [earned[key] for key in badge.keys() if key in earned],
            "value": badge.value,
            "target": badge.target,
            "unit": badge.unit,
        }
        for badge in coordinator.badges
    ]


def _student_number(
    coordinator: LibrusDataUpdateCoordinator,
) -> tuple[int | None, str | None]:
    """The class register number and where it came from: the number typed
    in Configure wins (`"options"`), otherwise the one read from Librus
    (`"librus"`: the student's record, informacja page as a fallback)."""
    entry = coordinator.config_entry
    raw = entry.options.get(CONF_STUDENT_NUMBER) if entry else None
    if raw is not None:
        return int(raw), "options"
    if coordinator.student_number_from_librus is not None:
        return coordinator.student_number_from_librus, "librus"
    return None, None


class LibrusLuckyNumberSensor(LibrusSensorBase):
    """The most recently published "szczęśliwy numerek" (lucky number).

    BUG FIX (2026-09-06, found live): the state was always presented as
    "today's" number (the card's own subtitle literally says so) without
    ever checking Librus's own `LuckyNumberDay` field against today's real
    date - CONFIRMED live (user cross-checked against the real Librus app)
    that Librus can publish the NEXT school day's number a day ahead (e.g.
    Monday's number visible already on Sunday), and this integration was
    showing that value as if it were for today regardless. The number
    itself is still the state (still the single most useful "latest known"
    value, matching what the raw sensor showed before), but `day`/
    `is_today` are now exposed so a card can label it honestly instead of
    hardcoding "today".
    """

    _attr_translation_key = "lucky_number"

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "lucky_number")

    def _side_state(self) -> Any:
        return _student_number(self.coordinator)

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None or self.coordinator.data.lucky_number is None:
            return None
        return self.coordinator.data.lucky_number.number

    @property
    def icon(self) -> str | None:
        """Party popper when the number is the student's own; otherwise
        None, so the icon comes from icons.json."""
        number = self.native_value
        if number is not None and _student_number(self.coordinator)[0] == number:
            return "mdi:party-popper"
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None or self.coordinator.data.lucky_number is None:
            return None
        day = self.coordinator.data.lucky_number.day
        student_number, source = _student_number(self.coordinator)
        is_yours = (
            student_number == self.coordinator.data.lucky_number.number
            if student_number is not None
            else None
        )
        return {
            "day": day,
            "is_today": day == dt_util.now().date().isoformat() if day else None,
            "student_number": student_number,
            "student_number_source": source,
            "is_yours": is_yours,
        }


# How many notices the Unread announcements sensor lists in `notices`.
_ANNOUNCEMENTS_LISTED = 15


class LibrusUnreadAnnouncementsSensor(LibrusSensorBase):
    """Count of school notices ("ogłoszenia") not yet marked read. `recent`
    lists the unread ones (id, subject, dates); `notices` is the whole board
    with the full text of each notice."""

    _attr_translation_key = "unread_announcements"
    _unrecorded_attributes = frozenset({"recent", "notices"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "unread_announcements")

    @property
    def available(self) -> bool:
        # `unavailable` while turned off in the options flow, rather than a
        # real-looking "0" - same precedent as the Unread messages sensor's
        # own `messages_available` gate.
        if not super().available:
            return False
        entry = self.coordinator.config_entry
        return entry is None or bool(
            entry.options.get(CONF_ANNOUNCEMENTS_ENABLED, DEFAULT_ANNOUNCEMENTS_ENABLED)
        )

    def _unread(self) -> list[Any]:
        if self.coordinator.data is None:
            return []
        return [n for n in self.coordinator.data.school_notices if not n.was_read]

    @property
    def native_value(self) -> int:
        return len(self._unread())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            # No `content` here: the same notices are in `notices` below
            # with their full text, and carrying it twice made this one of
            # the largest states in the integration (~20 KB). The companion
            # cards read the text from `notices`; `recent` only gives them
            # the unread subjects and dates.
            "recent": [
                {
                    "id": n.id,
                    "subject": n.subject,
                    "start_date": n.start_date,
                    "end_date": n.end_date,
                    "creation_date": n.creation_date,
                }
                for n in self._unread()[:10]
            ],
            # The whole notice board, read or not, newest first - Librus
            # marks a notice read once it's opened anywhere (the app, the
            # website), so a list of only unread ones is usually empty.
            "notices": [
                {
                    "id": n.id,
                    "subject": n.subject,
                    # Whole: Librus doesn't shorten this endpoint's text,
                    # and the cards expand a notice to read all of it.
                    "content": n.content,
                    "start_date": n.start_date,
                    "end_date": n.end_date,
                    "creation_date": n.creation_date,
                    "read": n.was_read,
                }
                for n in self._notices()[:_ANNOUNCEMENTS_LISTED]
            ],
        }

    def _notices(self) -> list[Any]:
        if self.coordinator.data is None:
            return []
        return sorted(
            self.coordinator.data.school_notices,
            key=lambda n: (n.start_date or n.creation_date or ""),
            reverse=True,
        )


class LibrusBehaviourNoticesSensor(LibrusSensorBase):
    """Count of behaviour notices ("uwagi"), with a short recent-items list."""

    _attr_translation_key = "behaviour_notices"
    _unrecorded_attributes = frozenset({"recent"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "behaviour_notices")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self.coordinator.data.notes)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        recent = sorted(
            (n for n in self.coordinator.data.notes if n.date),
            key=lambda n: n.date,
            reverse=True,
        )[:5]
        categories = self.coordinator.data.note_categories
        notes = self.coordinator.data.notes
        return {
            # `recent` lists only the last few; the counts cover them all, so a
            # card can tell praise from reprimands (the state counts both).
            "positive": sum(1 for n in notes if n.sentiment == "positive"),
            "negative": sum(1 for n in notes if n.sentiment == "negative"),
            "recent": [
                {
                    "date": n.date,
                    "sentiment": n.sentiment,
                    "category": categories.get(n.category_id) if n.category_id else None,
                    "text": n.text[:200],
                }
                for n in recent
            ]
        }


# Homework assignments listed in `recent`: due from this far back, at most this many.
_HOMEWORK_PAST_DAYS = timedelta(days=31)
_HOMEWORK_LISTED = 30


class LibrusHomeworkAssignmentsSensor(LibrusSensorBase):
    """Count of real homework assignments ("zadania domowe") - distinct
    from the Agenda calendar's general `HomeWorks` feed (tests/trips/etc.
    too). Fields confirmed live with real assignments (2026-09-17)."""

    _attr_translation_key = "homework_assignments"
    _unrecorded_attributes = frozenset({"recent"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "homework_assignments")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self.coordinator.data.homework_assignments)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        data = self.coordinator.data
        teachers = data.teachers
        by_teacher = teacher_subject_ids(data.timetable)
        # What's still to do first (soonest first), then what was due in the
        # last month (newest first) to fill the list. Sorting the whole
        # month by due date and cutting at the cap dropped tomorrow's
        # homework once a busy month had more past items than the cap.
        today = dt_util.now().date()
        today_iso = today.isoformat()
        since = (today - _HOMEWORK_PAST_DAYS).isoformat()
        dated = [a for a in data.homework_assignments if a.due_date]
        upcoming = sorted(
            (a for a in dated if a.due_date[:10] >= today_iso), key=lambda a: a.due_date
        )
        past = sorted(
            (a for a in dated if since <= a.due_date[:10] < today_iso),
            key=lambda a: a.due_date,
            reverse=True,
        )
        recent = [*upcoming, *past][:_HOMEWORK_LISTED]
        return {
            "recent": [
                {
                    "id": a.id,
                    "subject": (
                        data.subjects.get(subject_id)
                        if (subject_id := infer_subject_id(a.teacher_id, by_teacher)) is not None
                        else None
                    ),
                    "topic": a.topic,
                    "category": data.homework_assignment_categories.get(a.category_id)
                    if a.category_id is not None
                    else None,
                    # Long instructions (projects, lapbooks) are common -
                    # 200 chars cut real ones mid-sentence.
                    "text": a.text[:1000],
                    "due_date": a.due_date,
                    "date": a.date,
                    "teacher": teachers.get(a.teacher_id) if a.teacher_id else None,
                    # Files the teacher attached; the attachment view
                    # (attachment_view.py) downloads one by id.
                    "attachments": [
                        {"id": f.id, "filename": f.filename} for f in a.attachments
                    ],
                }
                for a in recent
            ]
        }


class LibrusBehaviourGradeSensor(LibrusSensorBase):
    """A formal "ocena zachowania" (behaviour grade) - distinct from the
    Behaviour notices sensor above ("uwagi", free-text remarks). State is
    the most recent grade in short form - "bdb" on the classic scale, or the
    points - with the full name ("bardzo dobre") in the `name` attribute.
    Found live (2026-10-05): a monthly "bdb" left this sensor blank, since
    the classic-scale grade only lives in `BehaviourGrade.Id`
    (`BehaviourGradeData.display`/`name`, librus-synergia 0.3.1)."""

    _attr_translation_key = "behaviour_grade"
    _unrecorded_attributes = frozenset({"recent", "comment", "history"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "behaviour_grade")

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        entry = self.coordinator.config_entry
        return entry is None or bool(
            entry.options.get(CONF_BEHAVIOUR_GRADES_ENABLED, DEFAULT_BEHAVIOUR_GRADES_ENABLED)
        )

    def _latest(self) -> BehaviourGradeData | None:
        if self.coordinator.data is None:
            return None
        graded = [g for g in self.coordinator.data.behaviour_grades if g.add_date]
        if not graded:
            return None
        return max(graded, key=lambda g: g.add_date)

    @property
    def native_value(self) -> str | None:
        latest = self._latest()
        return (latest.display or None) if latest else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        categories = self.coordinator.data.behaviour_grade_categories
        recent = sorted(
            (g for g in self.coordinator.data.behaviour_grades if g.add_date),
            key=lambda g: g.add_date,
            reverse=True,
        )[:5]
        latest = recent[0] if recent else None
        return {
            "name": latest.name if latest else None,
            "comment": latest.comments[0].strip() if latest and latest.comments else None,
            "recent": [
                {
                    "grade": g.display,
                    "name": g.name,
                    "short_name": g.short_name,
                    "value": g.value,
                    "category": categories.get(g.category_id) if g.category_id else None,
                    "date": g.add_date,
                    "text": g.text[:200],
                    "comments": [c.strip() for c in g.comments],
                }
                for g in recent
            ],
            # Every grade of the year, oldest first, with the month it is
            # for - the Behaviour grade card draws its month strip from this.
            "history": [
                {
                    "month": _behaviour_month(g),
                    "grade": g.display,
                    "name": g.name,
                    "value": g.value,
                    "category": categories.get(g.category_id) if g.category_id else None,
                    "semester": g.semester,
                    "date": g.add_date,
                }
                for g in sorted(
                    (g for g in self.coordinator.data.behaviour_grades if g.add_date),
                    key=lambda g: g.add_date or "",
                )[-24:]
            ],
        }


class LibrusDescriptiveGradesSensor(LibrusSensorBase):
    """Grades in skills-based subjects (`DescriptiveGrades`, e.g. music in
    grades 1-3). Shape CONFIRMED live 2026-10-09 (#13): the grade, the skill
    it is for, the teacher and their comments. `grades` holds all of them,
    `recent` the newest five."""

    _attr_translation_key = "descriptive_grades"
    _unrecorded_attributes = frozenset({"recent", "grades"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "descriptive_grades")

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        entry = self.coordinator.config_entry
        return entry is None or bool(
            entry.options.get(CONF_DESCRIPTIVE_GRADES_ENABLED, DEFAULT_DESCRIPTIVE_GRADES_ENABLED)
        )

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self.coordinator.data.descriptive_grades)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        data = self.coordinator.data
        grades = [
            {
                "subject": data.subjects.get(g.subject_id) if g.subject_id else None,
                "value": g.value,
                "skill": g.skill,
                "teacher": data.teachers.get(g.teacher_id if g.teacher_id is not None else g.teacher_lid),
                "comments": list(g.comments),
                # New descriptive grading (grade 1): what the grade confirms.
                "requirements": list(g.requirements),
                # The lesson's date, as on the other grade lists.
                "date": g.date or g.add_date,
                "semester": g.semester,
                "skill_id": g.skill_id,
                "category_id": g.category_id,
                **_edit_attrs(self.coordinator.grade_edit, "descriptive_grades", g.id),
            }
            for g in sorted(
                data.descriptive_grades, key=lambda g: g.date or g.add_date or "", reverse=True
            )
        ]
        return {"grades": grades, "recent": grades[:5]}


def _message_list_attr(
    messages: list[MessageData],
    receipts: dict[str, dict[str, Any]] | None = None,
    *,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Same shape used for every mailbox's `*_recent` attribute - `id` +
    `mailbox` together are what a card needs to pass to the `get_message`
    service to load a specific message's full content. `receiver` is set
    only for sent messages; with `receipts`, a recently sent one also says
    who has read it (`read_by`, `read_count`, `receivers_count`)."""
    receipts = receipts or {}
    return [
        {
            "id": m.id,
            "mailbox": m.mailbox,
            "sender": m.sender_name,
            "receiver": m.receiver_name,
            "topic": m.topic,
            "content": m.content[:200],
            "date": m.send_date,
            "unread": m.read_date is None,
            "has_attachment": m.has_attachment,
            **(
                {
                    "read_by": [r["name"] for r in receipts[m.id]["receivers"] if r["read"]],
                    "read_count": receipts[m.id]["read"],
                    "receivers_count": receipts[m.id]["total"],
                }
                if m.id in receipts
                else {}
            ),
        }
        for m in messages[:limit]
    ]


class LibrusUnreadMessagesSensor(LibrusSensorBase):
    """Unread count in the main Wiadomości inbox, with a preview list.

    Reading this sensor never marks anything read in real Librus - the
    coordinator only ever calls the message LIST/count endpoints, never a
    single-message detail endpoint (see LibrusApiClient's Wiadomości
    methods). `unavailable` if this Librus install doesn't have the messages
    module enabled at all (`messages_available=False`), rather than 0 -
    those are different situations and shouldn't look the same.
    """

    _attr_translation_key = "unread_messages"
    _unrecorded_attributes = frozenset(
        {
            "recent",
            "substitutions_recent",
            "alerts_recent",
            "justifications_recent",
            "outbox_recent",
            "archive_recent",
        }
    )

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "unread_messages")

    def _side_state(self) -> Any:
        # Both are updated in place by the coordinator - compared as copies.
        return (
            copy.deepcopy(self.coordinator.read_receipts),
            frozenset(self.coordinator.missing_mailboxes),
            self._sending_enabled(),
        )

    def _sending_enabled(self) -> bool:
        entry = self.coordinator.config_entry
        return bool(
            entry
            and entry.options.get(CONF_MESSAGE_SENDING_ENABLED, DEFAULT_MESSAGE_SENDING_ENABLED)
        )

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.coordinator.data is not None
            and self.coordinator.data.messages_available
        )

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.unread_message_count

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        data = self.coordinator.data
        # "Messages to fetch" under Configure - the lists hold that many.
        limit = self.coordinator.messages_limit
        return {
            "mailbox_breakdown": dict(data.unread_messages_by_mailbox),
            "recent": _message_list_attr(data.messages, limit=limit),
            # Full CONTENT (not just the count already in
            # mailbox_breakdown) for the secondary mailboxes most worth
            # actually reading - "substitutions" (zastępstwa, schedule
            # changes), "alerts" (alerty), and "justifications"
            # (usprawiedliwienia - a parent's submitted absence excuse and
            # its pending/accepted status, added 2026-09-06 on user
            # request).
            "substitutions_recent": _message_list_attr(data.substitution_messages, limit=limit),
            "alerts_recent": _message_list_attr(data.alert_messages, limit=limit),
            "justifications_recent": _message_list_attr(data.justification_messages, limit=limit),
            # Sent messages (with `receiver`) and the archive of past
            # school years.
            "outbox_recent": _message_list_attr(
                data.sent_messages, self.coordinator.read_receipts, limit=limit
            ),
            "archive_recent": _message_list_attr(data.archived_messages, limit=limit),
            # Mailboxes this account doesn't have (Librus answers 404).
            "missing_mailboxes": sorted(self.coordinator.missing_mailboxes),
            # "Allow sending messages (beta)" under Configure - the Messages
            # card shows Reply / Write only while it's on.
            "sending_enabled": self._sending_enabled(),
        }


class LibrusSchoolSensor(LibrusSensorBase):
    """The student's school - state is the school name, attributes carry
    address/contact/head-teacher/bell-schedule details. Near-static
    (refreshed on the same 24h cadence as subjects/teachers/classrooms)."""

    _attr_translation_key = "school"
    _unrecorded_attributes = frozenset(
        {"bell_schedule", "subject_teachers", "subject_palette", "subject_colors"}
    )

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "school")

    @property
    def native_value(self) -> str | None:
        if self.coordinator.data is None or self.coordinator.data.school is None:
            return None
        return self.coordinator.data.school.name or None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        school = self.coordinator.data.school
        if school is None:
            # No Schools data (seen with kindergartens): the subject colours
            # and the unmatched-settings lists still belong here - the cards
            # read the colours from this sensor.
            return {
                "bell_schedule": _bell_schedule(self.coordinator.data.timetable),
                **self._subject_colors(),
            }
        return {
            "town": school.town,
            "street": school.street,
            "building_number": school.building_number,
            "post_code": school.post_code,
            "head_teacher": school.head_teacher_name,
            "email": school.email,
            "phone_number": school.phone_number,
            # Bell schedule (period number -> start/end time), derived from
            # the times that actually appear in this student's timetable -
            # lets a card show "period 3 = 09:40-10:25" without hardcoding.
            "bell_schedule": _bell_schedule(self.coordinator.data.timetable),
            # Subject -> teacher(s) directory, same timetable-derived
            # approach as bell_schedule above. Previously the ONLY teacher
            # surfaced anywhere was the homeroom teacher (Class sensor) -
            # subject teachers never were, despite the data already being
            # fetched every cycle for the Next/Current lesson sensors.
            "subject_teachers": _subject_teachers(self.coordinator.data),
            **self._subject_colors(),
        }

    def _subject_colors(self) -> dict[str, Any]:
        """One colour per subject for the companion cards: a palette slot
        (1-16) for each of the student's subjects, and the colours set under
        Configure (Subject colours) - see subject_colors.py."""
        data = self.coordinator.data
        originals = self.coordinator.original_subjects
        colors, unmatched = parse_subject_colors(
            self._entry.options.get(CONF_SUBJECT_COLORS), data.subjects, originals
        )
        # The slot comes from the Librus name, so a renamed subject (Subject
        # names under Configure) keeps its colour.
        mine = student_subjects(data)
        slots = palette_slots(originals.get(sid, name) for sid, name in mine.items())
        return {
            "subject_palette": {name: slots[originals.get(sid, name)] for sid, name in mine.items()},
            "subject_colors": colors,
            "subject_colors_unmatched": unmatched,
            "subject_names_unmatched": self.coordinator.subject_names_unmatched,
            "grade_category_names_unmatched": self.coordinator.grade_category_names_unmatched,
        }


class LibrusClassSensor(LibrusSensorBase):
    """The student's class - state is the short class name (e.g. "7d"),
    attributes carry the homeroom teacher and semester boundary dates."""

    _attr_translation_key = "school_class"

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "school_class")

    def _side_state(self) -> Any:
        return _student_number(self.coordinator)

    @property
    def native_value(self) -> str | None:
        if self.coordinator.data is None or self.coordinator.data.school_class is None:
            return None
        return self.coordinator.data.school_class.display_name or None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None or self.coordinator.data.school_class is None:
            return None
        data = self.coordinator.data
        cls = data.school_class
        tutor = data.teachers.get(cls.tutor_id) if cls.tutor_id is not None else None
        return {
            "homeroom_teacher": tutor,
            # Class register number ("nr w dzienniku") - same value and
            # precedence as the Lucky number sensor's attribute.
            "student_number": _student_number(self.coordinator)[0],
            "school_year_start": cls.begin_school_year,
            "first_semester_end": cls.end_first_semester,
            "school_year_end": cls.end_school_year,
        }


def _next_lesson_transition(
    lessons: list[tuple[datetime, datetime, date, LessonData]], now: datetime
) -> datetime | None:
    """The next moment the Next/Current lesson sensors change: a held
    lesson starting or ending."""
    return min(
        (
            moment
            for start, end, _day, lesson in lessons
            if not lesson.is_canceled
            for moment in (start, end)
            if moment > now
        ),
        default=None,
    )


class _LibrusLessonClockSensor(LibrusSensorBase):
    """Base of the Next/Current lesson sensors: written on every coordinator
    update and at the next lesson start/end (`async_track_point_in_time`,
    re-armed after firing and on every update). Before, they changed only
    with the next poll - up to a poll interval late, so a "lesson started"
    automation fired up to 20 minutes into the lesson."""

    _always_write = True
    _unsub_lesson_timer: CALLBACK_TYPE | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_lesson_timer)
        self._arm_lesson_timer()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._arm_lesson_timer()
        super()._handle_coordinator_update()

    @callback
    def _cancel_lesson_timer(self) -> None:
        if self._unsub_lesson_timer is not None:
            self._unsub_lesson_timer()
            self._unsub_lesson_timer = None

    @callback
    def _arm_lesson_timer(self) -> None:
        self._cancel_lesson_timer()
        if self.coordinator.data is None or self.hass is None:
            return
        moment = _next_lesson_transition(
            _sorted_lessons(self.coordinator.data, self.coordinator.memo_owner), dt_util.now()
        )
        if moment is None:
            return
        # A second past the moment: the current-lesson check includes the
        # end minute itself.
        self._unsub_lesson_timer = async_track_point_in_time(
            self.hass, self._async_lesson_transition, moment + timedelta(seconds=1)
        )

    @callback
    def _async_lesson_transition(self, _now: datetime) -> None:
        self._unsub_lesson_timer = None
        self.async_write_ha_state()
        self._arm_lesson_timer()


class LibrusNextLessonSensor(_LibrusLessonClockSensor):
    """The next lesson that will actually take place (cancelled slots are
    skipped). State is the subject name; attributes carry the start/end
    time, teacher, classroom and whether it's a substitution - everything a
    "leaving for school" TTS or a countdown card needs, without each
    consumer re-deriving it from the timetable calendar. Client-side over
    the coordinator's current+next-week window, so it can see through to
    Monday from a Friday evening but not further. No countdown attribute:
    it made every write a new state (a card or template counts down from
    `start` itself).

    `has_parallel_group` (code review): when the picked period slot holds
    more than one lesson (parallel groups, e.g. split language subgroups -
    CONFIRMED real, see `merge_timetables`'s docstring), `_pick()` below
    just takes the first one in `_sorted_lessons`' flattened order - Librus
    doesn't expose which group the student is actually in anywhere this
    project has found, so the shown subject might be the wrong group's.
    This attribute makes that ambiguity visible instead of silently
    guessing."""

    _attr_translation_key = "next_lesson"

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "next_lesson")

    def _pick(self) -> tuple[datetime, datetime, date, LessonData] | None:
        if self.coordinator.data is None:
            return None
        now = dt_util.now()
        lessons = _sorted_lessons(self.coordinator.data, self.coordinator.memo_owner)
        for start, end, day, lesson in lessons:
            if lesson.is_canceled or start <= now:
                continue
            return start, end, day, lesson
        return None

    @property
    def native_value(self) -> str | None:
        picked = self._pick()
        return _lesson_subject(picked[3], self.coordinator.data) if picked else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        picked = self._pick()
        if picked is None:
            return None
        start, end, day, lesson = picked
        return _lesson_attrs(start, end, day, lesson, self.coordinator.data)


NO_LESSON = "none"


class LibrusCurrentLessonSensor(_LibrusLessonClockSensor):
    """The lesson happening right now. State is the subject name, or
    `none` (shown as "No lesson") during breaks and outside school hours -
    `unknown` only while there is no data yet; attributes carry the same
    teacher/classroom/period detail as the Next lesson sensor - including
    `has_parallel_group` (see that class's docstring) - and `end` for a
    countdown."""

    _attr_translation_key = "current_lesson"

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "current_lesson")

    def _pick(self) -> tuple[datetime, datetime, date, LessonData] | None:
        if self.coordinator.data is None:
            return None
        now = dt_util.now()
        lessons = _sorted_lessons(self.coordinator.data, self.coordinator.memo_owner)
        for start, end, day, lesson in lessons:
            if lesson.is_canceled:
                continue
            if start <= now <= end:
                return start, end, day, lesson
        return None

    @property
    def native_value(self) -> str | None:
        if self.coordinator.data is None:
            return None
        picked = self._pick()
        return _lesson_subject(picked[3], self.coordinator.data) if picked else NO_LESSON

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        picked = self._pick()
        if picked is None:
            return None
        start, end, day, lesson = picked
        return _lesson_attrs(start, end, day, lesson, self.coordinator.data)


class _LibrusSchoolTimeSensor(SchoolDayRefresh, LibrusSensorBase):
    """Timestamp of the next first-lesson start / last-lesson end - a
    sensor an automation can trigger on with an offset ("45 minutes
    before school starts"). Re-checked at each school-day transition
    (school_day.SchoolDayClock) so it moves on to the next school day right
    after the moment passes."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def _pick(self) -> SchoolDay | None:
        raise NotImplementedError

    def _moment(self, school_day: SchoolDay) -> datetime:
        raise NotImplementedError

    def _lesson(self, school_day: SchoolDay) -> LessonData:
        raise NotImplementedError

    @property
    def native_value(self) -> datetime | None:
        picked = self._pick()
        return self._moment(picked) if picked else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        picked = self._pick()
        if picked is None or self.coordinator.data is None:
            return None
        lesson = self._lesson(picked)
        return {
            "date": picked.day.isoformat(),
            "is_today": picked.day == dt_util.now().date(),
            "lesson_no": lesson.lesson_no,
            "subject": _lesson_subject(lesson, self.coordinator.data),
        }


class LibrusSchoolStartSensor(_LibrusSchoolTimeSensor):
    """Start of the first lesson of today (until it starts), then of the
    next school day. For alarm clocks."""

    _attr_translation_key = "school_start"

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "school_start")

    def _pick(self) -> SchoolDay | None:
        days = school_days(self.coordinator.data, self.coordinator.memo_owner)
        return next_start(days, dt_util.now())

    def _moment(self, school_day: SchoolDay) -> datetime:
        return school_day.first_start

    def _lesson(self, school_day: SchoolDay) -> LessonData:
        return school_day.first_lesson


class LibrusSchoolEndSensor(_LibrusSchoolTimeSensor):
    """End of the last lesson of today (until it ends), then of the next
    school day. For pick-up reminders."""

    _attr_translation_key = "school_end"

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "school_end")

    def _pick(self) -> SchoolDay | None:
        days = school_days(self.coordinator.data, self.coordinator.memo_owner)
        return next_end(days, dt_util.now())

    def _moment(self, school_day: SchoolDay) -> datetime:
        return school_day.last_end

    def _lesson(self, school_day: SchoolDay) -> LessonData:
        return school_day.last_lesson


# How far ahead the School day end sensor reads the other calendars, and how
# often (besides every refresh of the integration) at most.
_DAY_END_LOOKAHEAD = timedelta(days=15)
_DAY_END_RELOAD = timedelta(minutes=10)


class LibrusSchoolDayEndSensor(SchoolDayRefresh, LibrusSensorBase):
    """When the school day really ends: the last lesson, or a later activity
    that day - Librus's own activities outside the timetable and the timed
    events of the calendars picked under Configure (Other calendars with
    activities). Today's until it passes, then the next school day's. For
    pick-up reminders when a club or day-care keeps the child longer; School
    end stays the lessons' own end."""

    _attr_translation_key = "school_day_end"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "school_day_end")
        # Changing the option reloads the entry.
        self._calendars = tuple(entry.options.get(CONF_EXTRA_CALENDARS) or ())
        self._others: tuple[OtherActivity, ...] = ()
        self._loaded_at: datetime | None = None
        self._unsub_timer: CALLBACK_TYPE | None = None
        self._load_task: asyncio.Task[None] | None = None
        self._removed = False

    def _side_state(self) -> Any:
        return self._others

    def _activity_ends(self, day: date) -> list[tuple[datetime, str]]:
        """Ends of the activities held on `day`, with their names."""
        data = self.coordinator.data
        ends: list[tuple[datetime, str]] = []
        iso = day.isoformat()
        for activity in data.extra_activities if data is not None else []:
            if activity.cancelled or not activity.hour_to or (activity.date or "")[:10] != iso:
                continue
            try:
                end_time = datetime.strptime(activity.hour_to, "%H:%M").time()
            except ValueError:
                continue
            ends.append(
                (dt_util.as_local(datetime.combine(day, end_time)), activity.title or "Zajęcia")
            )
        ends.extend((other.end, other.summary) for other in self._others if other.start.date() == day)
        return ends

    def _pick(self) -> tuple[SchoolDay, datetime, str | None] | None:
        """The first school day whose end (lessons or a later activity)
        hasn't passed yet."""
        days = school_days(self.coordinator.data, self.coordinator.memo_owner)
        now = dt_util.now()
        for day in sorted(days):
            if day < now.date():
                continue
            school_day = days[day]
            end, activity = school_day.last_end, None
            for activity_end, name in self._activity_ends(day):
                if activity_end > end:
                    end, activity = activity_end, name
            if end > now:
                return school_day, end, activity
        return None

    @property
    def native_value(self) -> datetime | None:
        picked = self._pick()
        return picked[1] if picked else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        picked = self._pick()
        if picked is None:
            return None
        school_day, _end, activity = picked
        return {
            "date": school_day.day.isoformat(),
            "is_today": school_day.day == dt_util.now().date(),
            "lessons_end": school_day.last_end.isoformat(),
            # The activity that ends the day, or None when the lessons do.
            "activity": activity,
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_timer)
        self.async_on_remove(self._cancel_load)
        self._arm_timer()
        if self._calendars:
            self._start_load()

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._calendars and (
            self._loaded_at is None or dt_util.now() - self._loaded_at >= _DAY_END_RELOAD
        ):
            self._start_load()
        self._arm_timer()
        super()._handle_coordinator_update()

    @callback
    def _start_load(self) -> None:
        if self._load_task is None or self._load_task.done():
            self._load_task = self.hass.async_create_task(self._async_load_others())

    @callback
    def _cancel_load(self) -> None:
        """A reload while the other calendars are still being read (up to 15 s
        each): the read must not arm a timer for an entity that's gone - that
        timer was never cancelled and re-armed itself every school day."""
        self._removed = True
        if self._load_task is not None and not self._load_task.done():
            self._load_task.cancel()
        self._load_task = None

    async def _async_load_others(self) -> None:
        """Read the other calendars' activities (they change outside Librus,
        so at most every _DAY_END_RELOAD, with the integration's refresh)."""
        self._loaded_at = dt_util.now()
        start = dt_util.start_of_local_day()
        others = tuple(
            await async_other_activities(self.hass, self._calendars, start, start + _DAY_END_LOOKAHEAD)
        )
        if self._removed:
            return
        if others != self._others:
            self._others = others
            self._arm_timer()
            self.async_write_ha_state()

    @callback
    def _cancel_timer(self) -> None:
        if self._unsub_timer is not None:
            self._unsub_timer()
            self._unsub_timer = None

    @callback
    def _arm_timer(self) -> None:
        """Move on to the next school day right after this one ends (an
        activity can end after the lessons, which the school-day clock
        doesn't know about)."""
        self._cancel_timer()
        if self.hass is None or self._removed:
            return
        picked = self._pick()
        if picked is None:
            return
        self._unsub_timer = async_track_point_in_time(
            self.hass, self._async_end, picked[1] + timedelta(seconds=1)
        )

    @callback
    def _async_end(self, _now: datetime) -> None:
        self._unsub_timer = None
        self.async_write_ha_state()
        self._arm_timer()


# Agenda entries listed in the Next exam sensor's `recently_added`.
_AGENDA_ADDED_DAYS = 30
_AGENDA_ADDED_LISTED = 20


class LibrusNextExamSensor(LibrusSensorBase):
    """Date of the next graded assessment ("sprawdzian" and friends) from
    the Agenda feed. State is a date (`device_class: date`); attributes
    carry `days_until`, the subject, the category name, the description,
    the topics to revise (lessons held in that subject since the previous
    test - see exam_prep.py) and an `upcoming` list with the same for each
    test. `unknown` when nothing assessment-like is on the agenda. Exam
    detection is by the Agenda category name, falling back to the free-text
    description (see `exam_prep.EXAM_RE`) - deliberately conservative."""

    _attr_translation_key = "next_exam"
    _unrecorded_attributes = frozenset(
        {"upcoming", "topics", "content", "this_week", "next_week", "recently_added"}
    )
    _attr_device_class = SensorDeviceClass.DATE

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "next_exam")

    def _prep(self) -> list[ExamPrep]:
        """Worked out once per data object and day - the state and the
        attributes both need it."""
        data = self.coordinator.data
        if data is None:
            return []
        today = dt_util.now().date()
        return self._cached("prep", today, lambda: exam_prep(data, today, limit=10))

    @property
    def native_value(self) -> date | None:
        preps = self._prep()
        return preps[0].day if preps else None

    def _lessons_left(self) -> dict[int, int | None]:
        """Agenda id -> lessons of the test's subject after today and before
        the test (lesson_count.lessons_before): the polled timetable, then
        the standing plan. Once a day - today isn't counted, so the number
        doesn't move as the day's lessons pass."""
        data = self.coordinator.data
        if data is None:
            return {}
        today = dt_util.now().date()
        return self._cached(
            "lessons_left",
            today,
            lambda: {
                prep.item.id: lessons_before(data, prep.item.subject_id, today, prep.day)
                for prep in self._prep()
            },
        )

    def _weeks(self) -> dict[str, Any]:
        """Tests in this Monday-Sunday week and the next one (exam_prep.
        week_load) - for "a heavy week ahead"."""
        data = self.coordinator.data
        if data is None:
            return {}
        today = dt_util.now().date()
        monday = today - timedelta(days=today.weekday())
        return self._cached(
            "weeks",
            today,
            lambda: {
                "this_week": week_load(data, monday),
                "next_week": week_load(data, monday + timedelta(days=7)),
            },
        )

    def _recently_added(self) -> dict[str, Any]:
        """Agenda entries (any category) that showed up in the last
        _AGENDA_ADDED_DAYS, newest first, with `seen` (when the integration
        first saw them - Librus gives no add date). For the companion
        Recent activity card (issue #28)."""
        data = self.coordinator.data
        cutoff = (dt_util.now() - timedelta(days=_AGENDA_ADDED_DAYS)).isoformat(timespec="seconds")
        added = []
        for item in data.homeworks:
            seen = self.coordinator.first_seen("agenda", item.id)
            if seen and seen >= cutoff:
                added.append(
                    {
                        "seen": seen,
                        "date": item.date,
                        "time": item.time_from,
                        "category": data.homework_categories.get(item.category_id)
                        if item.category_id is not None
                        else None,
                        "subject": data.subjects.get(item.subject_id)
                        if item.subject_id is not None
                        else None,
                        "content": (item.content or "")[:300],
                    }
                )
        added.sort(key=lambda a: a["seen"], reverse=True)
        return {"recently_added": added[:_AGENDA_ADDED_LISTED]} if added else {}

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        preps = self._prep()
        if not preps:
            return {**self._weeks(), **self._recently_added()} or None
        today = dt_util.now().date()
        first = preps[0]
        lessons_left = self._lessons_left()
        return {
            **self._weeks(),
            **self._recently_added(),
            "days_until": (first.day - today).days,
            "lessons_left": lessons_left.get(first.item.id),
            "subject": first.subject,
            "category": first.category,
            "content": first.item.content,
            "topics": topics_as_dicts(first),
            "topics_since": first.since.isoformat() if first.since else None,
            "missed_topics": first.missed,
            # No per-item `days_until`: it changed every day for every test
            # on the list (a new state each midnight for a long list); the
            # date is enough, and `days_until` above is the next test's.
            "upcoming": [
                {
                    "id": prep.item.id,
                    "date": prep.day.isoformat(),
                    "subject": prep.subject,
                    "category": prep.category,
                    "lessons_left": lessons_left.get(prep.item.id),
                    "content": prep.item.content[:200],
                    "topics": topics_as_dicts(prep),
                    "topics_since": prep.since.isoformat() if prep.since else None,
                    "missed_topics": prep.missed,
                    "more_topics": prep.more_topics,
                }
                for prep in preps
            ],
        }


class LibrusPointGradesSensor(LibrusSensorBase):
    """Point grades (schools grading in points or percent, e.g. 0-100):
    the state is the share of points earned, weighted by category - only
    categories counting towards the average. Per subject in `subjects`,
    every grade in `recent`. Created only where the school uses them."""

    _attr_translation_key = "point_grades"
    _unrecorded_attributes = frozenset({"subjects", "recent"})
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "point_grades")

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return point_grades_percentage(self.coordinator.data.point_grades)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None:
            return None
        by_subject: dict[Any, list[PointGradeData]] = {}
        for grade in data.point_grades:
            by_subject.setdefault(grade.subject_id, []).append(grade)
        subjects = {
            (data.subjects.get(subject_id) if subject_id is not None else None)
            or str(subject_id): {
                ATTR_SUBJECT_ID: subject_id,
                "percentage": point_grades_percentage(grades),
                "count": len(grades),
            }
            for subject_id, grades in by_subject.items()
        }
        return {
            "count": len(data.point_grades),
            "subjects": dict(sorted(subjects.items())),
            "recent": _point_grade_log(data, data.point_grades, self.coordinator.grade_edit),
        }


def _as_lesson_no(value: Any) -> int | None:
    """Attendances carry LessonNo raw (a string or a number)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class LibrusLessonTopicsSensor(LibrusSensorBase):
    """What was taught: lessons held with their topics (Librus's
    `Realizations`). The state is how many lessons today have a topic;
    `today` and `recent` (the last 31 days, newest first) list them.
    `catch_up` is the latest absence: the lessons missed with their topics,
    the homework given meanwhile and the day the student came back, plus
    `periods` with every absence of the last three weeks (see catch_up.py)."""

    _attr_translation_key = "lesson_topics"
    _unrecorded_attributes = frozenset({"today", "recent", "catch_up"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "lesson_topics")

    def _topics(self) -> dict[str, Any]:
        """`today`, `recent` and `catch_up` - worked out once per data
        object and day (the state and the attributes both need them)."""
        today = dt_util.now().date()

        def build() -> dict[str, Any]:
            # Newest first, like `lesson_topics`; today's rows are among
            # the last 31 days', so one pass gives both lists.
            rows = topic_rows(self.coordinator.data, since=(today - timedelta(days=31)).isoformat())
            today_iso = today.isoformat()
            return {
                "today": sorted(
                    (r for r in rows if r["date"] == today_iso),
                    key=lambda r: r["lesson_no"] or 0,
                ),
                # 200 rows ~ the 20 school days the companion Lesson topics
                # card can be set to show - don't cut it shorter.
                "recent": rows[:200],
                "catch_up": catch_up(self.coordinator.data, today),
            }

        return self._cached("topics", today, build)

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self._topics()["today"])

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return dict(self._topics())


class LibrusPlanChangesSensor(LibrusSensorBase):
    """How this week and next differ from the standing weekly plan
    (`TimetableEntries`): the state is how many lesson slots from today on
    differ; `changes` lists them (cancelled, missing, extra, another
    subject, another room, a weekday without lessons). `unknown` until the
    standing plan has been read."""

    _attr_translation_key = "plan_changes"
    _unrecorded_attributes = frozenset({"changes"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "plan_changes")

    def _changes(self) -> list[dict[str, Any]] | None:
        data = self.coordinator.data
        if data is None or not data.standing_timetable:
            return None
        today = dt_util.now().date()
        # The state and the attributes both need the comparison.
        return self._cached("changes", today, lambda: self._compare(data, today))

    @staticmethod
    def _compare(data: LibrusData, today: date) -> list[dict[str, Any]]:
        def name(table: dict[Any, str], key: Any) -> str | None:
            # Timetable ids can come as strings ("41999"), lookups use ints.
            if key is None:
                return None
            return table.get(key) or table.get(_as_lesson_no(key)) or str(key)

        return [
            {
                "date": diff.date.isoformat(),
                "lesson_no": diff.lesson_no,
                "kind": diff.kind,
                "subject": name(data.subjects, diff.subject_id),
                "planned_subject": name(data.subjects, diff.planned_subject_id),
                "classroom": name(data.classrooms, diff.classroom_id),
                "planned_classroom": diff.planned_classroom,
                "free_day": diff.free_day,
            }
            for diff in plan_differences(data.timetable, data.standing_timetable, data.free_days)
            if diff.date >= today
        ]

    @property
    def native_value(self) -> int | None:
        changes = self._changes()
        return len(changes) if changes is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        changes = self._changes()
        if changes is None:
            return None
        return {"changes": changes}


class LibrusSchoolTripsSensor(LibrusSensorBase):
    """School trips: the state is the date of the next one; destination,
    route, transport and coordinator in attributes, plus `upcoming` and
    `past` lists."""

    _attr_translation_key = "school_trips"
    _attr_device_class = SensorDeviceClass.DATE
    _unrecorded_attributes = frozenset({"upcoming", "past"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "school_trips")

    def _split(self) -> tuple[list[Any], list[Any]]:
        today = dt_util.now().date().isoformat()
        trips = self.coordinator.data.school_trips
        upcoming = [t for t in trips if (t.date_to or t.date_from or "")[:10] >= today]
        past = [t for t in trips if (t.date_to or t.date_from or "")[:10] < today]
        return upcoming, past

    @property
    def native_value(self) -> date | None:
        if self.coordinator.data is None:
            return None
        upcoming, _ = self._split()
        if not upcoming or not upcoming[0].date_from:
            return None
        try:
            return date.fromisoformat(upcoming[0].date_from[:10])
        except ValueError:
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        upcoming, past = self._split()

        def row(t: Any) -> dict[str, Any]:
            return {
                "destination": t.destination,
                "route": t.route,
                "transport": t.transport,
                "date_from": t.date_from,
                "date_to": t.date_to,
                "coordinator": t.coordinator,
            }

        nxt = row(upcoming[0]) if upcoming else {}
        days_until = None
        if self.native_value is not None:
            days_until = (self.native_value - dt_util.now().date()).days
        return {
            **nxt,
            "days_until": days_until,
            "upcoming": [row(t) for t in upcoming],
            "past": [row(t) for t in reversed(past[-5:])],
        }


class LibrusSchoolDocumentsSensor(LibrusSensorBase):
    """Documents the school shares with parents (forms, regulations): the
    state is how many there are; `recent` lists them with a link (opens in
    Synergia, where you are logged in)."""

    _attr_translation_key = "school_documents"
    _unrecorded_attributes = frozenset({"recent"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "school_documents")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self.coordinator.data.school_files)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return {
            "recent": [
                {"id": f.id, "name": f.name, "added": f.added, "url": school_file_url(f.download_path)}
                for f in self.coordinator.data.school_files[:20]
            ]
        }


class LibrusLibraryBooksSensor(LibrusSensorBase):
    """Books lent by the school library: the state is how many the student
    has; `books` lists them. For the free textbooks lent for the whole
    year, `due_date` is a nominal date that has usually passed - not a
    real deadline."""

    _attr_translation_key = "library_books"
    _unrecorded_attributes = frozenset({"books"})

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "library_books")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self.coordinator.data.library_lendings)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return {
            "books": [
                {
                    "id": b.id,
                    "title": b.title,
                    "author": b.author,
                    "kind": b.kind,
                    "lent_on": b.lent_on,
                    "due_date": b.due_date,
                    "extendable": b.extendable,
                }
                for b in self.coordinator.data.library_lendings
            ]
        }


class LibrusCancelledLessonsSensor(LibrusSensorBase):
    """Every change to the class's plan this school year (not just the two
    timetable weeks): the state is how many lessons were cancelled;
    substitutions, the lessons held and the cancelled share, a per-subject
    and per-month breakdown and the latest changes in attributes."""

    _attr_translation_key = "cancelled_lessons"
    _unrecorded_attributes = frozenset(
        {"by_subject", "by_month", "by_date", "recent", "recently_added"}
    )

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "cancelled_lessons")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return sum(1 for c in self.coordinator.data.plan_changes if c.kind == "cancelled")

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None:
            return None
        changes = data.plan_changes

        def name(table: dict[Any, str], key: int | None) -> str | None:
            return table.get(key, str(key)) if key is not None else None

        by_subject: dict[str, dict[str, int]] = {}
        by_month: dict[str, dict[str, int]] = {}
        # Day -> its changes, for a calendar (the month card's dots).
        by_date: dict[str, list[dict[str, Any]]] = {}
        for c in changes:
            if c.original_date:
                by_date.setdefault(c.original_date[:10], []).append(
                    {
                        "lesson_no": c.original_lesson_no,
                        "subject": name(data.subjects, c.original_subject_id),
                        "kind": c.kind,
                    }
                )
            bucket = "cancelled" if c.kind == "cancelled" else "substitutions"
            subject = name(data.subjects, c.original_subject_id) or "?"
            for table, key in ((by_subject, subject), (by_month, (c.original_date or "")[:7])):
                counts = table.setdefault(key, {"cancelled": 0, "substitutions": 0})
                counts[bucket] += 1
        recent = sorted(
            changes,
            key=lambda c: (c.original_date or "", c.original_lesson_no or 0),
            reverse=True,
        )[:10]
        cancelled = sum(1 for c in changes if c.kind == "cancelled")
        # Lessons held this year (Realizations - lesson topics) - with the
        # cancelled ones, the share of lessons that didn't take place.
        held = len(data.lesson_topics)
        return {
            "substitutions": sum(1 for c in changes if c.kind != "cancelled"),
            "lessons_held": held or None,
            "cancelled_percent": round(cancelled / (held + cancelled) * 100, 1) if held else None,
            "since": changes[0].original_date if changes else None,
            "by_subject": dict(
                sorted(
                    by_subject.items(),
                    key=lambda kv: (-kv[1]["cancelled"], -kv[1]["substitutions"], kv[0]),
                )
            ),
            "by_month": dict(sorted(by_month.items())),
            "by_date": dict(sorted(by_date.items())),
            "recent": [
                {
                    "date": c.original_date,
                    "lesson_no": c.original_lesson_no,
                    "subject": name(data.subjects, c.original_subject_id),
                    "teacher": name(data.teachers, c.original_teacher_id),
                    "kind": c.kind,
                    "new_subject": name(data.subjects, c.subject_id),
                    "new_teacher": name(data.teachers, c.teacher_id),
                    "classroom": c.classroom or c.original_classroom,
                }
                for c in recent
            ],
            **self._recently_added(changes, name),
        }

    def _recently_added(self, changes: list[Any], name: Callable[..., Any]) -> dict[str, Any]:
        """Plan changes that showed up in the last _AGENDA_ADDED_DAYS, newest
        first, with `seen` (when the integration first saw them - Librus
        gives no add date). For the Recent activity card (issue #28)."""
        data = self.coordinator.data
        cutoff = (dt_util.now() - timedelta(days=_AGENDA_ADDED_DAYS)).isoformat(timespec="seconds")
        added = [
            (seen, c)
            for c in changes
            if (seen := self.coordinator.first_seen("plan_changes", c.id)) and seen >= cutoff
        ]
        if not added:
            return {}
        added.sort(key=lambda pair: pair[0], reverse=True)
        return {
            "recently_added": [
                {
                    "seen": seen,
                    "date": c.original_date,
                    "lesson_no": c.original_lesson_no,
                    "subject": name(data.subjects, c.original_subject_id),
                    "kind": c.kind,
                    "new_subject": name(data.subjects, c.subject_id),
                    "new_teacher": name(data.teachers, c.teacher_id),
                }
                for seen, c in added[:_AGENDA_ADDED_LISTED]
            ]
        }


class LibrusStatusSensor(LibrusSensorBase):
    """Connection health: `ok`, `degraded` (some section failed this cycle
    and its last good copy is shown), `stale` (Librus isn't answering, the
    last data is shown) or `error` (no usable data - the other entities are
    unavailable). Stays available itself so the outage can be seen."""

    _attr_translation_key = "status"
    # Timestamps and the error text change on almost every refresh - the
    # state alone is what's worth keeping in history.
    _unrecorded_attributes = frozenset(
        {"last_success", "last_attempt", "next_attempt", "last_error"}
    )
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUS_OPTIONS
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Reports the cycle itself (data source, failures), not just the data.
    _always_write = True

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "status")

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return self.coordinator.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        coordinator = self.coordinator

        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        # The last success and the next attempt only while something is
        # wrong: when all is well they moved on every poll, which wrote this
        # entity's state 72 times a day for nothing (the Last update sensor
        # has the time of the last success; the cards read these only during
        # an outage).
        failing = coordinator.status != "ok"
        return {
            "data_source": coordinator.data_source,
            "last_success": iso(coordinator.last_success_at) if failing else None,
            # The last FAILED attempt (None until one fails): a successful
            # cycle is `last_success` already, and a timestamp that moved
            # on every poll made each one a new state.
            "last_attempt": iso(coordinator.last_attempt_at),
            "last_error": coordinator.last_error,
            "failures": coordinator.failures,
            "next_attempt": iso(coordinator.next_attempt_at) if failing else None,
            "fallback_sections": sorted(coordinator.fallback_sections),
            "degraded_endpoints": {
                label: since.isoformat() for label, since in coordinator.degraded_endpoints.items()
            },
        }


class LibrusLastUpdateSensor(LibrusSensorBase):
    """When Librus last answered a full refresh - survives restarts, so it
    also tells how old the data shown during an outage is."""

    _attr_translation_key = "last_update"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Moves with every successful poll, identical data or not.
    _always_write = True

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "last_update")

    @property
    def available(self) -> bool:
        return self.coordinator.last_success_at is not None

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.last_success_at


class LibrusCalendarFeedSensor(LibrusSensorBase):
    """The link to the student's calendar feed (calendar_feed.py) - to copy
    into a phone's or Google's "subscribe to a calendar". Exists only while
    "Calendar link for others" is on; anyone with the link sees the
    timetable, Agenda, days off and announcements."""

    _attr_translation_key = "calendar_feed"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: LibrusDataUpdateCoordinator, entry: LibrusConfigEntry) -> None:
        super().__init__(coordinator, entry, "calendar_feed")

    @property
    def available(self) -> bool:
        return bool(self._entry.data.get(CONF_CALENDAR_FEED_TOKEN))

    @property
    def native_value(self) -> str | None:
        token = self._entry.data.get(CONF_CALENDAR_FEED_TOKEN)
        return feed_url(self.hass, token) if token else None


class LibrusWeeklySummarySensor(SensorEntity):
    """The weekly AI summary: headline as the state, the rest as attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "weekly_summary"
    _attr_should_poll = False
    # Long text is only useful live on a card, never worth keeping in history.
    _unrecorded_attributes = frozenset(
        {"sections", "summary", "advice", "warning", "error", "versions"}
    )

    def __init__(self, summary: LibrusWeeklySummary, entry: LibrusConfigEntry) -> None:
        self._summary = summary
        self._attr_unique_id = f"{entry.entry_id}_weekly_summary"
        self._attr_device_info = librus_device_info(entry)

    async def async_added_to_hass(self) -> None:
        """Follow the summary's updates."""
        self.async_on_remove(self._summary.async_add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> str | None:
        result = self._summary.result or {}
        headline = result.get("headline") or result.get("summary")
        return headline[:MAX_STATE_LENGTH] if headline else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        result = self._summary.result or {}
        attrs: dict[str, Any] = {
            "status": result.get("status"),
            # {"grades" | "attendance" | "behaviour" | "next_week" |
            # "school_news": {"status", "text"}}, in display order; a section
            # with no text is left out.
            "sections": result.get("sections") or {},
            # Only on a plain-text answer (no structured output support).
            "summary": result.get("summary"),
            "advice": result.get("advice") or [],
            "warning": result.get("warning"),
            "week_from": result.get("week_from"),
            "week_to": result.get("week_to"),
            "audience": result.get("audience") or self._summary.audience,
            "generated_at": result.get("generated_at"),
            "next_run": self._summary.next_run.isoformat(),
            "ai_task_entity": self._summary.ai_task_entity,
            "generating": self._summary.running,
            # The "Automatic weekly summary" switch is off: no scheduled runs.
            "paused": not self._summary.enabled,
            "error": self._summary.last_error,
        }
        if len(self._summary.audiences) > 1:
            # "Parent and student": the state and the attributes above are
            # the parent's text; here are both, for a card or an automation
            # that wants the student's.
            attrs["versions"] = {
                audience: {
                    key: version.get(key)
                    for key in ("headline", "status", "sections", "summary", "advice", "warning")
                }
                for audience in self._summary.audiences
                if (version := self._summary.results.get(audience))
            }
        return attrs
