"""Grade proposals (proposals.py) next to the forecast, the Proposed grades
sensor and the proposal fields of the new-grade event."""

from __future__ import annotations

from datetime import date

from homeassistant.helpers import entity_registry as er
from librus_synergia.models import (
    ClassData,
    GradeCategoryData,
    GradeData,
    LibrusData,
    MeData,
)
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.librus_synergia.const import DOMAIN, EVENT_NEW_GRADE
from custom_components.librus_synergia.forecast import subject_forecasts
from custom_components.librus_synergia.proposals import (
    compare,
    grade_digit,
    proposal_for,
    proposal_kind,
    proposals_summary,
)

from .conftest import build_mock_client, setup_integration

_TODAY = date(2027, 1, 10)
_THRESHOLDS = (1.75, 2.75, 3.75, 4.75, 5.5)
_CATS = {1: GradeCategoryData(id=1, name="Kartkówka", count_to_average=True, weight=1)}


def _grade(gid: int, value: str, subject: int, day: str = "2026-10-15", **flags) -> GradeData:
    return GradeData(
        id=gid,
        value=value,
        category_id=1,
        subject_id=subject,
        semester=1,
        add_date=f"{day} 10:00:00",
        is_semester_proposition=flags.pop("proposal", False),
        is_final_proposition=flags.pop("final_proposal", False),
        **flags,
    )


def _data(grades: list[GradeData]) -> LibrusData:
    return LibrusData(
        me=MeData(account_id=1, first_name="Ola", last_name="Kowalska"),
        grades=grades,
        grade_categories=_CATS,
        notes=[],
        attendances=[],
        attendance_types={},
        timetable={},
        homeworks=[],
        school_notices=[],
        lucky_number=None,
        subjects={10: "Matematyka", 20: "Historia", 30: "Biologia"},
        teachers={5: "Anna Nowak"},
        classrooms={},
        school_class=ClassData(
            number=7,
            symbol="a",
            tutor_id=None,
            begin_school_year="2026-09-01",
            end_first_semester="2027-01-31",
            end_school_year="2027-06-25",
        ),
    )


def _summary(grades: list[GradeData], today: date = _TODAY) -> dict:
    data = _data(grades)
    return proposals_summary(data, today, subject_forecasts(data, today, _THRESHOLDS))


def test_grade_digit() -> None:
    assert grade_digit("5") == 5
    assert grade_digit("4+") == 4
    assert grade_digit("5-") == 5
    assert grade_digit("nk") is None
    assert grade_digit(None) is None


def test_proposals_against_the_forecast() -> None:
    grades = [
        # Matematyka 4.5 -> forecast 4, proposed 3: lower.
        _grade(1, "5", 10),
        _grade(2, "4", 10),
        _grade(3, "3", 10, day="2027-01-08", proposal=True, teacher_id=5),
        # Historia 4.67 -> forecast 4 (0.08 short of a 5), proposed 4: same, close.
        _grade(4, "5", 20),
        _grade(5, "5", 20),
        _grade(6, "4", 20),
        _grade(7, "4", 20, day="2027-01-09", proposal=True),
        # Biologia: grades, no proposal yet.
        _grade(8, "6", 30),
    ]
    summary = _summary(grades)
    assert summary["kind"] == "semester"
    assert summary["count"] == 2
    maths, history = summary["subjects"]
    assert maths["subject"] == "Matematyka"
    assert (maths["proposed"], maths["predicted"], maths["comparison"]) == ("3", 4, "lower")
    assert maths["teacher"] == "Anna Nowak"
    assert maths["date"] == "2027-01-08"
    assert history["comparison"] == "same"
    assert history["to_next_grade"] == 0.08
    assert summary["lower_than_forecast"] == ["Matematyka"]
    assert summary["higher_than_forecast"] == []
    assert summary["close_to_next_grade"] == ["Historia"]
    assert summary["without_proposal"] == ["Biologia"]
    assert summary["average"] == 3.5
    assert summary["honours_average"] is False
    assert summary["latest_date"] == "2027-01-09"


def test_a_changed_proposal_counts_once_with_the_newer_value() -> None:
    grades = [
        _grade(1, "5", 10),
        _grade(2, "4", 10, day="2027-01-05", proposal=True),
        _grade(3, "5", 10, day="2027-01-08", proposal=True),
    ]
    summary = _summary(grades)
    assert summary["count"] == 1
    assert summary["subjects"][0]["proposed"] == "5"


