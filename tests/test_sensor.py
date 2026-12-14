"""Tests for the Librus Synergia sensor platform."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.librus_synergia.const import DOMAIN

from .conftest import build_mock_client, messages_by_mailbox, setup_integration


def _entity_id(hass, entry, key: str) -> str | None:
    registry = er.async_get(hass)
    return registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")


async def test_lucky_number_sensor(hass) -> None:
    client = build_mock_client()
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "lucky_number")
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "7"


async def test_lucky_number_sensor_flags_whether_it_is_for_today(hass) -> None:
    """BUG FIX (2026-09-06, found live): the state was always presented as
    "today's" number without ever checking Librus's own `LuckyNumberDay`
    against the real current date - confirmed live (user cross-checked
    against the real Librus app on a Sunday) that Librus can publish the
    NEXT school day's number a day ahead, and this integration showed
    that value as if it were for today regardless. `day`/`is_today` let a
    card label it honestly instead of hardcoding "today"."""
    today_iso = dt_util.now().date().isoformat()
    client = build_mock_client(
        async_get_lucky_number={"LuckyNumber": {"LuckyNumber": 4, "LuckyNumberDay": today_iso}}
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "lucky_number"))
    assert state.state == "4"
    assert state.attributes["day"] == today_iso
    assert state.attributes["is_today"] is True


async def test_lucky_number_sensor_flags_when_published_for_a_future_day(hass) -> None:
    client = build_mock_client(
        async_get_lucky_number={"LuckyNumber": {"LuckyNumber": 4, "LuckyNumberDay": "2099-01-01"}}
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "lucky_number"))
    assert state.state == "4"
    assert state.attributes["day"] == "2099-01-01"
    assert state.attributes["is_today"] is False


async def test_lucky_number_sensor_flags_is_yours_when_student_number_matches(hass) -> None:
    """A number typed in Configure (CONF_STUDENT_NUMBER) is used as-is."""
    client = build_mock_client(
        async_get_lucky_number={"LuckyNumber": {"LuckyNumber": 7, "LuckyNumberDay": "2099-01-01"}}
    )
    entry = await setup_integration(hass, client, options={"student_number": 7})

    state = hass.states.get(_entity_id(hass, entry, "lucky_number"))
    assert state.attributes["student_number"] == 7
    assert state.attributes["is_yours"] is True
    assert state.attributes["icon"] == "mdi:party-popper"


async def test_lucky_number_sensor_flags_is_yours_false_when_student_number_differs(hass) -> None:
    client = build_mock_client(
        async_get_lucky_number={"LuckyNumber": {"LuckyNumber": 7, "LuckyNumberDay": "2099-01-01"}}
    )
    entry = await setup_integration(hass, client, options={"student_number": 12})

    state = hass.states.get(_entity_id(hass, entry, "lucky_number"))
    assert state.attributes["student_number"] == 12
    assert state.attributes["is_yours"] is False
    # Not the student's number: the icon comes from icons.json.
    assert "icon" not in state.attributes


async def test_lucky_number_sensor_is_yours_none_when_student_number_not_configured(hass) -> None:
    """Unset must stay `None` ("unknown"), not falsely report `False` -
    most families won't have configured this at all."""
    client = build_mock_client(
        async_get_lucky_number={"LuckyNumber": {"LuckyNumber": 7, "LuckyNumberDay": "2099-01-01"}}
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "lucky_number"))
    assert state.attributes["student_number"] is None
    assert state.attributes["is_yours"] is None


_INFO_PAGE = (
    '<table class="decorated form"><tbody>'
    "<tr><th>Klasa</th><td>7 d</td></tr>"
    "<tr><th>Nr w dzienniku</th><td>25</td></tr>"
    "</tbody></table>"
)


async def test_lucky_number_uses_student_number_from_librus(hass) -> None:
    """With nothing in Configure, the number comes from Synergia's
    informacja page (the API doesn't carry it)."""
    client = build_mock_client(
        async_get_lucky_number={"LuckyNumber": {"LuckyNumber": 25, "LuckyNumberDay": "2099-01-01"}},
        async_get_student_info_page=_INFO_PAGE,
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "lucky_number"))
    assert state.attributes["student_number"] == 25
    assert state.attributes["student_number_source"] == "librus"
    assert state.attributes["is_yours"] is True


async def test_configured_student_number_overrides_librus(hass) -> None:
    client = build_mock_client(
        async_get_lucky_number={"LuckyNumber": {"LuckyNumber": 25, "LuckyNumberDay": "2099-01-01"}},
        async_get_student_info_page=_INFO_PAGE,
    )
    entry = await setup_integration(hass, client, options={"student_number": 12})

    state = hass.states.get(_entity_id(hass, entry, "lucky_number"))
    assert state.attributes["student_number"] == 12
    assert state.attributes["student_number_source"] == "options"
    assert state.attributes["is_yours"] is False


