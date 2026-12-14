"""The producer end: query, generate, send, and the ids that make it safe."""

import json
import math
from datetime import datetime

import pytest

import message_sender
from court_db import Hearing
from reminders import (
    DryRunOutbox,
    Outbox,
    ReminderThreshold,
    SenderLogic,
    SevenDayReminder,
    court_date,
    court_time,
    every_sender,
    first_name,
    outbox,
    reminder_id,
    sender_for,
)


def hearing(**overrides) -> Hearing:
    fields = {
        "case_id": 1,
        "case_party_id": 2,
        "case_number": "CR-2026-000101",
        "event_type": "Arraignment",
        "event_datetime": datetime(2026, 9, 20, 9, 0),
        "court_room": "Courtroom 1A",
        "phone_type": "CELL",
        "phone_number": "(404) 555-0101",
        "first_name": "Alice",
        "party_id": 10,
    }
    return Hearing(**{**fields, **overrides})


class FakeRepository:
    def __init__(self, hearings=None):
        self.hearings = [hearing()] if hearings is None else hearings
        self.asked_for = []

    def upcoming_hearings(self, days_ahead=7):
        self.asked_for.append(days_ahead)
        return self.hearings


class FakeSqs:
    """Accepts every entry unless its body names one to fail."""

    def __init__(self, fail_ids=()):
        self.batches = []
        self._fail_ids = set(fail_ids)

    def send_message_batch(self, QueueUrl, Entries):  # noqa: N803 - boto3 casing
        self.batches.append(Entries)
        successful, failed = [], []
        for entry in Entries:
            body = json.loads(entry["MessageBody"])
            target = failed if body["reminder_id"] in self._fail_ids else successful
            target.append({"Id": entry["Id"], "Code": "InternalError"})
        return {"Successful": successful, "Failed": failed}


def sender(hearings=None, **kwargs):
    return SevenDayReminder(
        repository=FakeRepository(hearings), outbox=DryRunOutbox(), **kwargs
    )


# ------------------------------------------------------------- thresholds


def test_each_threshold_knows_how_many_days_out_it_is():
    assert ReminderThreshold.SEVEN_DAYS.days == 7
    assert ReminderThreshold.ONE_DAY.days == 1


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("ONE_DAY", ReminderThreshold.ONE_DAY),
        ("one_day", ReminderThreshold.ONE_DAY),
        (7, ReminderThreshold.SEVEN_DAYS),
        (ReminderThreshold.ONE_DAY, ReminderThreshold.ONE_DAY),
    ],
)
def test_a_threshold_can_be_named_by_name_or_by_days(value, expected):
    assert ReminderThreshold.parse(value) is expected


def test_an_unknown_threshold_says_what_the_choices_are():
    with pytest.raises(ValueError, match="SEVEN_DAYS"):
        ReminderThreshold.parse("TWO_DAYS")


def test_the_daily_run_counts_down_from_seven():
    assert [s.days for s in every_sender()] == [7, 1]
    assert [s.label for s in every_sender()] == ["SEVEN_DAYS", "ONE_DAY"]


def test_a_sender_without_a_threshold_still_works_from_days_alone():
    ad_hoc = SenderLogic(days=5, repository=FakeRepository(), outbox=DryRunOutbox())
    assert ad_hoc.label == "DAY_5"
    assert ad_hoc.query() and ad_hoc.repository.asked_for == [5]


def test_the_base_class_refuses_to_guess_a_window():
    with pytest.raises(ValueError, match="days="):
        SenderLogic()


# ------------------------------------------------------------------ query


def test_each_threshold_queries_its_own_window():
    for threshold in ReminderThreshold:
        repository = FakeRepository()
        sender_for(threshold, repository=repository, outbox=DryRunOutbox()).query()
        assert repository.asked_for == [threshold.days]


# --------------------------------------------------------------- generate


def test_a_generated_message_is_addressed_in_e164():
    (message,) = sender().generate()
    assert message.to == "+14045550101"
    assert message.message
    assert message.reminder_id.startswith("SEVEN_DAYS:")


def test_a_hearing_with_an_unusable_number_is_dropped_not_queued():
    """Left in, each of these would burn three delivery attempts and land in
    the dead letter queue."""
    hearings = [hearing(), hearing(case_party_id=3, phone_number="none on file")]
    messages, skipped = sender(hearings)._plan()
    assert [m.to for m in messages] == ["+14045550101"]
    assert skipped == {"unusable_phone": 1}


