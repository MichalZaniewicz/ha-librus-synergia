"""The student's status at a glance: OK, attention or problem, with reasons.

One state per student for a lamp, a badge on the dashboard or an automation
("tell me when something needs a parent"). Each rule below adds reasons; the
state is the worst level among them. The rules counted are picked under
Configure (`status_rules`, all by default).

Pure: everything is worked out from the data and the figures the sensors
already compute (forecasts, subject attendance, the absence budget, test
times), passed in by the Status sensor. `evaluate` also says when the result
can next change on its own (a test entering or leaving the 24-hour window,
a message turning two days unread), so the sensor sets a timer for it; the
date-based rules change at midnight, when the coordinator's midnight tick
writes every entity.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from librus_synergia.models import LibrusData
from librus_synergia.parsers import parse_grade_value

STATUS_OK = "ok"
STATUS_ATTENTION = "attention"
STATUS_PROBLEM = "problem"
STATUS_LEVELS = (STATUS_OK, STATUS_ATTENTION, STATUS_PROBLEM)

# Rule keys, problems first - the order reasons are listed in.
PROBLEM_RULES = (
    "grade_risk",
    "subject_attendance",
    "justification_overdue",
    "absence_limit",
)
ATTENTION_RULES = (
    "exam_soon",
    "justification_due",
    "low_grade",
    "negative_note",
    "few_absences_left",
    "unread_message",
)
STATUS_RULES = PROBLEM_RULES + ATTENTION_RULES

# An absence still waiting for a justification this many days after the
# day itself is a problem; before that it's something to do.
JUSTIFICATION_DAYS = 7
# A grade below this (1, 1+, 2-, 2, 2+) is a low grade.
LOW_GRADE_BELOW = 3.0
# A low grade / negative note counts this many days back (today included).
LOW_GRADE_DAYS = 3
NEGATIVE_NOTE_DAYS = 7
# Absences left in a subject this semester at or under which it's tight.
FEW_ABSENCES_LEFT = 3
# A message unread for this long counts.
UNREAD_FOR = timedelta(days=2)
# A test within this window counts (same as the Test within 24 hours sensor).
EXAM_WINDOW = timedelta(hours=24)


@dataclass(frozen=True)
class StatusInputs:
    """What the sensors already know, handed over as plain values."""

    # Subjects whose forecast is a 1 (the Grade risk sensor's subjects).
    grade_risk: list[str] = field(default_factory=list)
    # Subjects under 50% attendance with enough records.
    attendance_at_risk: list[str] = field(default_factory=list)
    # Days with an unexcused absence and no justification sent (ISO dates).
    awaiting_justification: list[str] = field(default_factory=list)
    # Absences left this semester per subject (only subjects with enough
    # lessons held to judge).
    absences_left: dict[str, int] = field(default_factory=dict)
    # (start, subject, "test" | "quiz") of every test in the Agenda.
    exams: list[tuple[datetime, str | None, str]] = field(default_factory=list)


@dataclass(frozen=True)
class Reason:
    rule: str
    level: str
    subject: str | None = None
    date: str | None = None
    count: int | None = None
    value: str | None = None
    kind: str | None = None

    def as_dict(self, language: str | None) -> dict[str, Any]:
        out: dict[str, Any] = {"rule": self.rule, "level": self.level}
        for key in ("subject", "date", "count", "value", "kind"):
            item = getattr(self, key)
            if item is not None:
                out[key] = item
        out["text"] = reason_text(self, language)
        return out


@dataclass(frozen=True)
class StatusResult:
    level: str
    reasons: list[Reason]
    # When the result can next change by itself (None: only on new data or
    # at midnight).
    next_change: datetime | None

    @property
    def problems(self) -> int:
        return sum(1 for r in self.reasons if r.level == STATUS_PROBLEM)

    @property
    def attentions(self) -> int:
        return sum(1 for r in self.reasons if r.level == STATUS_ATTENTION)


def _day(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "")[:10])
    except ValueError:
        return None


def _moment(value: str | None, now: datetime) -> datetime | None:
    """A Wiadomości send date ("2026-12-10 08:15:00" or ISO) in local time."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=now.tzinfo)
    return parsed