def test_second_semester_looks_at_year_end_proposals() -> None:
    grades = [
        _grade(1, "5", 10),
        _grade(2, "4", 10, proposal=True),  # last semester's
        _grade(3, "5", 10, final_proposal=True),
    ]
    data = _data(grades)
    assert proposal_kind(data, date(2027, 2, 10)) == "final"
    summary = _summary(grades, date(2027, 2, 10))
    assert summary["kind"] == "final"
    assert [p["proposed"] for p in summary["subjects"]] == ["5"]


def test_no_proposals_yet() -> None:
    summary = _summary([_grade(1, "5", 10)])
    assert summary["count"] == 0
    assert summary["average"] is None
    assert summary["without_proposal"] == ["Matematyka"]


def test_proposal_for_a_given_semester_grade() -> None:
    proposal = _grade(1, "5", 10, day="2027-01-05", proposal=True)
    given = _grade(2, "4", 10, day="2027-01-25", is_semester=True)
    data = _data([proposal, given])
    assert proposal_for(data, given) == "5"
    assert proposal_for(data, proposal) is None
    summary = _summary([_grade(3, "5", 10), proposal, given])
    assert summary["subjects"][0]["given"] == "4"


def test_compare_without_a_forecast_or_a_number() -> None:
    assert compare("5", None) is None


# ---- Home Assistant side ------------------------------------------------


def _entity_id(hass, entry, domain: str, key: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{key}")


def _raw(gid: int, value: str, subject: int, day: str = "2026-10-15", **flags) -> dict:
    return {
        "Id": gid,
        "Grade": value,
        "Category": {"Id": 10},
        "Subject": {"Id": subject},
        "Semester": 1,
        "AddDate": f"{day} 10:00:00",
        **flags,
    }


def _client(grades: list[dict]):
    return build_mock_client(
        async_get_subjects={
            "Subjects": [{"Id": 100, "Name": "Matematyka"}, {"Id": 200, "Name": "Historia"}]
        },
        async_get_grades={"Grades": grades},
        async_get_grade_categories={
            "Categories": [{"Id": 10, "Name": "Kartkówka", "CountToTheAverage": True, "Weight": 1}]
        },
    )


async def test_proposed_grades_sensor(hass, freezer) -> None:
    freezer.move_to("2027-01-10T12:00:00+00:00")
    client = _client(
        [
            _raw(1, "5", 100),
            _raw(2, "5", 100),
            _raw(3, "4", 100, day="2027-01-08", IsSemesterProposition=True),
            _raw(4, "3", 200),
        ]
    )
    entry = await setup_integration(hass, client)

    state = hass.states.get(_entity_id(hass, entry, "sensor", "proposed_grades"))
    assert state.state == "1"
    assert state.attributes["kind"] == "semester"
    assert state.attributes["lower_than_forecast"] == ["Matematyka"]
    assert state.attributes["without_proposal"] == ["Historia"]
    assert state.attributes["subjects"][0]["predicted"] == 5


async def test_new_proposal_event_carries_the_forecast(hass, freezer) -> None:
    freezer.move_to("2027-01-10T12:00:00+00:00")
    grades = [_raw(1, "5", 100), _raw(2, "5", 100)]
    client = _client(grades)
    entry = await setup_integration(hass, client)
    events = async_capture_events(hass, EVENT_NEW_GRADE)

    client.async_get_grades.return_value = {
        "Grades": [*grades, _raw(3, "4", 100, day="2027-01-10", IsSemesterProposition=True)]
    }
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert len(events) == 1
    data = events[0].data
    assert data["kind"] == "semester_proposition"
    assert data["predicted_grade"] == 5
    assert data["forecast_average"] == 5.0
    assert data["compared_to_forecast"] == "lower"


async def test_given_semester_grade_event_says_what_was_proposed(hass, freezer) -> None:
    freezer.move_to("2027-01-20T12:00:00+00:00")
    grades = [
        _raw(1, "5", 100),
        _raw(2, "5", 100, day="2027-01-08", IsSemesterProposition=True),
    ]
    client = _client(grades)
    entry = await setup_integration(hass, client)
    events = async_capture_events(hass, EVENT_NEW_GRADE)

    client.async_get_grades.return_value = {
        "Grades": [*grades, _raw(3, "4", 100, day="2027-01-20", IsSemester=True)]
    }
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data["kind"] == "semester"
    assert events[0].data["proposed"] == "5"
    assert "predicted_grade" not in events[0].data