def test_a_threshold_can_decline_to_text_about_a_hearing():
    class Quiet(SevenDayReminder):
        def message(self, hearing):
            return None if hearing.event_type == "Arraignment" else "text"

    messages, skipped = Quiet(
        repository=FakeRepository([hearing(), hearing(event_type="Trial")]),
        outbox=DryRunOutbox(),
    )._plan()
    assert len(messages) == 1
    assert skipped == {"no_message": 1}


def test_generate_accepts_hearings_from_an_earlier_query():
    one = sender()
    assert len(one.generate(one.query())) == 1


# ------------------------------------------------------------------- copy

# GSM 03.38's basic character set. A text made only of these is billed at
# 160 characters a segment; one character outside it, such as a curly
# apostrophe pasted from a word processor, re-encodes the whole text at 70.
GSM_7 = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)


# The characters GSM 03.38 does carry but charges double for.
GSM_7_EXTENDED = set("^{}\\[~]|€")


def copy_for(threshold, when, **overrides) -> str:
    """The text one threshold sends about a hearing at `when`."""
    (message,) = sender_for(
        threshold,
        repository=FakeRepository([hearing(event_datetime=when, **overrides)]),
        outbox=DryRunOutbox(),
    ).generate()
    return message.message


@pytest.mark.parametrize(
    ("threshold", "expected"),
    [
        (
            ReminderThreshold.SEVEN_DAYS,
            "Alice, your court date is Monday, September 28 9:30 AM at Atlanta "
            "Muni Court. Resolve the ticket before then (check options at "
            "[Website]) or go to court that day to avoid an arrest warrant, "
            "driver's license suspension & increased fines. Questions: call the "
            "court at 404-954-7914.",
        ),
        (
            ReminderThreshold.ONE_DAY,
            "Final reminder: You have court tomorrow at 9:30 AM. Resolve the "
            "ticket before then (check options: [Website]) or go to court "
            "tomorrow at 150 Garnett St. SW, Atlanta. What's your plan to "
            "arrive by 9:30 AM? Write it out now. Resolve before or appear in "
            "court tomorrow to avoid a warrant, driver's license suspension & "
            "increased fines. Questions: 404-954-7914.",
        ),
    ],
)
def test_each_threshold_sends_its_own_copy(threshold, expected):
    """The wording from issue #52, with straight apostrophes."""
    assert copy_for(threshold, datetime(2026, 9, 28, 9, 30)) == expected


def test_the_seven_day_text_drops_the_greeting_without_a_usable_name():
    text = copy_for(
        ReminderThreshold.SEVEN_DAYS, datetime(2026, 9, 28, 9, 30), first_name="FNU"
    )
    assert text.startswith("Your court date is Monday, September 28 9:30 AM ")


@pytest.mark.parametrize(
    ("stored", "greeted"),
    [
        ("Alice", "Alice"),
        ("JAMES", "James"),
        ("priya", "Priya"),
        (" Aisha", "Aisha"),
        ("ROBERT LEE", "Robert"),
        ("VICTOR M", "Victor"),
        ("DeShawn", "DeShawn"),
        ("MARY-JANE", "Mary-Jane"),
        ("D\u2019ANDRE", "D'Andre"),
        ("JOÃO", "João"),
    ],
)
def test_a_name_is_tidied_before_it_greets_anyone(stored, greeted):
    assert first_name(hearing(first_name=stored)) == greeted


@pytest.mark.parametrize(
    "stored",
    [None, "", "   ", "FNU", "fnu", "UNKNOWN", "JosÃ©", "J", "J.", "DOE, JANE", "N/A"],
)
def test_a_name_that_does_not_read_as_one_is_left_out(stored):
    """Each of these appears in the fixtures or is a likely clerk entry."""
    assert first_name(hearing(first_name=stored)) is None


@pytest.mark.parametrize(
    ("when", "written"),
    [
        (datetime(2026, 10, 5, 0, 0), "12:00 AM"),
        (datetime(2026, 10, 5, 9, 5), "9:05 AM"),
        (datetime(2026, 10, 5, 12, 0), "12:00 PM"),
        (datetime(2026, 10, 5, 14, 30), "2:30 PM"),
        ("2026-10-05 14:30:00", "2:30 PM"),
    ],
)
def test_a_court_time_is_written_on_the_twelve_hour_clock(when, written):
    assert court_time(hearing(event_datetime=when)) == written


