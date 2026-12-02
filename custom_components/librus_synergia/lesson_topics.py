"""Lessons held with their topics (Librus's `Realizations`), as rows.

Used by the Lesson topics sensor (`today` / `recent`) and the
`get_lesson_topics` action, which reads any range of the school year - the
integration already has the whole year's topics in memory, so neither makes
a Librus request. Pure functions over `LibrusData`.
"""

from __future__ import annotations

from typing import Any

from librus_synergia.models import LibrusData


def _as_lesson_no(value: Any) -> int | None:
    """Attendances carry LessonNo raw (a string or a number)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def missed_lessons(data: LibrusData) -> set[tuple[str, int | None]]:
    """(date, lesson number) of every lesson the student missed: a
    non-presence attendance record on that date and lesson number."""
    missed = set()
    for record in data.attendances:
        kind = data.attendance_types.get(record.type_id) if record.type_id is not None else None
        if kind is not None and not kind.is_presence_kind:
            missed.add(((record.date or "")[:10], _as_lesson_no(record.lesson_no)))
    return missed


def topic_rows(
    data: LibrusData,
    since: str | None = None,
    until: str | None = None,
    subject_ids: set[int | str] | None = None,
) -> list[dict[str, Any]]:
    """Lessons with their topics from `since` to `until` (ISO dates, both
    included, None = no limit), only of `subject_ids` when given. Newest day
    first, lessons of a day in order."""
    missed = missed_lessons(data)
    rows = []
    for topic in data.lesson_topics:
        day = (topic.date or "")[:10]
        if not day or (since and day < since) or (until and day > until):
            continue
        if subject_ids is not None and topic.subject_id not in subject_ids:
            continue
        rows.append(
            {
                "date": day,
                "lesson_no": topic.lesson_no,
                "subject": data.subjects.get(topic.subject_id) if topic.subject_id is not None else None,
                "subject_id": topic.subject_id,
                "topic": topic.topic,
                "is_trip": topic.is_trip,
                "absent": (day, topic.lesson_no) in missed,
            }
        )
    rows.sort(key=lambda r: r["lesson_no"] if r["lesson_no"] is not None else 99)
    rows.sort(key=lambda r: r["date"], reverse=True)
    return rows


def topic_subjects(data: LibrusData) -> list[dict[str, Any]]:
    """The subjects that have topics this school year, by name."""
    ids = {t.subject_id for t in data.lesson_topics if t.subject_id is not None}
    return sorted(
        ({"id": sid, "name": data.subjects[sid]} for sid in ids if sid in data.subjects),
        key=lambda s: s["name"].lower(),
    )
