"""The reminder thresholds, and the copy each one sends.

**This is the file to edit.** One class per threshold, one `message()`
each, and nothing else to learn: the query window, phone handling, ids,
batching and queueing are all done for you in logic.py.

To change a threshold's copy, edit its `message()`. What you are handed is
a `Hearing` (see court_db/models.py):

    hearing.case_number      "CR-2026-000101" (may have a trailing space)
    hearing.event_type       "Arraignment"
    hearing.event_datetime   datetime, court-local
    hearing.court_room       "Courtroom 1A", or None when the code has no
                             lookup row -- always handle the None
    hearing.phone_number     as typed by a clerk; you do not need to touch
                             it, the pipeline normalizes and validates it
    hearing.first_name       as typed by a clerk, so never put it in a text
                             directly; use first_name(hearing)
    hearing.party_id         the person; one text per party_id and phone a day
    hearing.case_id, hearing.case_party_id

Helpers format the parts of a hearing the way the copy writes them:
`court_date(hearing)` is "Monday, September 28", `court_time(hearing)` is
"9:30 AM", and `first_name(hearing)` is "James", or None when the database
has no usable name. Return the text to send, or None to send this person
nothing -- that is where per-threshold rules go (an opt-out, a paid case, a
hearing type that should not be texted about).

Three things to know before your copy ships:

  * A reminder is one text per person per phone number per court date.
    Someone with two hearings that day is sent the earlier one's text (the
    query orders by time). Two people sharing a phone each get their own,
    unless the two texts would be identical.
  * The stack deploys with REMINDERS_DRY_RUN set, so nothing is texted.
    Clearing that flag is a deliberate one-line change in cdk_stack.py, to
    be made once the copy is approved. WEBSITE below must be filled in
    first; a test fails otherwise.
  * TrueDialog bills and splits by SMS segment. The texts below run longer
    than one on purpose, and tests/test_reminders.py holds each to its
    segment count. Stick to GSM-7 characters: type apostrophes as ', not
    the curly one a word processor pastes, which re-encodes the whole text
    and more than doubles its segments.
"""

from enum import Enum

from .logic import SenderLogic
from .messages import court_date, court_time, first_name


# Where the copy sends people to check their options. Not decided yet; the
# bracketed placeholder is how the approved copy writes it.
WEBSITE = "[Website]"


class ReminderThreshold(Enum):
    """How far ahead of a hearing a reminder goes out.

    Declared in the order the daily run works through them, counting down,
    matching the standard flow's 7/1 cadence.
    """

    SEVEN_DAYS = 7
    ONE_DAY = 1

    @property
    def days(self) -> int:
        return self.value

    @classmethod
    def parse(cls, value) -> "ReminderThreshold":
        """A threshold from its name ("ONE_DAY") or its day count (1)."""
        if isinstance(value, cls):
            return value
        if isinstance(value, int):
            return cls(value)
        try:
            return cls[str(value).strip().upper()]
        except KeyError:
            raise ValueError(
                f"Unknown reminder threshold {value!r}; expected one of: "
                + ", ".join(threshold.name for threshold in cls)
            ) from None


class SevenDayReminder(SenderLogic):
    """A week out: the first a person hears from us about this hearing.

    This one carries the weight -- it may be the only notice someone gets
    with time to arrange a ride, childcare or a day off work.
    """

    threshold = ReminderThreshold.SEVEN_DAYS

    def message(self, hearing):
        name = first_name(hearing)
        greeting = f"{name}, your" if name else "Your"
        return (
            f"{greeting} court date is {court_date(hearing)} "
            f"{court_time(hearing)} at Atlanta Muni Court. "
            f"Resolve the ticket before then (check options at {WEBSITE}) "
            "or go to court that day to avoid an arrest warrant, driver's "
            "license suspension & increased fines. "
            "Questions: call the court at 404-954-7914."
        )


class OneDayReminder(SenderLogic):
    """The day before: short, specific, and about tomorrow."""

    threshold = ReminderThreshold.ONE_DAY

    def message(self, hearing):
        time = court_time(hearing)
        return (
            f"Final reminder: You have court tomorrow at {time}. "
            f"Resolve the ticket before then (check options: {WEBSITE}) "
            "or go to court tomorrow at 150 Garnett St. SW, Atlanta. "
            f"What's your plan to arrive by {time}? Write it out now. "
            "Resolve before or appear in court tomorrow to avoid a warrant, "
            "driver's license suspension & increased fines. "
            "Questions: 404-954-7914."
        )


_SENDERS = {
    ReminderThreshold.SEVEN_DAYS: SevenDayReminder,
    ReminderThreshold.ONE_DAY: OneDayReminder,
}


def sender_for(threshold, **kwargs) -> SenderLogic:
    """The SenderLogic for one threshold, named however it arrived."""
    return _SENDERS[ReminderThreshold.parse(threshold)](**kwargs)


def every_sender(**kwargs) -> list[SenderLogic]:
    """One sender per threshold, in the order the daily run uses."""
    return [sender_for(threshold, **kwargs) for threshold in ReminderThreshold]