@pytest.mark.parametrize("when", [datetime(2026, 10, 5, 14, 30), "2026-10-05 14:30:00"])
def test_a_court_date_is_written_the_way_a_person_says_it(when):
    """Weekday and month spelled out, no leading zero, no year, no time.
    The string is what a driver might hand back instead of a datetime."""
    assert court_date(hearing(event_datetime=when)) == "Monday, October 5"


def sms_segments(text: str) -> int:
    """How many segments a GSM-7 text is billed as."""
    units = len(text) + sum(character in GSM_7_EXTENDED for character in text)
    return 1 if units <= 160 else math.ceil(units / 153)


@pytest.mark.parametrize(
    ("threshold", "segments"),
    [(ReminderThreshold.SEVEN_DAYS, 2), (ReminderThreshold.ONE_DAY, 3)],
)
def test_each_threshold_stays_within_its_sms_segments(threshold, segments):
    """TrueDialog bills and splits by segment. Wednesday, September 30 at
    12:30 PM is the longest date and time the copy can carry."""
    text = copy_for(
        threshold, datetime(2026, 9, 30, 12, 30), first_name="Christopherson"
    )
    extra = set(text) - GSM_7 - GSM_7_EXTENDED
    assert not extra, extra
    assert sms_segments(text) <= segments


# ------------------------------------------------------------ reminder ids


def test_the_same_reminder_gets_the_same_id_every_run():
    """What makes re-running a day a no-op at the sender."""
    assert sender().generate()[0].reminder_id == sender().generate()[0].reminder_id


def test_each_threshold_gets_its_own_id_for_one_hearing():
    ids = {
        sender_for(threshold, repository=FakeRepository(), outbox=DryRunOutbox())
        .generate()[0]
        .reminder_id
        for threshold in ReminderThreshold
    }
    assert len(ids) == 2


def test_two_numbers_on_one_hearing_are_two_reminders():
    """Same party, same hearing, two cell numbers: both get the text."""
    messages = sender([hearing(), hearing(phone_number="404-555-0199")]).generate()
    assert len({m.reminder_id for m in messages}) == 2


def test_one_number_stored_two_ways_is_texted_once():
    """The query returns a row per phone row and its DISTINCT cannot collapse
    a format variant (ADR 002). Leaving it to the sender's log would text this
    person twice wherever that log is not configured."""
    messages, skipped = sender(
        [hearing(), hearing(phone_number="(404) 555.0101")]
    )._plan()

    assert len(messages) == 1
    assert skipped == {"duplicate": 1}


def test_a_number_with_two_hearings_on_one_day_gets_one_text():
    """One person with two cases in court the same day gets one text."""
    morning = hearing(event_datetime=datetime(2026, 9, 28, 9, 0))
    afternoon = hearing(
        case_id=5,
        case_party_id=6,
        case_number="CR-2026-000105",
        event_datetime=datetime(2026, 9, 28, 14, 0),
    )
    messages, skipped = sender([morning, afternoon])._plan()

    assert len(messages) == 1
    assert skipped == {"duplicate": 1}


def test_the_one_text_for_a_day_carries_the_earlier_time():
    """The query orders by time, and arriving for the first one is what
    matters."""
    messages = sender(
        [
            hearing(event_datetime=datetime(2026, 9, 28, 9, 0)),
            hearing(case_id=5, event_datetime=datetime(2026, 9, 28, 14, 0)),
        ]
    ).generate()

    assert ["9:00 AM" in m.message for m in messages] == [True]


def test_two_people_sharing_a_phone_are_each_told_about_their_hearing():
    """The seven-day text greets by name, so one text for the phone would
    leave the second person out."""
    messages = sender(
        [hearing(), hearing(case_id=5, case_party_id=6, party_id=11, first_name="Ben")]
    ).generate()

    assert [m.message.split(",")[0] for m in messages] == ["Alice", "Ben"]
    assert len({m.reminder_id for m in messages}) == 2


@pytest.mark.parametrize("threshold", list(ReminderThreshold))
@pytest.mark.parametrize("name", ["James", "FNU"])
def test_people_who_cannot_be_told_apart_by_name_are_still_both_texted(threshold, name):
    """Two people on one phone, due at different times, who share a first
    name or both have none."""
    morning = hearing(first_name=name, event_datetime=datetime(2026, 9, 28, 9, 0))
    afternoon = hearing(
        case_id=5,
        case_party_id=6,
        party_id=11,
        first_name=name,
        event_datetime=datetime(2026, 9, 28, 14, 0),
    )
    messages = sender_for(
        threshold,
        repository=FakeRepository([morning, afternoon]),
        outbox=DryRunOutbox(),
    ).generate()

    assert ["9:00 AM" in messages[0].message, "2:00 PM" in messages[1].message] == [
        True,
        True,
    ]
    assert len({m.reminder_id for m in messages}) == 2