async def test_attendance_sensor_counts_only_non_presence_types(hass) -> None:
    """CONFIRMED live: most attendance records are ordinary "present" marks
    (IsPresenceKind=true) - the sensor's primary state must count only the
    real absences, not every record."""
    client = build_mock_client(
        async_get_attendances={
            "Attendances": [
                {"Id": 1, "Date": "2026-09-01", "Semester": 1, "Type": {"Id": 100}},  # present
                {"Id": 2, "Date": "2026-09-02", "Semester": 1, "Type": {"Id": 100}},  # present
                {"Id": 3, "Date": "2026-09-03", "Semester": 2, "Type": {"Id": 1}},  # absence
                {"Id": 4, "Date": "2026-09-04", "Semester": 2, "Type": {"Id": 3}},  # excused absence
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
                {"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False},
                {"Id": 3, "Name": "Nieobecność uspr.", "IsPresenceKind": False},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "attendance")
    state = hass.states.get(entity_id)
    assert state.state == "2"
    assert state.attributes["total_records"] == 4
    assert state.attributes["breakdown"] == {"Obecność": 2, "Nieobecność": 1, "Nieobecność uspr.": 1}
    # BUG FIX (2026-09-06, found live): the companion cards used to guess
    # presence from the name text alone (a regex matching "obecno" as a
    # substring - which also matches inside "Nieobecność") and rendered
    # both with the same color. Expose the authoritative flag instead of
    # making every consumer re-guess it from Polish text.
    assert state.attributes["presence_by_type"] == {
        "Obecność": True,
        "Nieobecność": False,
        "Nieobecność uspr.": False,
    }
    assert state.attributes["last_absence_date"] == "2026-09-04"
    # BUG FIX (2026-09-07, found live): "1 nieobecności" in a summary/tile
    # view looked identical whether it was a still-open unexcused absence
    # or one the parent had already gotten excused - split the blended
    # total so a consumer can show "N still need attention" separately.
    assert state.attributes["unexcused_count"] == 1
    assert state.attributes["excused_count"] == 1
    # New (2026-09-07): one status per calendar date, for a "year at a
    # glance" heatmap card - not per-record, since a single day can carry
    # several period-level records (untested here, but the worst-status-
    # wins aggregation is what a multi-record day should collapse to).
    assert state.attributes["by_date"] == {
        "2026-09-01": "good",
        "2026-09-02": "good",
        "2026-09-03": "bad",
        "2026-09-04": "warn",
    }
    # Independent % calculation (new 2026-09-06) - 2 of
    # 4 records are presence-kind.
    assert state.attributes["percentage"] == round(100 * 2 / 4, 1)
    assert state.attributes["by_semester"]["1"] == {
        "total": 2,
        "present": 2,
        "late": 0,
        "percentage": 100.0,
    }
    assert state.attributes["by_semester"]["2"] == {
        "total": 2,
        "present": 0,
        "late": 0,
        "percentage": 0.0,
    }
    assert state.attributes["late_count"] == 0


async def test_attendance_by_date_takes_worst_status_per_day(hass) -> None:
    """A single calendar date can carry several period-level records
    (present in period 1, unexcused-absent in period 3 the same day) -
    `by_date` must collapse each day to its WORST status, since that's
    what actually needs a parent's attention."""
    client = build_mock_client(
        async_get_attendances={
            "Attendances": [
                {"Id": 1, "Date": "2026-09-01", "Semester": 1, "Type": {"Id": 100}},  # present
                {"Id": 2, "Date": "2026-09-01", "Semester": 1, "Type": {"Id": 1}},  # unexcused absence
                {"Id": 3, "Date": "2026-09-02", "Semester": 1, "Type": {"Id": 100}},  # present
                {"Id": 4, "Date": "2026-09-02", "Semester": 1, "Type": {"Id": 3}},  # excused absence
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
                {"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False},
                {"Id": 3, "Name": "Nieobecność uspr.", "IsPresenceKind": False},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "attendance"))
    assert state.attributes["by_date"] == {
        "2026-09-01": "bad",  # present + unexcused -> the unexcused one wins
        "2026-09-02": "warn",  # present + excused -> the excused one wins
    }


async def test_attendance_by_weekday_splits_excused_unexcused_late(hass) -> None:
    """`by_weekday` groups by ISO weekday (1=Mon..7=Sun) into excused/
    unexcused/late buckets - a split `by_date` can't represent, since
    "late" folds into plain "good" there and `by_date` is one STATUS per
    day, not one COUNT per category. Built for a "which weekday is this
    happening on" chart card."""
    from datetime import date as _date

    day_a = "2026-09-07"
    day_b = "2026-09-08"
    client = build_mock_client(
        async_get_attendances={
            "Attendances": [
                {"Id": 1, "Date": day_a, "Semester": 1, "Type": {"Id": 1}},  # unexcused
                {"Id": 2, "Date": day_a, "Semester": 1, "Type": {"Id": 2}},  # late
                {"Id": 3, "Date": day_b, "Semester": 1, "Type": {"Id": 3}},  # excused
                {"Id": 4, "Date": day_b, "Semester": 1, "Type": {"Id": 100}},  # present - ignored
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
                {"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False},
                {"Id": 2, "Name": "Spóźnienie", "IsPresenceKind": True},
                {"Id": 3, "Name": "Nieobecność uspr.", "IsPresenceKind": False},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "attendance"))
    key_a = str(_date.fromisoformat(day_a).isoweekday())
    key_b = str(_date.fromisoformat(day_b).isoweekday())
    assert state.attributes["by_weekday"][key_a] == {"excused": 0, "unexcused": 1, "late": 1}
    assert state.attributes["by_weekday"][key_b] == {"excused": 1, "unexcused": 0, "late": 0}


async def test_attendance_counts_late_arrivals(hass, freezer) -> None:
    """`late_count` covers the year, `late_this_semester` only the current
    semester (from the class's first-semester end), `by_semester` has a
    `late` count per semester."""
    freezer.move_to("2027-03-10T12:00:00Z")
    client = build_mock_client(
        async_get_classes={
            "Class": {"Number": 7, "Symbol": "d", "EndFirstSemester": "2027-01-31"}
        },
        async_get_attendances={
            "Attendances": [
                {"Id": 1, "Date": "2026-10-05", "Semester": 1, "Type": {"Id": 2}},
                {"Id": 2, "Date": "2026-11-02", "Semester": 1, "Type": {"Id": 2}},
                {"Id": 3, "Date": "2027-03-01", "Semester": 2, "Type": {"Id": 2}},
                {"Id": 4, "Date": "2027-03-02", "Semester": 2, "Type": {"Id": 100}},
                {"Id": 5, "Date": "2027-03-03", "Semester": 2, "Type": {"Id": 1}},
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
                {"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False},
                {"Id": 2, "Name": "Spóźnienie", "IsPresenceKind": True},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "attendance"))
    assert state.state == "1"  # lates are presence - not in the state
    assert state.attributes["late_count"] == 3
    assert state.attributes["late_this_semester"] == 1
    assert state.attributes["by_semester"]["1"]["late"] == 2
    assert state.attributes["by_semester"]["2"]["late"] == 1


async def test_attendance_by_subject_resolves_via_lessons_lookup(hass) -> None:
    """`by_subject` groups the same excused/unexcused/late split as
    `by_weekday` but by subject name - resolved via lesson_id (on each
    Attendances record) -> Lessons' subject_id -> Subjects' name, since
    Attendances itself carries no Subject field. A record whose lesson_id
    doesn't resolve against Lessons (id 999 below) is skipped, not
    fabricated under an "unknown" bucket."""
    client = build_mock_client(
        async_get_attendances={
            "Attendances": [
                {
                    "Id": 1,
                    "Date": "2026-09-07",
                    "Semester": 1,
                    "Type": {"Id": 1},
                    "Lesson": {"Id": 100},
                },  # unexcused, Matematyka
                {
                    "Id": 2,
                    "Date": "2026-09-08",
                    "Semester": 1,
                    "Type": {"Id": 3},
                    "Lesson": {"Id": 100},
                },  # excused, Matematyka
                {
                    "Id": 3,
                    "Date": "2026-09-09",
                    "Semester": 1,
                    "Type": {"Id": 2},
                    "Lesson": {"Id": 200},
                },  # late, Fizyka
                {
                    "Id": 4,
                    "Date": "2026-09-10",
                    "Semester": 1,
                    "Type": {"Id": 1},
                    "Lesson": {"Id": 999},
                },  # unexcused, but lesson_id 999 doesn't resolve - skipped
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
                {"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False},
                {"Id": 2, "Name": "Spóźnienie", "IsPresenceKind": True},
                {"Id": 3, "Name": "Nieobecność uspr.", "IsPresenceKind": False},
            ]
        },
        async_get_lessons={
            "Lessons": [
                {"Id": 100, "Subject": {"Id": 41998}, "Teacher": {"Id": 1}},
                {"Id": 200, "Subject": {"Id": 41997}, "Teacher": {"Id": 2}},
            ]
        },
        async_get_subjects={
            "Subjects": [
                {"Id": 41998, "Name": "Matematyka"},
                {"Id": 41997, "Name": "Fizyka"},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "attendance"))
    by_subject = state.attributes["by_subject"]
    assert by_subject == {
        "Matematyka": {"excused": 1, "unexcused": 1, "late": 0},
        "Fizyka": {"excused": 0, "unexcused": 0, "late": 1},
    }


async def test_subject_attendance_sensor_reports_lowest_subject(hass) -> None:
    """State is the attendance percentage of the subject with the lowest
    one; every record counts toward the total (presence marks included),
    excused and unexcused absences both count as absent, and a record whose
    lesson doesn't resolve to a subject is skipped. A subject with fewer
    than 5 records (Fizyka here) is listed but doesn't drive the state."""
    client = build_mock_client(
        async_get_attendances={
            "Attendances": [
                {"Id": 1, "Date": "2026-09-07", "Type": {"Id": 100}, "Lesson": {"Id": 100}},
                {"Id": 2, "Date": "2026-09-08", "Type": {"Id": 1}, "Lesson": {"Id": 100}},
                {"Id": 3, "Date": "2026-09-09", "Type": {"Id": 3}, "Lesson": {"Id": 100}},
                {"Id": 7, "Date": "2026-09-11", "Type": {"Id": 1}, "Lesson": {"Id": 100}},
                {"Id": 8, "Date": "2026-09-14", "Type": {"Id": 100}, "Lesson": {"Id": 100}},
                {"Id": 4, "Date": "2026-09-09", "Type": {"Id": 2}, "Lesson": {"Id": 200}},  # late
                {"Id": 5, "Date": "2026-09-10", "Type": {"Id": 1}, "Lesson": {"Id": 200}},
                {"Id": 6, "Date": "2026-09-10", "Type": {"Id": 1}, "Lesson": {"Id": 999}},
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
                {"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False},
                {"Id": 2, "Name": "Spóźnienie", "IsPresenceKind": True},
                {"Id": 3, "Name": "Nieobecność uspr.", "IsPresenceKind": False},
            ]
        },
        async_get_lessons={
            "Lessons": [
                {"Id": 100, "Subject": {"Id": 41998}, "Teacher": {"Id": 1}},
                {"Id": 200, "Subject": {"Id": 41997}, "Teacher": {"Id": 2}},
            ]
        },
        async_get_subjects={
            "Subjects": [
                {"Id": 41998, "Name": "Matematyka"},
                {"Id": 41997, "Name": "Fizyka"},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "subject_attendance"))
    assert float(state.state) == 40.0
    assert state.attributes["subject"] == "Matematyka"
    assert state.attributes["subjects"] == {
        "Matematyka": {"total": 5, "present": 2, "absent": 3, "percentage": 40.0},
        "Fizyka": {"total": 2, "present": 1, "absent": 1, "percentage": 50.0},
    }
    assert state.attributes["at_risk"] == ["Matematyka"]
    assert state.attributes["min_records"] == 5
    # No standing plan in the mock - no estimate rather than a wrong one
    # (absence_budget.py; worked through in test_absence_budget.py).
    assert state.attributes["absence_budget"] is None
    assert state.attributes["fewest_absences_left"] is None


async def test_subject_attendance_ignores_subjects_with_few_records(hass) -> None:
    """CONFIRMED live: a subject with only 2 records, both absences (no
    attendance taken in Librus for it), must not pin the sensor at 0%."""
    client = build_mock_client(
        async_get_attendances={
            "Attendances": [
                {"Id": i, "Date": "2026-09-07", "Type": {"Id": 100}, "Lesson": {"Id": 100}}
                for i in range(1, 7)
            ]
            + [
                {"Id": 20, "Date": "2026-09-08", "Type": {"Id": 3}, "Lesson": {"Id": 200}},
                {"Id": 21, "Date": "2026-09-15", "Type": {"Id": 3}, "Lesson": {"Id": 200}},
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
                {"Id": 3, "Name": "Nieobecność uspr.", "IsPresenceKind": False},
            ]
        },
        async_get_lessons={
            "Lessons": [
                {"Id": 100, "Subject": {"Id": 1}},
                {"Id": 200, "Subject": {"Id": 2}},
            ]
        },
        async_get_subjects={"Subjects": [{"Id": 1, "Name": "Matematyka"}, {"Id": 2, "Name": "Religia"}]},
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "subject_attendance"))
    assert float(state.state) == 100.0
    assert state.attributes["subject"] == "Matematyka"
    assert state.attributes["at_risk"] == []
    assert state.attributes["subjects"]["Religia"]["percentage"] == 0.0


async def test_subject_attendance_sensor_unknown_without_resolvable_records(hass) -> None:
    client = build_mock_client()
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "subject_attendance"))
    assert state.state == "unknown"
    assert state.attributes["subjects"] == {}
    assert state.attributes["at_risk"] == []


async def test_dynamic_subject_average_sensor_is_discovered(hass) -> None:
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 42005, "Name": "Matematyka"}]},
        async_get_grades={
            "Grades": [
                {
                    "Id": 1,
                    "Grade": "4+",
                    "Category": {"Id": 10},
                    "Subject": {"Id": 42005},
                    "Semester": 1,
                    "AddDate": "2026-09-01",
                    "Comments": [701],
                }
            ]
        },
        async_get_grade_categories={
            "Categories": [
                {"Id": 10, "Name": "sprawdzian", "CountToTheAverage": True, "Weight": 2}
            ]
        },
        async_get_grade_comments={"Comments": [{"Id": 701, "Text": "Świetna praca"}]},
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "subject_42005_average")
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state.attributes["latest_grade_comments"] == ["Świetna praca"]
    assert state.attributes["subject"] == "Matematyka"
    assert state.attributes["grades"] == [
        {
            "value": "4+",
            "category": "sprawdzian",
            "weight": 2,
            "counts_to_average": True,
            "date": "2026-09-01",
            "semester": 1,
            "comments": ["Świetna praca"],
            "teacher": None,
            "improves": None,
            "improved": False,
        }
    ]
    assert float(state.state) == 4.5  # "4+" == 4 + 0.5, per _parse_grade_value


async def test_subject_grades_mark_corrections(hass) -> None:
    """A correction ("poprawa") carries `Improvement.Id` pointing at the
    earlier grade: the correction shows what it improves, the earlier grade
    is marked as improved."""
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 42005, "Name": "Matematyka"}]},
        async_get_grades={
            "Grades": [
                {"Id": 1, "Grade": "1", "Subject": {"Id": 42005}, "AddDate": "2026-09-01"},
                {
                    "Id": 2,
                    "Grade": "4",
                    "Subject": {"Id": 42005},
                    "AddDate": "2026-09-08",
                    "Improvement": {"Id": 1},
                },
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "subject_42005_average"))
    by_value = {g["value"]: g for g in state.attributes["grades"]}
    assert by_value["4"]["improves"] == "1"
    assert by_value["4"]["improved"] is False
    assert by_value["1"]["improves"] is None
    assert by_value["1"]["improved"] is True


async def test_behaviour_notices_sensor_resolves_category_name(hass) -> None:
    """CONFIRMED live (2026-09-06): Notes/Categories is real and populated -
    the `recent` attribute must resolve category_id to the real name, not
    just show the raw id."""
    client = build_mock_client(
        async_get_notes={
            "Notes": [
                {
                    "Id": 1,
                    "Text": "Wzorowa postawa na lekcji",
                    "Category": {"Id": 855},
                    "Date": "2026-09-05",
                    "Positive": 1,
                }
            ]
        },
        async_get_note_categories={
            "Categories": [{"Id": 855, "CategoryName": "Praca na lekcji"}]
        },
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "behaviour_notices")
    state = hass.states.get(entity_id)
    assert state.state == "1"
    assert state.attributes["recent"][0]["category"] == "Praca na lekcji"


async def test_behaviour_notices_sensor_counts_praise_and_reprimands(hass) -> None:
    """`positive` / `negative` count every notice, not just the five in `recent`."""
    notes = [
        {"Id": i, "Text": "Pochwała", "Category": None, "Date": f"2026-09-{10 + i:02d}", "Positive": 1}
        for i in range(6)
    ]
    notes += [
        {"Id": 20, "Text": "Brak zadania", "Category": None, "Date": "2026-10-01", "Positive": 0},
        {"Id": 21, "Text": "Informacja", "Category": None, "Date": "2026-10-02", "Positive": 2},
    ]
    entry = await setup_integration(hass, build_mock_client(async_get_notes={"Notes": notes}))

    state = hass.states.get(_entity_id(hass, entry, "behaviour_notices"))
    assert state.state == "8"
    assert len(state.attributes["recent"]) == 5
    assert state.attributes["positive"] == 6
    assert state.attributes["negative"] == 1


async def test_unread_announcements_sensor_exposes_recent_details(hass) -> None:
    """`recent` lists the unread notices with id, subject and dates; the
    full text is only in `notices` (it used to be in both, which made this
    state ~20 KB)."""
    long_content = "Treść ogłoszenia. " * 20  # > 200 chars
    client = build_mock_client(
        async_get_school_notices={
            "SchoolNotices": [
                {
                    "Id": "LID-NBOARD-NOTICE-9093-1",
                    "Subject": "Kandydaci do Rady Samorządu Uczniowskiego",
                    "Content": long_content,
                    "StartDate": "2026-09-01",
                    "EndDate": "2026-09-30",
                    "CreationDate": "2026-09-01",
                    "WasRead": False,
                }
            ]
        }
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "unread_announcements")
    state = hass.states.get(entity_id)
    assert state.state == "1"
    recent = state.attributes["recent"]
    assert len(recent) == 1
    assert recent[0]["id"] == "LID-NBOARD-NOTICE-9093-1"
    assert recent[0]["subject"] == "Kandydaci do Rady Samorządu Uczniowskiego"
    assert "content" not in recent[0]
    assert recent[0]["start_date"] == "2026-09-01"
    assert recent[0]["end_date"] == "2026-09-30"
    # BUG FIX (2026-09-06, found live - "ogłoszeń nie można odczytywać?"):
    # unlike the Wiadomości mailboxes, Librus does NOT truncate this
    # endpoint's content server-side - it was this integration hardcoding a
    # 200-char cutoff for no real reason, making the full text impossible
    # for a card to ever show. The whole text is in `notices`.
    notices = state.attributes["notices"]
    assert notices[0]["id"] == "LID-NBOARD-NOTICE-9093-1"
    assert notices[0]["content"] == long_content
    assert len(notices[0]["content"]) > 200


async def test_unread_announcements_sensor_lists_read_notices_too(hass) -> None:
    """Librus marks a notice read once it's opened anywhere, so the card
    needs the whole board: `notices` lists read ones as well, newest first."""
    client = build_mock_client(
        async_get_school_notices={
            "SchoolNotices": [
                {"Id": "A", "Subject": "Starsze", "Content": "", "StartDate": "2026-09-01", "WasRead": True},
                {"Id": "B", "Subject": "Nowsze", "Content": "", "StartDate": "2026-10-01", "WasRead": False},
            ]
        }
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "unread_announcements"))
    assert state.state == "1"
    assert [(n["id"], n["read"]) for n in state.attributes["notices"]] == [("B", False), ("A", True)]


async def test_unread_messages_sensor_unavailable_when_school_has_no_module(hass) -> None:
    client = build_mock_client()
    client.async_bootstrap_messages.return_value = False
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "unread_messages")
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "unavailable"


async def test_unread_messages_sensor_exposes_mailbox_breakdown(hass) -> None:
    client = build_mock_client(
        async_bootstrap_messages=True,
        async_get_unread_messages_count={
            "data": {"inbox": 1, "notes": 2, "alerts": 0}
        },
        async_get_messages={"data": []},
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "unread_messages")
    state = hass.states.get(entity_id)
    assert state.state == "1"
    assert state.attributes["mailbox_breakdown"]["inbox"] == 1
    assert state.attributes["mailbox_breakdown"]["notes"] == 2
    assert state.attributes["mailbox_breakdown"]["trash"] == 0


async def test_unread_messages_sensor_recent_includes_message_id(hass) -> None:
    """The `get_message` service needs a real message id from somewhere a
    card can reach - this is that somewhere. Without it there'd be no way
    for a dashboard to know WHICH message to ask the service to fetch."""
    client = build_mock_client(
        async_bootstrap_messages=True,
        async_get_unread_messages_count={"data": {"inbox": 1}},
        async_get_messages={
            "data": [
                {
                    "messageId": "100001",
                    "senderName": "Nowak Anna",
                    "topic": "Zebranie z rodzicami",
                    "content": "RHppZWQgZG9icnk=",
                    "sendDate": "2026-09-04T17:47:10",
                    "readDate": None,
                    "isAnyFileAttached": False,
                }
            ]
        },
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "unread_messages")
    state = hass.states.get(entity_id)
    assert state.attributes["recent"][0]["id"] == "100001"
    assert state.attributes["recent"][0]["mailbox"] == "inbox"


async def test_unread_messages_sensor_exposes_secondary_mailbox_content(hass) -> None:
    """New (2026-09-06): substitutions/alerts/
    justifications get full content, not just a count - each tagged with
    its own mailbox so a card can pass the right value back to the
    `get_message` service. justifications (usprawiedliwienia) added on
    user request the same day, via the identical mechanism."""
    client = build_mock_client(async_bootstrap_messages=True)
    client.async_get_unread_messages_count.return_value = {"data": {"inbox": 0}}
    client.async_get_messages.side_effect = messages_by_mailbox(
        {
            "inbox": {"data": []},
            "substitutions": {
            "data": [
                {
                    "messageId": "1",
                    "senderName": "Sekretariat",
                    "topic": "Zmiana w planie",
                    "content": "RHppZWQgZG9icnk=",
                    "sendDate": "2026-09-04T10:00:00",
                    "readDate": None,
                    "isAnyFileAttached": False,
                }
            ]
        },
            "alerts": {
            "data": [
                {
                    "messageId": "2",
                    "senderName": "Dyrekcja",
                    "topic": "Alert",
                    "content": "RHppZWQgZG9icnk=",
                    "sendDate": "2026-09-04T11:00:00",
                    "readDate": None,
                    "isAnyFileAttached": False,
                }
            ]
        },
            "justifications": {
            "data": [
                {
                    "messageId": "3",
                    "senderName": "Wychowawca",
                    "topic": "Usprawiedliwienie",
                    "content": "RHppZWQgZG9icnk=",
                    "sendDate": "2026-09-06T09:00:00",
                    "readDate": None,
                    "isAnyFileAttached": False,
                }
            ]
        },
        }
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "unread_messages")
    state = hass.states.get(entity_id)
    assert state.attributes["substitutions_recent"][0]["id"] == "1"
    assert state.attributes["substitutions_recent"][0]["mailbox"] == "substitutions"
    assert state.attributes["substitutions_recent"][0]["topic"] == "Zmiana w planie"
    assert state.attributes["alerts_recent"][0]["id"] == "2"
    assert state.attributes["alerts_recent"][0]["mailbox"] == "alerts"
    assert state.attributes["justifications_recent"][0]["id"] == "3"
    assert state.attributes["justifications_recent"][0]["mailbox"] == "justifications"
    assert state.attributes["justifications_recent"][0]["topic"] == "Usprawiedliwienie"
    assert state.attributes["justifications_recent"][0]["receiver"] is None
    assert state.attributes["outbox_recent"] == []
    assert state.attributes["archive_recent"] == []
    assert state.attributes["missing_mailboxes"] == []


async def test_school_and_class_sensors(hass) -> None:
    client = build_mock_client(
        async_get_schools={
            "School": {
                "Name": "Szkoła Podstawowa nr 1",
                "Town": "Przykładowo",
                "Street": "ul. Szkolna",
                "NameHeadTeacher": "Ewa",
                "SurnameHeadTeacher": "Wiśniewska",
            }
        },
        async_get_classes={
            "Class": {
                "Number": 7,
                "Symbol": "d",
                "ClassTutor": {"Id": 1823984},
                "EndFirstSemester": "2027-01-31",
            }
        },
        async_get_teachers={
            "Users": [{"Id": 1823984, "FirstName": "Anna", "LastName": "Nowak"}]
        },
        async_get_student_info_page=_INFO_PAGE,
    )
    entry = await setup_integration(hass, client)

    school_entity_id = _entity_id(hass, entry, "school")
    school_state = hass.states.get(school_entity_id)
    assert school_state.state == "Szkoła Podstawowa nr 1"
    assert school_state.attributes["head_teacher"] == "Ewa Wiśniewska"

    class_entity_id = _entity_id(hass, entry, "school_class")
    class_state = hass.states.get(class_entity_id)
    assert class_state.state == "7d"
    assert class_state.attributes["homeroom_teacher"] == "Anna Nowak"
    assert class_state.attributes["first_semester_end"] == "2027-01-31"
    assert class_state.attributes["student_number"] == 25


def _days_from_today(days: int) -> str:
    return (dt_util.now().date() + timedelta(days=days)).isoformat()


async def test_homework_assignments_sensor(hass) -> None:
    client = build_mock_client(
        async_get_homework_assignments={
            "HomeWorkAssignments": [
                {
                    "Id": 1,
                    "Topic": "Zadanie 5",
                    "Text": "Strona 42",
                    "Teacher": {"Id": 200},
                    "Date": "2026-09-01",
                    "DueDate": _days_from_today(7),
                    "HomeworkAssigmentFiles": [{"Id": 31, "Name": "karta pracy.pdf"}],
                }
            ]
        },
        async_get_teachers={"Users": [{"Id": 200, "FirstName": "Jan", "LastName": "Kowalski"}]},
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "homework_assignments")
    state = hass.states.get(entity_id)
    assert state.state == "1"
    assert state.attributes["recent"][0]["id"] == 1
    assert state.attributes["recent"][0]["topic"] == "Zadanie 5"
    assert state.attributes["recent"][0]["teacher"] == "Jan Kowalski"
    assert state.attributes["recent"][0]["attachments"] == [
        {"id": "31", "filename": "karta pracy.pdf"}
    ]


async def test_behaviour_grade_sensor(hass) -> None:
    client = build_mock_client(
        async_get_behaviour_grade_points={
            "Grades": [
                {
                    "Id": 1,
                    "Value": 5.0,
                    "ShortName": "wz",
                    "Category": {"Id": 21823},
                    "AddDate": "2026-09-05",
                    "Text": "Wzorowe zachowanie",
                }
            ]
        },
        async_get_behaviour_grade_point_categories={
            "Categories": [{"Id": 21823, "Name": "zachowanie"}]
        },
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "behaviour_grade")
    state = hass.states.get(entity_id)
    assert state.state == "wz"
    assert state.attributes["recent"][0]["category"] == "zachowanie"


async def test_behaviour_grade_sensor_classic_scale(hass) -> None:
    """Live shape (2026-10-05): the monthly "bdb" only as BehaviourGrade.Id,
    ShortName/Text empty, the period in a comment."""
    client = build_mock_client(
        async_get_behaviour_grade_points={
            "Grades": [
                {
                    "Id": 1,
                    "ShortName": "",
                    "Text": "",
                    "BehaviourGrade": {"Id": 2},
                    "Category": {"Id": 21823},
                    "AddDate": "2026-10-05 08:20:25",
                    "Comments": [{"Id": 7}],
                }
            ]
        },
        async_get_behaviour_grade_point_comments={
            "Comments": [{"Id": 7, "Text": "  Ocena zachowania miesiąc za IX/26.  "}]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "behaviour_grade"))
    assert state.state == "bdb"
    assert state.attributes["name"] == "bardzo dobre"
    assert state.attributes["comment"] == "Ocena zachowania miesiąc za IX/26."
    assert state.attributes["recent"][0]["grade"] == "bdb"
    assert state.attributes["recent"][0]["comments"] == ["Ocena zachowania miesiąc za IX/26."]
    # The grade is for September, though it was added in October.
    assert state.attributes["history"] == [
        {
            "month": "2026-09",
            "grade": "bdb",
            "name": "bardzo dobre",
            "value": None,
            "category": None,
            "semester": None,
            "date": "2026-10-05 08:20:25",
        }
    ]


async def test_behaviour_grade_history_oldest_first(hass) -> None:
    """Without a "za IX/26" comment the month comes from the add date."""
    client = build_mock_client(
        async_get_behaviour_grade_points={
            "Grades": [
                {"Id": 2, "BehaviourGrade": {"Id": 3}, "AddDate": "2026-11-04 10:00:00"},
                {"Id": 1, "BehaviourGrade": {"Id": 1}, "AddDate": "2026-10-03 10:00:00"},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "behaviour_grade"))
    assert state.state == "db"
    history = state.attributes["history"]
    assert [(h["month"], h["grade"]) for h in history] == [("2026-10", "wz"), ("2026-11", "db")]


async def test_descriptive_grades_sensor(hass) -> None:
    client = build_mock_client(
        async_get_descriptive_grades={"Grades": [
                {
                    "Id": 1,
                    "Subject": {"Id": 100},
                    "Skill": {"Id": 55},
                    "AddedBy": {"Id": 7},
                    "Grade": 3,
                    "Map": "6",
                    "RealGradeValue": "6",
                    "Date": "2026-09-30",
                    "AddDate": "2026-09-30 13:37:00",
                    "Semester": 1,
                    "Comments": [{"Id": 44}],
                }
        ]},
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Edukacja muzyczna"}]},
        async_get_descriptive_grade_skills={
            "Skills": [{"Id": 55, "Name": "Ekspresja muzyczna. Śpiew", "Subject": {"Id": 100}}]
        },
        async_get_descriptive_grade_comments={
            "Comments": [{"Id": 44, "Grade": {"Id": 1}, "Text": "Piosenka - dwie zwrotki"}]
        },
        async_get_teachers={"Users": [{"Id": 7, "FirstName": "Anna", "LastName": "Nowak"}]},
    )
    entry = await setup_integration(hass, client)

    entity_id = _entity_id(hass, entry, "descriptive_grades")
    state = hass.states.get(entity_id)
    assert state.state == "1"
    grade = state.attributes["grades"][0]
    assert grade == state.attributes["recent"][0]
    assert grade["subject"] == "Edukacja muzyczna"
    assert grade["value"] == "6"
    assert grade["skill"] == "Ekspresja muzyczna. Śpiew"
    assert grade["teacher"] == "Anna Nowak"
    assert grade["comments"] == ["Piosenka - dwie zwrotki"]
    assert grade["date"] == "2026-09-30"


async def test_unread_announcements_sensor_unavailable_when_disabled_via_options(hass) -> None:
    client = build_mock_client()
    entry = await setup_integration(hass, client, options={"announcements_enabled": False})

    entity_id = _entity_id(hass, entry, "unread_announcements")
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "unavailable"


async def test_behaviour_grade_sensor_unavailable_when_disabled_via_options(hass) -> None:
    client = build_mock_client()
    entry = await setup_integration(hass, client, options={"behaviour_grades_enabled": False})

    entity_id = _entity_id(hass, entry, "behaviour_grade")
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "unavailable"


async def test_descriptive_grades_sensor_unavailable_when_disabled_via_options(hass) -> None:
    client = build_mock_client()
    entry = await setup_integration(hass, client, options={"descriptive_grades_enabled": False})

    entity_id = _entity_id(hass, entry, "descriptive_grades")
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "unavailable"


def _tt_lesson(no: int, hour_from: str, hour_to: str, subject_id: int, **flags) -> dict:
    return {
        "LessonNo": str(no),
        "HourFrom": hour_from,
        "HourTo": hour_to,
        "Subject": {"Id": str(subject_id)},
        "Teacher": {"Id": "500"},
        "Classroom": {"Id": "12"},
        "IsCanceled": flags.get("canceled", False),
        "IsSubstitutionClass": flags.get("substitution", False),
    }


_LESSON_SUBJECTS = {
    "Subjects": [
        {"Id": 100, "Name": "Matematyka"},
        {"Id": 200, "Name": "Polski"},
        {"Id": 300, "Name": "Historia"},
    ]
}

# Fixed instant safely inside a single US/Pacific calendar date (the tz the
# HA test harness pins) - 12:00Z is ~05:00 local, far from either midnight.
_FROZEN = "2026-09-09T12:00:00+00:00"


def _hhmm(offset_minutes: int) -> str:
    """A "HH:MM" string `offset_minutes` from the frozen local now - lets a
    test say "a lesson from 15 min ago to 30 min ahead" without caring what
    the harness's timezone does to a hard-coded clock time."""
    return (dt_util.now() + timedelta(minutes=offset_minutes)).strftime("%H:%M")


async def test_next_and_current_lesson_sensors(hass, freezer) -> None:
    """Mid-period: current = the lesson spanning now, next = the following
    one, with the start/end times a countdown needs."""
    freezer.move_to(_FROZEN)
    day_iso = dt_util.now().date().isoformat()
    payload = {
        "Timetable": {
            day_iso: [
                [_tt_lesson(1, _hhmm(-90), _hhmm(-45), 100)],  # earlier, done
                [_tt_lesson(2, _hhmm(-15), _hhmm(30), 200)],  # happening now
                [_tt_lesson(3, _hhmm(45), _hhmm(90), 300)],  # up next
            ]
        }
    }
    client = build_mock_client(
        async_get_timetable=payload,
        async_get_subjects=_LESSON_SUBJECTS,
        async_get_teachers={"Users": [{"Id": 500, "FirstName": "Anna", "LastName": "Nowak"}]},
        async_get_classrooms={"Classrooms": [{"Id": 12, "Name": "12"}]},
    )
    entry = await setup_integration(hass, client)

    current = hass.states.get(_entity_id(hass, entry, "current_lesson"))
    assert current.state == "Polski"
    assert current.attributes["lesson_no"] == 2
    # No countdown attribute any more (a new state on every write) - the
    # end time is there for a card to count down from.
    assert "minutes_left" not in current.attributes
    assert current.attributes["end"] == (dt_util.now() + timedelta(minutes=30)).replace(
        second=0, microsecond=0
    ).isoformat()
    assert current.attributes["classroom"] == "12"
    assert current.attributes["has_parallel_group"] is False

    nxt = hass.states.get(_entity_id(hass, entry, "next_lesson"))
    assert nxt.state == "Historia"
    assert nxt.attributes["lesson_no"] == 3
    assert "minutes_until" not in nxt.attributes
    assert nxt.attributes["teacher"] == "Anna Nowak"
    assert nxt.attributes["has_parallel_group"] is False


async def test_next_lesson_flags_parallel_group_ambiguity(hass, freezer) -> None:
    """BUG FIX (code review): when a period slot holds more than one
    lesson (parallel groups, e.g. split language subgroups - CONFIRMED
    real, see merge_timetables' docstring), `_pick()` silently takes the
    first one with no way to tell whether it's actually the student's own
    group. `has_parallel_group` must surface that ambiguity instead of
    quietly showing a subject that might be wrong."""
    freezer.move_to(_FROZEN)
    day_iso = dt_util.now().date().isoformat()
    payload = {
        "Timetable": {
            day_iso: [
                # Same LessonNo, two parallel groups - split language class.
                [
                    _tt_lesson(3, _hhmm(45), _hhmm(90), 200),
                    _tt_lesson(3, _hhmm(45), _hhmm(90), 300),
                ],
            ]
        }
    }
    client = build_mock_client(async_get_timetable=payload, async_get_subjects=_LESSON_SUBJECTS)
    entry = await setup_integration(hass, client)

    nxt = hass.states.get(_entity_id(hass, entry, "next_lesson"))
    assert nxt.attributes["has_parallel_group"] is True


async def test_next_lesson_skips_cancelled_slot(hass, freezer) -> None:
    freezer.move_to(_FROZEN)
    day_iso = dt_util.now().date().isoformat()
    payload = {
        "Timetable": {
            day_iso: [
                [_tt_lesson(2, _hhmm(-15), _hhmm(30), 200)],  # happening now
                [_tt_lesson(3, _hhmm(45), _hhmm(90), 300, canceled=True)],  # only upcoming - off
            ]
        }
    }
    client = build_mock_client(async_get_timetable=payload, async_get_subjects=_LESSON_SUBJECTS)
    entry = await setup_integration(hass, client)

    nxt = hass.states.get(_entity_id(hass, entry, "next_lesson"))
    assert nxt.state == "unknown"  # only remaining upcoming slot is cancelled


async def test_unexcused_absences_sensor(hass) -> None:
    client = build_mock_client(
        async_get_attendances={
            "Attendances": [
                {"Id": 1, "Date": "2026-09-01", "Type": {"Id": 100}},  # present
                {"Id": 2, "Date": "2026-09-02", "Type": {"Id": 1}},  # unexcused
                {"Id": 3, "Date": "2026-09-05", "Type": {"Id": 1}},  # unexcused
                {"Id": 4, "Date": "2026-09-04", "Type": {"Id": 3}},  # excused
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
                {"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False},
                {"Id": 3, "Name": "Nieobecność uspr.", "IsPresenceKind": False},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "unexcused_absences"))
    assert state.state == "2"
    assert state.attributes["excused_count"] == 1
    assert state.attributes["recent_dates"] == ["2026-09-05", "2026-09-02"]


async def test_averages_expose_arithmetic_and_per_semester(hass) -> None:
    """State stays the weighted average; attributes add the plain
    arithmetic mean and a per-semester weighted average."""
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Matematyka"}]},
        async_get_grades={
            "Grades": [
                {"Id": 1, "Grade": "5", "Category": {"Id": 10}, "Subject": {"Id": 100}, "Semester": 1, "AddDate": "2026-09-01"},
                {"Id": 2, "Grade": "3", "Category": {"Id": 20}, "Subject": {"Id": 100}, "Semester": 1, "AddDate": "2026-09-05"},
                {"Id": 3, "Grade": "4", "Category": {"Id": 10}, "Subject": {"Id": 100}, "Semester": 2, "AddDate": "2027-02-01"},
            ]
        },
        async_get_grade_categories={
            "Categories": [
                {"Id": 10, "Name": "odpowiedź", "CountToTheAverage": True, "Weight": 1},
                {"Id": 20, "Name": "sprawdzian", "CountToTheAverage": True, "Weight": 3},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    overall = hass.states.get(_entity_id(hass, entry, "overall_average"))
    assert float(overall.state) == 3.6  # (5*1 + 3*3 + 4*1) / 5
    assert overall.attributes["average_arithmetic"] == 4.0  # (5 + 3 + 4) / 3
    assert overall.attributes["average_semester_1"] == 3.5  # (5*1 + 3*3) / 4
    assert overall.attributes["average_semester_2"] == 4.0

    subject = hass.states.get(_entity_id(hass, entry, "subject_100_average"))
    assert subject.attributes["average_semester_1"] == 3.5
    assert subject.attributes["average_semester_2"] == 4.0


async def test_average_mode_arithmetic_changes_state_not_attributes(hass) -> None:
    """With the options flow's average mode set to arithmetic, the Overall
    and Subject average sensors (and their per-semester attributes) report
    the plain mean; both figures stay available as attributes."""
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Matematyka"}]},
        async_get_grades={
            "Grades": [
                {"Id": 1, "Grade": "5", "Category": {"Id": 10}, "Subject": {"Id": 100}, "Semester": 1, "AddDate": "2026-09-01"},
                {"Id": 2, "Grade": "3", "Category": {"Id": 20}, "Subject": {"Id": 100}, "Semester": 1, "AddDate": "2026-09-05"},
                {"Id": 3, "Grade": "4", "Category": {"Id": 10}, "Subject": {"Id": 100}, "Semester": 2, "AddDate": "2027-02-01"},
            ]
        },
        async_get_grade_categories={
            "Categories": [
                {"Id": 10, "Name": "odpowiedź", "CountToTheAverage": True, "Weight": 1},
                {"Id": 20, "Name": "sprawdzian", "CountToTheAverage": True, "Weight": 3},
            ]
        },
    )
    entry = await setup_integration(hass, client, options={"average_mode": "arithmetic"})

    overall = hass.states.get(_entity_id(hass, entry, "overall_average"))
    assert float(overall.state) == 4.0  # (5 + 3 + 4) / 3
    assert overall.attributes["average_mode"] == "arithmetic"
    assert overall.attributes["average_weighted"] == 3.6
    assert overall.attributes["average_arithmetic"] == 4.0
    assert overall.attributes["average_semester_1"] == 4.0  # (5 + 3) / 2

    subject = hass.states.get(_entity_id(hass, entry, "subject_100_average"))
    assert float(subject.state) == 4.0
    assert subject.attributes["average_weighted"] == 3.6
    assert subject.attributes["average_semester_1"] == 4.0


async def test_actual_semester_and_final_grades_excluded_from_average(hass) -> None:
    """BUG FIX (2026-09-22, found via reading the reference parser after a
    live IsConstituent investigation): the reference parser distinguishes
    FOUR non-day-to-day grade types, not just two - `IsSemester`/`IsFinal`
    (the ACTUAL semester/year grade, once Librus posts it) alongside
    `IsSemesterProposition`/`IsFinalProposition` (the proposed one, already
    excluded). Before this fix, a real semester/final grade would have
    been silently folded into the weighted average alongside the very
    day-to-day grades it summarizes - double-counting. Not confirmed live
    yet (no real semester-end data on the test account), but confirmed via
    the reference parser's own field names."""
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Matematyka"}]},
        async_get_grades={
            "Grades": [
                {"Id": 1, "Grade": "5", "Category": {"Id": 10}, "Subject": {"Id": 100}, "Semester": 1, "AddDate": "2026-09-01"},
                {"Id": 2, "Grade": "3", "Category": {"Id": 10}, "Subject": {"Id": 100}, "Semester": 1, "AddDate": "2026-09-05"},
                # The ACTUAL semester grade - a summary, not a day-to-day
                # grade - dated AFTER the two above so it would otherwise
                # also win "latest_grade" if not excluded.
                {"Id": 3, "Grade": "4", "Category": {"Id": 10}, "Subject": {"Id": 100}, "Semester": 1, "AddDate": "2027-01-31", "IsSemester": True},
                {"Id": 4, "Grade": "6", "Category": {"Id": 10}, "Subject": {"Id": 100}, "Semester": 1, "AddDate": "2027-06-15", "IsFinal": True},
            ]
        },
        async_get_grade_categories={
            "Categories": [{"Id": 10, "Name": "odpowiedź", "CountToTheAverage": True, "Weight": 1}]
        },
    )
    entry = await setup_integration(hass, client)

    subject = hass.states.get(_entity_id(hass, entry, "subject_100_average"))
    assert float(subject.state) == 4.0  # (5 + 3) / 2 - NOT the semester/final grades
    assert subject.attributes["grade_count"] == 2
    assert subject.attributes["latest_grade"] == "3"  # the 2026-09-05 one, not the later summary grades
    assert [g["value"] for g in subject.attributes["grades"]] == ["3", "5"]
    # The real semester and final grades are attributes of their own.
    assert subject.attributes["semester_grade"] == "4"
    assert subject.attributes["final_grade"] == "6"
    assert subject.attributes["proposed_final_grade"] is None


async def test_next_exam_sensor(hass) -> None:
    """Picks the soonest future Agenda entry whose category looks like a
    graded assessment; a trip/other category is ignored."""
    today = dt_util.now().date()
    exam_day = (today + timedelta(days=3)).isoformat()
    trip_day = (today + timedelta(days=1)).isoformat()
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Matematyka"}]},
        async_get_homework_categories={
            "Categories": [{"Id": 1, "Name": "Sprawdzian"}, {"Id": 2, "Name": "Wycieczka"}]
        },
        async_get_homeworks={
            "HomeWorks": [
                {"Id": 1, "Content": "Wycieczka do muzeum", "Date": trip_day, "Category": {"Id": 2}, "Subject": None},
                {"Id": 2, "Content": "Dział 3 - ułamki", "Date": exam_day, "Category": {"Id": 1}, "Subject": {"Id": 100}},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "next_exam"))
    assert state.state == exam_day  # date device_class -> ISO date string
    assert state.attributes["days_until"] == 3
    assert state.attributes["subject"] == "Matematyka"
    assert state.attributes["category"] == "Sprawdzian"
    assert [e["date"] for e in state.attributes["upcoming"]] == [exam_day]


async def test_next_exam_sensor_falls_back_to_content_keyword(hass) -> None:
    """GitHub issue #1: some teachers file a "kartkówka" under the generic
    "Inne" category and only name it in the free-text description - the
    category alone doesn't match, so the description must be checked too."""
    today = dt_util.now().date()
    exam_day = (today + timedelta(days=2)).isoformat()
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Geografia"}]},
        async_get_homework_categories={"Categories": [{"Id": 9, "Name": "Inne"}]},
        async_get_homeworks={
            "HomeWorks": [
                {
                    "Id": 1,
                    "Content": "Kartkówka: położenie Polski w Europie",
                    "Date": exam_day,
                    "Category": {"Id": 9},
                    "Subject": {"Id": 100},
                },
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "next_exam"))
    assert state.state == exam_day
    assert state.attributes["category"] == "Inne"
    assert state.attributes["subject"] == "Geografia"


async def test_next_exam_sensor_matches_quiz_keyword(hass) -> None:
    """"quiz" - another informal-test word some teachers use, same
    treatment as "kartkówka" - added on user request."""
    today = dt_util.now().date()
    exam_day = (today + timedelta(days=1)).isoformat()
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Angielski"}]},
        async_get_homework_categories={"Categories": [{"Id": 9, "Name": "Inne"}]},
        async_get_homeworks={
            "HomeWorks": [
                {
                    "Id": 1,
                    "Content": "Quiz z rozdziału 3",
                    "Date": exam_day,
                    "Category": {"Id": 9},
                    "Subject": {"Id": 100},
                },
            ]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "next_exam"))
    assert state.state == exam_day
    assert state.attributes["subject"] == "Angielski"


async def test_exam_word_in_the_description_alone_is_not_a_test(hass) -> None:
    """A note filed under "Inne" about room changes for the 8th graders'
    mock exams mentions "egzaminy" but is no test of this student (seen
    live). In the description only sprawdzian / kartkówka / praca klasowa /
    quiz count; "egzamin" and "diagnoza" only as a category name."""
    today = dt_util.now().date()
    day = (today + timedelta(days=1)).isoformat()
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Historia"}]},
        async_get_homework_categories={
            "Categories": [{"Id": 9, "Name": "Inne"}, {"Id": 10, "Name": "Egzamin próbny"}]
        },
        async_get_homeworks={
            "HomeWorks": [
                {
                    "Id": 1,
                    "Content": "Zamiana sal ze względu na próbne egzaminy klas ósmych.",
                    "Date": day,
                    "Category": {"Id": 9},
                    "Subject": {"Id": 100},
                },
                {
                    "Id": 2,
                    "Content": "Diagnoza dla klas szóstych - lekcja w innej sali.",
                    "Date": day,
                    "Category": {"Id": 9},
                    "Subject": {"Id": 100},
                },
            ]
        },
    )
    entry = await setup_integration(hass, client)

    assert hass.states.get(_entity_id(hass, entry, "next_exam")).state == "unknown"

    # The same word as the category name still counts.
    client.async_get_homeworks.return_value = {
        "HomeWorks": [
            {"Id": 3, "Content": "Matematyka", "Date": day, "Category": {"Id": 10}, "Subject": {"Id": 100}}
        ]
    }
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(_entity_id(hass, entry, "next_exam")).state == day


async def test_next_exam_sensor_lists_topics_since_previous_test(hass) -> None:
    """The topics to revise are the subject's lessons held after the
    previous test in that subject and before this one; a missed lesson is
    marked, other subjects and the previous test day itself are left out."""
    today = dt_util.now().date()

    def day(offset: int) -> str:
        return (today + timedelta(days=offset)).isoformat()

    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Matematyka"}, {"Id": 200, "Name": "Biologia"}]},
        async_get_lessons={"Lessons": [{"Id": 501, "Subject": {"Id": 100}}, {"Id": 502, "Subject": {"Id": 200}}]},
        async_get_homework_categories={"Categories": [{"Id": 1, "Name": "Sprawdzian"}]},
        async_get_homeworks={
            "HomeWorks": [
                {"Id": 1, "Content": "Dział 1", "Date": day(-10), "Category": {"Id": 1}, "Subject": {"Id": 100}},
                {"Id": 2, "Content": "Dział 2", "Date": day(3), "Category": {"Id": 1}, "Subject": {"Id": 100}},
            ]
        },
        async_get_realizations={
            "Realizations": [
                {"Id": "t1", "Lesson": {"Id": 501}, "LessonNo": 2, "Date": day(-12), "Topic": "Stary dział"},
                {"Id": "t2", "Lesson": {"Id": 501}, "LessonNo": 2, "Date": day(-10), "Topic": "Sprawdzian"},
                {"Id": "t3", "Lesson": {"Id": 501}, "LessonNo": 3, "Date": day(-5), "Topic": "Ułamki"},
                {"Id": "t4", "Lesson": {"Id": 501}, "LessonNo": 3, "Date": day(-1), "Topic": "Procenty"},
                # The same topic over two lessons is one entry to revise.
                {"Id": "t6", "Lesson": {"Id": 501}, "LessonNo": 4, "Date": day(-2), "Topic": "Procenty "},
                {"Id": "t5", "Lesson": {"Id": 502}, "LessonNo": 4, "Date": day(-2), "Topic": "Komórka"},
            ]
        },
        async_get_attendances={
            "Attendances": [{"Id": 1, "Date": day(-1), "LessonNo": "3", "Semester": 1, "Type": {"Id": 1}}]
        },
        async_get_attendance_types={"Types": [{"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False}]},
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "next_exam"))
    assert state.state == day(3)
    assert state.attributes["topics_since"] == day(-10)
    assert [(t["topic"], t["absent"]) for t in state.attributes["topics"]] == [
        ("Ułamki", False),
        ("Procenty", True),
    ]
    assert state.attributes["missed_topics"] == 1
    assert state.attributes["topics"][1]["dates"] == [day(-2), day(-1)]
    assert state.attributes["topics"][1]["lessons"] == 2
    upcoming = state.attributes["upcoming"][0]
    # No per-item `days_until` (it changed every day for every test); the
    # date is there, and the top-level `days_until` is for the next test.
    assert "days_until" not in upcoming
    assert upcoming["date"] == day(3)
    assert [t["topic"] for t in upcoming["topics"]] == ["Ułamki", "Procenty"]


async def test_plan_changes_sensor(hass, freezer) -> None:
    """Today's real lessons against the standing plan: a cancelled lesson,
    another subject than planned, and a planned lesson that isn't there."""
    freezer.move_to(_FROZEN)
    today = dt_util.now().date()
    payload = {
        "Timetable": {
            today.isoformat(): [
                [_tt_lesson(1, "08:00", "08:45", 100, canceled=True)],
                [_tt_lesson(2, "08:55", "09:40", 300)],
            ]
        }
    }
    entries = {
        "TimetableEntries": [
            {"Id": i, "Lesson": {"Id": lesson}, "DayOfTheWeek": today.isoweekday(), "LessonNo": no,
             "DateFrom": "2026-09-01", "DateTo": "2027-06-25", "Classroom": {"Id": 12, "Name": "12"}}
            for i, (no, lesson) in enumerate(((1, 501), (2, 502), (3, 501)), start=1)
        ]
    }
    client = build_mock_client(
        async_get_timetable=payload,
        async_get_subjects=_LESSON_SUBJECTS,
        async_get_lessons={"Lessons": [{"Id": 501, "Subject": {"Id": 100}}, {"Id": 502, "Subject": {"Id": 200}}]},
        async_get_timetable_entries=entries,
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "plan_changes"))
    assert state.state == "3"
    assert [(c["lesson_no"], c["kind"], c["subject"], c["planned_subject"]) for c in state.attributes["changes"]] == [
        (1, "cancelled", "Matematyka", "Matematyka"),
        (2, "subject", "Historia", "Polski"),
        (3, "missing", None, "Matematyka"),
    ]


async def test_plan_changes_sensor_unknown_without_plan(hass) -> None:
    entry = await setup_integration(hass, build_mock_client())
    assert hass.states.get(_entity_id(hass, entry, "plan_changes")).state == "unknown"


async def test_lesson_topics_catch_up_after_absence(hass) -> None:
    """`catch_up`: the latest absence period with the lessons missed (topic
    when there is one), homework given meanwhile and the day back."""
    today = dt_util.now().date()

    def day(offset: int) -> str:
        return (today + timedelta(days=offset)).isoformat()

    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Matematyka"}, {"Id": 200, "Name": "Historia"}]},
        async_get_lessons={"Lessons": [{"Id": 501, "Subject": {"Id": 100}}, {"Id": 502, "Subject": {"Id": 200}}]},
        async_get_realizations={
            "Realizations": [
                {"Id": "t1", "Lesson": {"Id": 501}, "LessonNo": 1, "Date": day(-1), "Topic": "Ułamki"},
            ]
        },
        async_get_attendances={
            "Attendances": [
                {"Id": 1, "Date": day(-1), "LessonNo": "1", "Lesson": {"Id": 501}, "Semester": 1, "Type": {"Id": 1}},
                {"Id": 2, "Date": day(-1), "LessonNo": "2", "Lesson": {"Id": 502}, "Semester": 1, "Type": {"Id": 1}},
                {"Id": 3, "Date": day(0), "LessonNo": "1", "Lesson": {"Id": 501}, "Semester": 1, "Type": {"Id": 100}},
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False},
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
            ]
        },
        async_get_homework_assignments={
            "HomeWorkAssignments": [
                {"Id": 9, "Topic": "Zadania 1-5", "Text": "str. 42", "Teacher": {"Id": 300}, "Date": day(-1), "DueDate": day(2)},
                {"Id": 8, "Topic": "Stare", "Text": "", "Teacher": {"Id": 300}, "Date": day(-10), "DueDate": day(-5)},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    cu = hass.states.get(_entity_id(hass, entry, "lesson_topics")).attributes["catch_up"]
    assert cu["from"] == cu["to"] == day(-1)
    assert cu["back_on"] == day(0)
    assert cu["back_today"] is True
    assert [(l["lesson_no"], l["subject"], l["topic"]) for l in cu["lessons"]] == [
        (1, "Matematyka", "Ułamki"),
        (2, "Historia", None),
    ]
    assert [h["id"] for h in cu["homework"]] == [9]
    assert cu["periods"] == [{k: v for k, v in cu.items() if k != "periods"}]


async def test_lesson_topics_catch_up_lists_every_recent_absence(hass) -> None:
    """Absences more than 3 days apart are separate periods: the top level
    stays the latest one, `periods` has all of the last three weeks."""
    today = dt_util.now().date()

    def day(offset: int) -> str:
        return (today + timedelta(days=offset)).isoformat()

    def record(rid: int, offset: int, type_id: int) -> dict:
        return {"Id": rid, "Date": day(offset), "LessonNo": "1", "Lesson": {"Id": 501}, "Semester": 1, "Type": {"Id": type_id}}

    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Matematyka"}]},
        async_get_lessons={"Lessons": [{"Id": 501, "Subject": {"Id": 100}}]},
        async_get_attendances={
            "Attendances": [
                record(1, -30, 1),  # older than three weeks
                record(2, -9, 1),
                record(3, -8, 100),
                record(4, -1, 1),
                record(5, 0, 100),
            ]
        },
        async_get_attendance_types={
            "Types": [
                {"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False},
                {"Id": 100, "Name": "Obecność", "IsPresenceKind": True},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    cu = hass.states.get(_entity_id(hass, entry, "lesson_topics")).attributes["catch_up"]
    assert cu["from"] == cu["to"] == day(-1)
    assert [(p["from"], p["back_on"]) for p in cu["periods"]] == [(day(-9), day(-8)), (day(-1), day(0))]
    assert [l["date"] for p in cu["periods"] for l in p["lessons"]] == [day(-9), day(-1)]


async def test_school_sensor_exposes_bell_schedule(hass) -> None:
    """bell_schedule just echoes back whatever HourFrom/HourTo strings the
    timetable carries, so fixed clock times are fine here (no dependency on
    "now")."""
    day_iso = (dt_util.now().date()).isoformat()
    payload = {
        "Timetable": {
            day_iso: [
                [_tt_lesson(1, "08:00", "08:45", 100)],
                [_tt_lesson(2, "09:00", "09:45", 200)],
                [_tt_lesson(3, "10:00", "10:45", 300)],
            ]
        }
    }
    client = build_mock_client(
        async_get_timetable=payload,
        async_get_schools={"School": {"Name": "SP 32"}},
    )
    entry = await setup_integration(hass, client)

    school = hass.states.get(_entity_id(hass, entry, "school"))
    assert school.attributes["bell_schedule"] == [
        {"lesson_no": 1, "start": "08:00", "end": "08:45"},
        {"lesson_no": 2, "start": "09:00", "end": "09:45"},
        {"lesson_no": 3, "start": "10:00", "end": "10:45"},
    ]


async def test_school_sensor_exposes_subject_teachers_directory(hass) -> None:
    """Previously the ONLY teacher surfaced anywhere was the homeroom
    teacher (Class sensor) - subject teachers never were, despite the data
    already being fetched every cycle for the Next/Current lesson sensors."""
    day_iso = dt_util.now().date().isoformat()
    payload = {
        "Timetable": {
            day_iso: [
                [{"LessonNo": "1", "HourFrom": "08:00", "HourTo": "08:45",
                  "Subject": {"Id": "100"}, "Teacher": {"Id": "500"}}],
                [{"LessonNo": "2", "HourFrom": "09:00", "HourTo": "09:45",
                  "Subject": {"Id": "200"}, "Teacher": {"Id": "600"}}],
            ]
        }
    }
    client = build_mock_client(
        async_get_timetable=payload,
        async_get_subjects={
            "Subjects": [{"Id": 100, "Name": "Matematyka"}, {"Id": 200, "Name": "Polski"}]
        },
        async_get_teachers={
            "Users": [
                {"Id": 500, "FirstName": "Anna", "LastName": "Kowalska"},
                {"Id": 600, "FirstName": "Jan", "LastName": "Nowak"},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    school = hass.states.get(_entity_id(hass, entry, "school"))
    assert school.attributes["subject_teachers"] == {
        "Matematyka": ["Anna Kowalska"],
        "Polski": ["Jan Nowak"],
    }


async def test_school_sensor_subject_teachers_lists_every_teacher_for_split_groups(hass) -> None:
    """A subject taught by more than one teacher (parallel groups, e.g.
    split language classes) must list all of them, sorted - not just
    whichever lesson happened to be seen last."""
    day_iso = dt_util.now().date().isoformat()
    payload = {
        "Timetable": {
            day_iso: [
                [
                    {"LessonNo": "1", "HourFrom": "08:00", "HourTo": "08:45",
                     "Subject": {"Id": "100"}, "Teacher": {"Id": "600"}},
                    {"LessonNo": "1", "HourFrom": "08:00", "HourTo": "08:45",
                     "Subject": {"Id": "100"}, "Teacher": {"Id": "500"}},
                ],
            ]
        }
    }
    client = build_mock_client(
        async_get_timetable=payload,
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Angielski"}]},
        async_get_teachers={
            "Users": [
                {"Id": 500, "FirstName": "Anna", "LastName": "Kowalska"},
                {"Id": 600, "FirstName": "Jan", "LastName": "Nowak"},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    school = hass.states.get(_entity_id(hass, entry, "school"))
    assert school.attributes["subject_teachers"] == {"Angielski": ["Anna Kowalska", "Jan Nowak"]}


# ----------------------------------------------------------------------
# Gamification sensors - streaks ("passy") + the cosmetic rank tier.
# ----------------------------------------------------------------------


async def test_attendance_streak_sensor_counts_from_last_absence(hass) -> None:
    absence_date = (dt_util.now().date() - timedelta(days=5)).isoformat()
    client = build_mock_client(
        async_get_attendances={
            "Attendances": [
                {"Id": 1, "Date": absence_date, "Type": {"Id": 1}, "LessonNo": 1, "Semester": 1},
            ]
        },
        async_get_attendance_types={
            "Types": [{"Id": 1, "Name": "Nieobecność", "IsPresenceKind": False}]
        },
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "attendance_streak"))
    assert state.state == "5"


async def test_attendance_streak_sensor_falls_back_to_school_year_start(hass) -> None:
    """No absences on record at all yet - a perfect-attendance student
    should still see a real, growing number, not `unknown`."""
    start_date = (dt_util.now().date() - timedelta(days=9)).isoformat()
    client = build_mock_client(
        async_get_classes={"Class": {"Number": 7, "Symbol": "d", "BeginSchoolYear": start_date}},
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "attendance_streak"))
    assert state.state == "9"


async def test_behaviour_streak_sensor_ignores_positive_notes(hass) -> None:
    negative_date = (dt_util.now().date() - timedelta(days=3)).isoformat()
    positive_date = (dt_util.now().date() - timedelta(days=1)).isoformat()
    client = build_mock_client(
        async_get_notes={
            "Notes": [
                {"Id": 1, "Date": positive_date, "Positive": 1, "Text": "dobra robota"},
                {"Id": 2, "Date": negative_date, "Positive": 0, "Text": "spóźnienie"},
            ]
        }
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "behaviour_streak"))
    assert state.state == "3"


async def test_good_grade_streak_sensor_skips_non_numeric_marks(hass) -> None:
    client = build_mock_client(
        async_get_grades={
            "Grades": [
                {"Id": 1, "Grade": "5", "Category": {"Id": 10}, "Subject": {"Id": 100},
                 "Semester": 1, "AddDate": "2026-09-01"},
                {"Id": 2, "Grade": "bz", "Category": {"Id": 10}, "Subject": {"Id": 100},
                 "Semester": 1, "AddDate": "2026-09-03"},
                {"Id": 3, "Grade": "4+", "Category": {"Id": 10}, "Subject": {"Id": 100},
                 "Semester": 1, "AddDate": "2026-09-05"},
            ]
        }
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "good_grade_streak"))
    assert state.state == "2"


async def test_rank_sensor_tier_and_points_to_next(hass) -> None:
    client = build_mock_client(
        async_get_grades={
            "Grades": [
                {"Id": 1, "Grade": "4", "Category": {"Id": 10}, "Subject": {"Id": 100},
                 "Semester": 1, "AddDate": "2026-09-01"},
            ]
        }
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "rank"))
    assert state.state == "gold"
    assert state.attributes["average"] == 4.0
    assert state.attributes["points_to_next_tier"] == 1.0


async def test_rank_sensor_unknown_without_any_grades(hass) -> None:
    client = build_mock_client()
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "rank"))
    assert state.state == "unknown"


async def test_rank_sensor_lists_achievements_earned_before_setup(hass) -> None:
    """Achievements already earned are recorded silently on the first sync,
    so no bus event ever reaches a dashboard - the Rank sensor lists them."""
    client = build_mock_client(
        async_get_grades={
            "Grades": [
                {"Id": 1, "Grade": "6", "Subject": {"Id": 100}, "Semester": 1, "AddDate": "2026-09-01"},
            ]
        }
    )
    entry = await setup_integration(hass, client)

    attributes = hass.states.get(_entity_id(hass, entry, "rank")).attributes
    assert {"key": "first_six", "title": "Pierwsza szóstka!", "date": "2026-09-01"} in (
        attributes["achievements"]
    )
    # Every badge, earned or not, with its earned dates and progress.
    badges = {b["key"]: b for b in attributes["badges"]}
    assert badges["first_six"]["earned"] == ["2026-09-01"]
    assert badges["sixes"]["tiers"] == [5, 10, 25]
    assert badges["sixes"]["earned"] == []
    assert badges["sixes"]["value"] == 1


async def test_homework_assignment_subject_inferred_from_teacher(hass) -> None:
    """HomeWorkAssignments has no Subject field - the subject comes from the
    teacher's lessons in the timetable, only when that teacher teaches one
    subject (teacher 300 below teaches two, so no guess)."""

    def lesson(no: str, subject: str, teacher: str) -> list[dict]:
        return [
            {
                "LessonNo": no,
                "HourFrom": "08:00",
                "HourTo": "08:45",
                "Subject": {"Id": subject},
                "Teacher": {"Id": teacher},
                "IsCanceled": False,
                "IsSubstitutionClass": False,
            }
        ]

    client = build_mock_client(
        async_get_timetable={
            "Timetable": {
                "2026-09-28": [
                    lesson("1", "41994", "200"),
                    lesson("2", "42001", "300"),
                    lesson("3", "42013", "300"),
                ]
            }
        },
        async_get_subjects={
            "Subjects": [
                {"Id": 41994, "Name": "Chemia"},
                {"Id": 42001, "Name": "Informatyka"},
                {"Id": 42013, "Name": "Wychowanie fizyczne"},
            ]
        },
        async_get_homework_assignments={
            "HomeWorkAssignments": [
                {"Id": 1, "Topic": "Lapbook", "Text": "x", "Teacher": {"Id": 200}, "Date": "2026-09-30", "DueDate": _days_from_today(3)},
                {"Id": 2, "Topic": "Prezentacja", "Text": "y", "Teacher": {"Id": 300}, "Date": "2026-09-30", "DueDate": _days_from_today(4)},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    recent = hass.states.get(_entity_id(hass, entry, "homework_assignments")).attributes["recent"]
    assert [(r["topic"], r["subject"]) for r in recent] == [("Lapbook", "Chemia"), ("Prezentacja", None)]


async def test_subject_average_grade_log_carries_teacher(hass) -> None:
    client = build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 100, "Name": "Matematyka"}]},
        async_get_teachers={"Users": [{"Id": 200, "FirstName": "Jan", "LastName": "Kowalski"}]},
        async_get_grades={
            "Grades": [
                {"Id": 1, "Grade": "5", "Subject": {"Id": 100}, "AddedBy": {"Id": 200}, "Semester": 1, "AddDate": "2026-09-01"},
            ]
        },
    )
    entry = await setup_integration(hass, client)

    subject = hass.states.get(_entity_id(hass, entry, "subject_100_average"))
    assert subject.attributes["grades"][0]["teacher"] == "Jan Kowalski"


async def test_homework_recent_lists_upcoming_not_the_earliest_of_the_year(hass) -> None:
    """With many assignments, `recent` starts a month back - not with the
    first ones of the school year."""
    old = [
        {"Id": i, "Topic": f"Stare {i}", "Text": "", "Date": "2026-09-01", "DueDate": _days_from_today(-60 - i)}
        for i in range(1, 15)
    ]
    soon = {"Id": 99, "Topic": "Jutro", "Text": "", "Date": "2026-09-01", "DueDate": _days_from_today(1)}
    client = build_mock_client(async_get_homework_assignments={"HomeWorkAssignments": [*old, soon]})
    entry = await setup_integration(hass, client)

    recent = hass.states.get(_entity_id(hass, entry, "homework_assignments")).attributes["recent"]
    assert [r["id"] for r in recent] == [99]


async def test_homework_recent_keeps_upcoming_when_the_month_is_full(hass) -> None:
    """More than 30 assignments due in the last month must not push
    tomorrow's homework out of `recent`: upcoming first (soonest first),
    then the most recent past ones (newest first), 30 in all."""
    past = [
        {"Id": i, "Topic": f"Było {i}", "Text": "", "Date": "2026-09-01", "DueDate": _days_from_today(-(i % 30) - 1)}
        for i in range(1, 41)
    ]
    later = {"Id": 98, "Topic": "Za tydzień", "Text": "", "Date": "2026-09-01", "DueDate": _days_from_today(7)}
    tomorrow = {"Id": 99, "Topic": "Jutro", "Text": "", "Date": "2026-09-01", "DueDate": _days_from_today(1)}
    client = build_mock_client(
        async_get_homework_assignments={"HomeWorkAssignments": [*past, later, tomorrow]}
    )
    entry = await setup_integration(hass, client)

    recent = hass.states.get(_entity_id(hass, entry, "homework_assignments")).attributes["recent"]
    assert len(recent) == 30
    assert [r["id"] for r in recent[:2]] == [99, 98]
    past_dates = [r["due_date"] for r in recent[2:]]
    assert past_dates == sorted(past_dates, reverse=True)
    assert past_dates[0] == _days_from_today(-1)


def test_changing_attributes_are_kept_out_of_the_recorder() -> None:
    """Values that change on (almost) every write - countdowns, timestamps,
    error text - and long text are only useful live, not in history."""
    from custom_components.librus_synergia import sensor

    assert {"last_success", "last_attempt", "next_attempt", "last_error"} <= (
        sensor.LibrusStatusSensor._unrecorded_attributes
    )
    assert "content" in sensor.LibrusNextExamSensor._unrecorded_attributes
    assert "text_grades" in sensor.LibrusSubjectAverageSensor._unrecorded_attributes
    assert "comment" in sensor.LibrusBehaviourGradeSensor._unrecorded_attributes


async def test_long_term_statistics_only_where_a_trend_matters(hass) -> None:
    """Absences, subject attendance and the forecast keep `state_class`
    (a school-year trend is useful); averages (already written as their own
    statistics) and "right now" counters and streaks don't."""
    entry = await setup_integration(hass, build_mock_client())

    for key in ("attendance", "unexcused_absences", "grade_forecast"):
        entity_id = _entity_id(hass, entry, key)
        assert entity_id is not None, key
        assert hass.states.get(entity_id).attributes.get("state_class") == "measurement", key
    for key in ("overall_average", "unread_messages", "attendance_streak", "homework_assignments"):
        entity_id = _entity_id(hass, entry, key)
        assert entity_id is not None, key
        assert "state_class" not in hass.states.get(entity_id).attributes, key