def evaluate(
    data: LibrusData,
    now: datetime,
    inputs: StatusInputs,
    enabled: Iterable[str] | None = None,
) -> StatusResult:
    """The status at `now` (a local, aware datetime)."""
    rules = set(STATUS_RULES if enabled is None else enabled)
    today = now.date()
    reasons: list[Reason] = []
    edges: list[datetime] = []

    if "grade_risk" in rules:
        reasons += [Reason("grade_risk", STATUS_PROBLEM, subject=s) for s in inputs.grade_risk]
    if "subject_attendance" in rules:
        reasons += [
            Reason("subject_attendance", STATUS_PROBLEM, subject=s)
            for s in inputs.attendance_at_risk
        ]

    awaiting = sorted({d[:10] for d in inputs.awaiting_justification if _day(d)})
    overdue = [d for d in awaiting if (today - date.fromisoformat(d)).days > JUSTIFICATION_DAYS]
    due = [d for d in awaiting if d not in overdue]
    if "justification_overdue" in rules and overdue:
        reasons.append(
            Reason("justification_overdue", STATUS_PROBLEM, date=overdue[0], count=len(overdue))
        )

    tight = sorted(inputs.absences_left.items(), key=lambda kv: (kv[1], kv[0]))
    if "absence_limit" in rules:
        reasons += [
            Reason("absence_limit", STATUS_PROBLEM, subject=s, count=left)
            for s, left in tight
            if left <= 0
        ]

    if "exam_soon" in rules:
        for start, subject, kind in sorted(inputs.exams, key=lambda e: e[0]):
            if now < start <= now + EXAM_WINDOW:
                reasons.append(
                    Reason(
                        "exam_soon",
                        STATUS_ATTENTION,
                        subject=subject,
                        date=start.isoformat(),
                        kind=kind,
                    )
                )
            for edge in (start - EXAM_WINDOW, start):
                if edge > now:
                    edges.append(edge)

    if "justification_due" in rules and due:
        reasons.append(Reason("justification_due", STATUS_ATTENTION, date=due[0], count=len(due)))

    if "low_grade" in rules:
        since = today - timedelta(days=LOW_GRADE_DAYS - 1)
        for grade in sorted(data.grades, key=lambda g: g.add_date or "", reverse=True):
            added = _day(grade.add_date)
            if added is None or added < since or added > today:
                continue
            if grade.is_semester_proposition or grade.is_final_proposition:
                continue
            if grade.is_semester or grade.is_final:
                continue
            value = parse_grade_value(grade.value, data.grading_system)
            if value is None or value >= LOW_GRADE_BELOW:
                continue
            reasons.append(
                Reason(
                    "low_grade",
                    STATUS_ATTENTION,
                    subject=data.subjects.get(grade.subject_id)
                    if grade.subject_id is not None
                    else None,
                    date=added.isoformat(),
                    value=grade.value,
                )
            )

    if "negative_note" in rules:
        since = today - timedelta(days=NEGATIVE_NOTE_DAYS - 1)
        for note in sorted(data.notes, key=lambda n: n.date or "", reverse=True):
            day = _day(note.date)
            if note.sentiment == "negative" and day is not None and since <= day <= today:
                reasons.append(Reason("negative_note", STATUS_ATTENTION, date=day.isoformat()))

    if "few_absences_left" in rules:
        reasons += [
            Reason("few_absences_left", STATUS_ATTENTION, subject=s, count=left)
            for s, left in tight
            if 0 < left <= FEW_ABSENCES_LEFT
        ]

    if "unread_message" in rules and data.messages_available:
        old: list[datetime] = []
        for message in data.messages:
            if message.read_date:
                continue
            sent = _moment(message.send_date, now)
            if sent is None:
                continue
            if sent + UNREAD_FOR <= now:
                old.append(sent)
            else:
                edges.append(sent + UNREAD_FOR)
        if old:
            reasons.append(
                Reason(
                    "unread_message",
                    STATUS_ATTENTION,
                    date=min(old).date().isoformat(),
                    count=len(old),
                )
            )

    if any(r.level == STATUS_PROBLEM for r in reasons):
        level = STATUS_PROBLEM
    elif reasons:
        level = STATUS_ATTENTION
    else:
        level = STATUS_OK
    return StatusResult(level, reasons, min(edges) if edges else None)


