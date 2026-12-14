"""The Child status sensor (child_status.py) and its event."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.librus_synergia.child_status import (
    STATUS_ATTENTION,
    STATUS_OK,
    STATUS_PROBLEM,
    StatusInputs,
    evaluate,
)
from custom_components.librus_synergia.const import (
    CONF_STATUS_RULES,
    DOMAIN,
    EVENT_CHILD_STATUS_CHANGED,
)

from .conftest import build_mock_client, setup_integration

# Tuesday 2026-10-06, maths at 08:00 (tests run in US/Pacific, UTC-7).
_LESSON = {
    "LessonNo": "1",
    "HourFrom": "08:00",
    "HourTo": "08:45",
    "Subject": {"Id": "42005"},
    "Teacher": {"Id": "1000"},
    "Classroom": {"Id": "2000"},
    "IsCanceled": False,
    "IsSubstitutionClass": False,
}
_TEST = {
    "Id": 1,
    "Content": "Dział 5",
    "Date": "2026-10-06",
    "Category": {"Id": 1},
    "Subject": {"Id": 42005},
}


def _client():
    return build_mock_client(
        async_get_subjects={"Subjects": [{"Id": 42005, "Name": "Matematyka"}]},
        async_get_timetable={"Timetable": {"2026-10-06": [[_LESSON]]}},
        async_get_homework_categories={"Categories": [{"Id": 1, "Name": "Sprawdzian"}]},
        async_get_homeworks={"HomeWorks": [_TEST]},
    )


def _entity_id(hass, entry) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_child_status"
    )
    assert entity_id is not None
    return entity_id


async def _at(hass, freezer, moment: str) -> None:
    freezer.move_to(moment)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_a_test_within_24_hours_needs_attention_and_fires_once(hass, freezer) -> None:
    # Sunday 12:00 local: the test is 44 hours away.
    freezer.move_to("2026-10-04T19:00:00+00:00")
    events = []
    hass.bus.async_listen(EVENT_CHILD_STATUS_CHANGED, events.append)
    entry = await setup_integration(hass, _client())
    entity_id = _entity_id(hass, entry)
    state = hass.states.get(entity_id)
    assert state.state == STATUS_OK
    assert state.attributes["reasons"] == []
    # The first state of a new sensor isn't a change.
    assert events == []

    # Monday 08:00 local: 24 hours before the maths lesson - the timer
    # re-checks on its own, no refresh needed.
    await _at(hass, freezer, "2026-10-05T15:00:02+00:00")
    state = hass.states.get(entity_id)
    assert state.state == STATUS_ATTENTION
    assert state.attributes["attentions"] == 1
    assert state.attributes["problems"] == 0
    reason = state.attributes["reasons"][0]
    assert reason["rule"] == "exam_soon"
    assert reason["subject"] == "Matematyka"
    assert reason["kind"] == "test"
    assert reason["text"] == "Test within 24 hours: Matematyka"
    assert len(events) == 1
    assert events[0].data["from"] == STATUS_OK
    assert events[0].data["to"] == STATUS_ATTENTION
    assert events[0].data["entry_id"] == entry.entry_id
    assert "device_id" in events[0].data

    # Tuesday 08:00 local: the test has started - back to OK.
    await _at(hass, freezer, "2026-10-06T15:00:02+00:00")
    assert hass.states.get(entity_id).state == STATUS_OK
    assert [e.data["to"] for e in events] == [STATUS_ATTENTION, STATUS_OK]


async def test_a_rule_switched_off_is_not_counted_without_a_reload(hass, freezer) -> None:
    # Monday 12:00 local: the test is 20 hours away.
    freezer.move_to("2026-10-05T19:00:00+00:00")
    entry = await setup_integration(hass, _client())
    entity_id = _entity_id(hass, entry)
    assert hass.states.get(entity_id).state == STATUS_ATTENTION

    coordinator = entry.runtime_data
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_STATUS_RULES: ["grade_risk", "low_grade"]}
    )
    await hass.async_block_till_done()
    # The same coordinator: the option is read live, no reload.
    assert entry.runtime_data is coordinator
    state = hass.states.get(entity_id)
    assert state.state == STATUS_OK
    assert state.attributes["rules"] == ["grade_risk", "low_grade"]


# --- evaluate() on its own --------------------------------------------------

_NOW = datetime(2026, 10, 12, 12, 0, tzinfo=timezone(timedelta(hours=2)))


def _data(**overrides):
    base = {
        "grades": [],
        "notes": [],
        "messages": [],
        "messages_available": True,
        "subjects": {1: "Fizyka"},
        "grading_system": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _grade(value: str, add_date: str, **extra):
    return SimpleNamespace(
        value=value,
        add_date=add_date,
        subject_id=1,
        is_semester_proposition=False,
        is_final_proposition=False,
        is_semester=False,
        is_final=False,
        **extra,
    )


def test_problem_wins_and_problems_are_listed_first() -> None:
    result = evaluate(
        _data(grades=[_grade("2", "2026-10-11 09:00:00")]),
        _NOW,
        StatusInputs(grade_risk=["Fizyka"], awaiting_justification=["2026-10-01"]),
    )
    assert result.level == STATUS_PROBLEM
    assert [r.rule for r in result.reasons] == ["grade_risk", "justification_overdue", "low_grade"]
    assert result.problems == 2
    assert result.attentions == 1


def test_justification_turns_into_a_problem_after_a_week() -> None:
    inputs = StatusInputs(awaiting_justification=["2026-10-05", "2026-10-09"])
    result = evaluate(_data(), _NOW, inputs)
    # 5th: exactly 7 days ago - still due; 9th: due.
    assert result.level == STATUS_ATTENTION
    assert [(r.rule, r.count) for r in result.reasons] == [("justification_due", 2)]
    later = evaluate(_data(), _NOW + timedelta(days=1), inputs)
    assert [(r.rule, r.count) for r in later.reasons] == [
        ("justification_overdue", 1),
        ("justification_due", 1),
    ]


def test_low_grades_only_from_the_last_three_days_and_not_term_grades() -> None:
    grades = [
        _grade("1", "2026-10-10 08:00:00"),  # 3rd day back: counts
        _grade("2+", "2026-10-09 08:00:00"),  # 4th day back: too old
        _grade("3", "2026-10-12 08:00:00"),  # not low
        _grade("bz", "2026-10-12 08:00:00"),  # no number
        SimpleNamespace(**{**vars(_grade("1", "2026-10-12 08:00:00")), "is_semester": True}),
    ]
    result = evaluate(_data(grades=grades), _NOW, StatusInputs())
    assert [(r.rule, r.value) for r in result.reasons] == [("low_grade", "1")]


def test_absences_left_split_into_problem_and_attention() -> None:
    result = evaluate(
        _data(), _NOW, StatusInputs(absences_left={"Fizyka": 0, "Muzyka": 2, "Historia": 8})
    )
    assert [(r.rule, r.subject) for r in result.reasons] == [
        ("absence_limit", "Fizyka"),
        ("few_absences_left", "Muzyka"),
    ]


def test_unread_messages_count_after_two_days_and_set_a_timer() -> None:
    messages = [
        SimpleNamespace(read_date=None, send_date="2026-10-09 10:00:00"),
        SimpleNamespace(read_date="2026-10-10 10:00:00", send_date="2026-10-08 10:00:00"),
        SimpleNamespace(read_date=None, send_date="2026-10-11 18:00:00"),
    ]
    result = evaluate(_data(messages=messages), _NOW, StatusInputs())
    assert [(r.rule, r.count) for r in result.reasons] == [("unread_message", 1)]
    # The newer one turns two days old on the 13th at 18:00.
    assert result.next_change == datetime(2026, 10, 13, 18, 0, tzinfo=_NOW.tzinfo)


def test_negative_note_and_switched_off_rules() -> None:
    notes = [
        SimpleNamespace(sentiment="negative", date="2026-10-07"),
        SimpleNamespace(sentiment="negative", date="2026-10-05"),  # 8th day back
        SimpleNamespace(sentiment="positive", date="2026-10-12"),
    ]
    result = evaluate(_data(notes=notes), _NOW, StatusInputs())
    assert [(r.rule, r.date) for r in result.reasons] == [("negative_note", "2026-10-07")]
    assert evaluate(_data(notes=notes), _NOW, StatusInputs(), ["low_grade"]).level == STATUS_OK


def test_reason_texts_follow_the_language() -> None:
    result = evaluate(_data(), _NOW, StatusInputs(grade_risk=["Fizyka"]))
    assert result.reasons[0].as_dict("pl")["text"] == "Zagrożenie oceną: Fizyka"
    assert result.reasons[0].as_dict("xx")["text"] == "At risk of a 1: Fizyka"