def test_one_phone_is_never_sent_the_same_words_twice():
    """The day-before text names nobody, so two people due at the same time
    would get identical texts."""
    ben = hearing(case_id=5, case_party_id=6, party_id=11, first_name="Ben")
    people = [hearing(), ben]
    messages, skipped = sender_for(
        "ONE_DAY", repository=FakeRepository(people), outbox=DryRunOutbox()
    )._plan()

    assert len(messages) == 1
    assert skipped == {"duplicate": 1}


def test_each_court_date_gets_its_own_id():
    """Someone in court on consecutive days hears about each, so the second
    day's reminder must not look like a repeat of the first."""
    monday, tuesday = (
        reminder_id("SEVEN_DAYS", hearing(event_datetime=day), "+14045550101")
        for day in (datetime(2026, 9, 28), datetime(2026, 9, 29))
    )
    assert monday != tuesday


def test_an_id_carries_no_phone_number():
    """The sender prints this id when it suppresses a duplicate, and
    CloudWatch keeps logs for years."""
    generated = reminder_id("ONE_DAY", hearing(), "+14045550101")
    assert "4045550101" not in generated
    assert "5550101" not in generated
    assert "alice" not in generated.casefold()


# ------------------------------------------------------------------- send


def test_send_generates_the_messages_when_it_is_not_given_any():
    assert sender().send()["dry_run"] is True


def test_a_dry_run_queues_nothing_and_shows_what_it_would_have_sent():
    result = sender().send()
    assert result["queued"] == 0
    assert [m["to"] for m in result["would_send"]] == ["+14045550101"]


def test_messages_are_queued_in_batches_of_ten():
    hearings = [
        hearing(case_party_id=n, phone_number=f"404-555-{n:04d}") for n in range(23)
    ]
    client = FakeSqs()
    result = SevenDayReminder(
        repository=FakeRepository(hearings),
        outbox=Outbox("https://queue", client=client),
    ).send()
    assert [len(batch) for batch in client.batches] == [10, 10, 3]
    assert result == {"queued": 23, "failed": [], "dry_run": False}


def test_one_rejected_message_does_not_stop_the_others():
    rejected = sender().generate()[0].reminder_id
    hearings = [hearing(), hearing(case_party_id=3, phone_number="404-555-0103")]
    client = FakeSqs(fail_ids=[rejected])
    result = SevenDayReminder(
        repository=FakeRepository(hearings),
        outbox=Outbox("https://queue", client=client),
    ).send()
    assert result["queued"] == 1
    assert result["failed"] == [rejected]


def test_a_queued_body_is_one_the_text_sender_accepts():
    """The producer and the consumer agree on the message shape. Asserted
    against the sender's own parser so the two cannot drift apart."""
    (message,) = sender().generate()
    record = {"body": json.dumps(message.as_queue_body())}
    parsed = message_sender._queue_request(record)
    assert parsed["to"] == message.to
    assert parsed["message"] == message.message
    assert parsed["reminder_id"] == message.reminder_id


# ---------------------------------------------------------------- the run


def test_a_run_reports_what_it_did():
    summary = sender([hearing(), hearing(phone_number="")]).run()
    assert summary["threshold"] == "SEVEN_DAYS"
    assert summary["days"] == 7
    assert summary["hearings"] == 2
    assert summary["messages"] == 1
    assert summary["skipped"] == {"unusable_phone": 1}
    assert summary["queued"] == 0 and summary["dry_run"] is True


# --------------------------------------------------------- outbox factory


def test_nothing_is_queued_until_a_queue_is_configured():
    assert isinstance(outbox({}), DryRunOutbox)


def test_the_dry_run_flag_wins_over_a_configured_queue():
    environ = {"OUTBOX_QUEUE_URL": "https://queue", "REMINDERS_DRY_RUN": "true"}
    assert isinstance(outbox(environ), DryRunOutbox)


def test_a_configured_queue_without_the_flag_really_sends():
    environ = {"OUTBOX_QUEUE_URL": "https://queue", "REMINDERS_DRY_RUN": "false"}
    assert isinstance(outbox(environ), Outbox)