# Reason texts per language ({subject}, {count}, {value}, {date} filled in;
# the part after "|" is used when there is no subject).
_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "grade_risk": "At risk of a 1: {subject}",
        "subject_attendance": "Attendance under 50%: {subject}",
        "justification_overdue": "Absences unexcused for over a week: {count} days",
        "absence_limit": "No absences left this semester: {subject}",
        "exam_soon_test": "Test within 24 hours: {subject}|Test within 24 hours",
        "exam_soon_quiz": "Quiz within 24 hours: {subject}|Quiz within 24 hours",
        "justification_due": "Absences to excuse: {count} days",
        "low_grade": "Grade {value}: {subject}|Grade {value}",
        "negative_note": "Negative note ({date})",
        "few_absences_left": "Few absences left: {subject} ({count})",
        "unread_message": "Messages unread for 2 days: {count}",
    },
    "pl": {
        "grade_risk": "Zagrożenie oceną: {subject}",
        "subject_attendance": "Frekwencja poniżej 50%: {subject}",
        "justification_overdue": "Nieusprawiedliwione dłużej niż tydzień: {count} dni",
        "absence_limit": "Limit nieobecności wykorzystany: {subject}",
        "exam_soon_test": "Sprawdzian w ciągu 24 godz.: {subject}|Sprawdzian w ciągu 24 godz.",
        "exam_soon_quiz": "Kartkówka w ciągu 24 godz.: {subject}|Kartkówka w ciągu 24 godz.",
        "justification_due": "Do usprawiedliwienia: {count} dni",
        "low_grade": "Ocena {value}: {subject}|Ocena {value}",
        "negative_note": "Uwaga negatywna ({date})",
        "few_absences_left": "Mało nieobecności zostało: {subject} ({count})",
        "unread_message": "Nieprzeczytane od 2 dni wiadomości: {count}",
    },
    "uk": {
        "grade_risk": "Ризик оцінки 1: {subject}",
        "subject_attendance": "Відвідуваність нижче 50%: {subject}",
        "justification_overdue": "Пропуски без пояснення понад тиждень: {count} дн.",
        "absence_limit": "Ліміт пропусків у семестрі вичерпано: {subject}",
        "exam_soon_test": "Контрольна протягом 24 год: {subject}|Контрольна протягом 24 год",
        "exam_soon_quiz": "Самостійна протягом 24 год: {subject}|Самостійна протягом 24 год",
        "justification_due": "Пропуски для пояснення: {count} дн.",
        "low_grade": "Оцінка {value}: {subject}|Оцінка {value}",
        "negative_note": "Негативне зауваження ({date})",
        "few_absences_left": "Залишилось мало пропусків: {subject} ({count})",
        "unread_message": "Непрочитані 2 дні повідомлення: {count}",
    },
    "pt": {
        "grade_risk": "Risco de nota 1: {subject}",
        "subject_attendance": "Assiduidade abaixo de 50%: {subject}",
        "justification_overdue": "Faltas por justificar há mais de uma semana: {count} dias",
        "absence_limit": "Sem faltas disponíveis neste semestre: {subject}",
        "exam_soon_test": "Teste nas próximas 24 h: {subject}|Teste nas próximas 24 h",
        "exam_soon_quiz": "Mini-teste nas próximas 24 h: {subject}|Mini-teste nas próximas 24 h",
        "justification_due": "Faltas por justificar: {count} dias",
        "low_grade": "Nota {value}: {subject}|Nota {value}",
        "negative_note": "Apontamento negativo ({date})",
        "few_absences_left": "Poucas faltas disponíveis: {subject} ({count})",
        "unread_message": "Mensagens por ler há 2 dias: {count}",
    },
    "ru": {
        "grade_risk": "Риск оценки 1: {subject}",
        "subject_attendance": "Посещаемость ниже 50%: {subject}",
        "justification_overdue": "Пропуски без объяснения больше недели: {count} дн.",
        "absence_limit": "Лимит пропусков в семестре исчерпан: {subject}",
        "exam_soon_test": "Контрольная в ближайшие 24 ч: {subject}|Контрольная в ближайшие 24 ч",
        "exam_soon_quiz": "Самостоятельная в ближайшие 24 ч: {subject}|Самостоятельная в ближайшие 24 ч",
        "justification_due": "Пропуски для объяснения: {count} дн.",
        "low_grade": "Оценка {value}: {subject}|Оценка {value}",
        "negative_note": "Отрицательное замечание ({date})",
        "few_absences_left": "Осталось мало пропусков: {subject} ({count})",
        "unread_message": "Непрочитанные 2 дня сообщения: {count}",
    },
    "de": {
        "grade_risk": "Gefahr einer 1: {subject}",
        "subject_attendance": "Anwesenheit unter 50 %: {subject}",
        "justification_overdue": "Über eine Woche unentschuldigt: {count} Tage",
        "absence_limit": "Keine Fehlstunden mehr übrig in diesem Halbjahr: {subject}",
        "exam_soon_test": "Klassenarbeit in 24 Std.: {subject}|Klassenarbeit in 24 Std.",
        "exam_soon_quiz": "Test in 24 Std.: {subject}|Test in 24 Std.",
        "justification_due": "Zu entschuldigen: {count} Tage",
        "low_grade": "Note {value}: {subject}|Note {value}",
        "negative_note": "Negativer Vermerk ({date})",
        "few_absences_left": "Wenige Fehlstunden übrig: {subject} ({count})",
        "unread_message": "Seit 2 Tagen ungelesene Nachrichten: {count}",
    },
    "fr": {
        "grade_risk": "Risque de 1 : {subject}",
        "subject_attendance": "Présence sous 50 % : {subject}",
        "justification_overdue": "Absences non justifiées depuis plus d'une semaine : {count} jours",
        "absence_limit": "Plus d'absences possibles ce semestre : {subject}",
        "exam_soon_test": "Contrôle dans les 24 h : {subject}|Contrôle dans les 24 h",
        "exam_soon_quiz": "Interro dans les 24 h : {subject}|Interro dans les 24 h",
        "justification_due": "Absences à justifier : {count} jours",
        "low_grade": "Note {value} : {subject}|Note {value}",
        "negative_note": "Remarque négative ({date})",
        "few_absences_left": "Peu d'absences restantes : {subject} ({count})",
        "unread_message": "Messages non lus depuis 2 jours : {count}",
    },
}


def _texts(language: str | None) -> dict[str, str]:
    code = (language or "en").split("-")[0].lower()
    return _TEXTS.get(code, _TEXTS["en"])


def reason_text(reason: Reason, language: str | None) -> str:
    texts = _texts(language)
    key = f"exam_soon_{reason.kind or 'test'}" if reason.rule == "exam_soon" else reason.rule
    template = texts.get(key) or _TEXTS["en"][key]
    with_subject, _, without = template.partition("|")
    template = with_subject if reason.subject or not without else without
    day = _day(reason.date)
    return template.format(
        subject=reason.subject or "",
        count=reason.count if reason.count is not None else "",
        value=reason.value or "",
        date=f"{day.day:02d}.{day.month:02d}" if day else "",
    )
