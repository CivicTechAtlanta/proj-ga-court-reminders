"""What one reminder looks like on its way to the outbox queue.

A ReminderMessage carries exactly the JSON the text sender accepts, by
either of its two routes (the outbox queue or its function URL):

    {"to": "+14045550142", "message": "...", "reminder_id": "..."}

The reminder_id is the part of this module worth reading twice. The sender
keeps a log of the ids it has already texted and skips a repeat, so the id
is what makes the daily run safe to repeat: a retry, a redelivery, or a
second run on the same day re-queues the same ids and the sender drops
them. Get the id wrong and the system either texts people twice or, worse,
suppresses a reminder that should have gone out.
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime

from truedialog import normalize_us_phone


# What a clerk types when there is no first name to give.
_NO_NAME = {"FNU", "LNU", "NFN", "UNK", "UNKNOWN"}
# "Ã©" and the like: UTF-8 that something upstream read as Latin-1.
_MOJIBAKE = re.compile("Ã[\u0080-\u00bf]|\ufffd")


@dataclass(frozen=True)
class ReminderMessage:
    """One text, addressed and ready for the queue."""

    to: str
    message: str
    reminder_id: str

    def as_queue_body(self) -> dict:
        """The message body the sender parses off the queue."""
        return {
            "to": self.to,
            "message": self.message,
            "reminder_id": self.reminder_id,
        }


def recipient(hearing) -> str:
    """The hearing's phone number in E.164, or raise ValueError.

    The court database holds numbers as people typed them, including
    extensions, truncated entries and placeholder text (see ADR 002), so
    some rows have no usable number at all. Normalizing here keeps those
    out of the queue: left in, each one would burn three delivery attempts
    before landing in the dead letter queue.
    """
    return normalize_us_phone(hearing.phone_number)


def court_date(hearing) -> str:
    """The hearing's day as the copy writes it: "Monday, September 28".

    The weekday is what a person plans a ride or a day off around; the year
    is left off because no reminder goes out more than a week ahead.
    """
    day = _court_day(hearing.event_datetime)
    # day.day rather than %d, which would print "October 05"; the
    # unpadded %-d is not portable.
    return f"{day:%A, %B} {day.day}"


def court_time(hearing) -> str:
    """The hearing's start as the copy writes it, court-local: "9:30 AM"."""
    when = _court_datetime(hearing.event_datetime)
    # The hour by hand, for the same reason as the day above.
    return f"{when.hour % 12 or 12}:{when:%M %p}"


def first_name(hearing) -> str | None:
    """The name to greet someone by, or None to greet them without one.

    The court database holds names as people typed them (see ADR 002):
    in all capitals, padded with spaces, with a middle name or initial in
    the same field, "FNU" where nobody knew it, or garbled by an encoding
    mistake. A text that opens "Fnu," or "JosÃ©," is worse than one that
    opens without a name, so only the first word is used, and only when it
    reads as a name.

    Accents are kept as typed. One outside the SMS basic character set
    (the "í" in "María") makes that text cost more segments.
    """
    words = (hearing.first_name or "").split()
    if not words:
        return None
    name = words[0].replace("\u2019", "'")
    if (
        len(name) < 2
        or name.upper() in _NO_NAME
        or _MOJIBAKE.search(name)
        or not name.replace("'", "").replace("-", "").isalpha()
    ):
        return None
    # Only re-case a name typed all one way; "DeShawn" is left as it is.
    return name.title() if name.isupper() or name.islower() else name


def reminder_id(label: str, hearing, to: str) -> str:
    """A stable id for "this reminder, for this court date, to this person".

    Stable across runs, so re-running a day is a no-op at the sender.
    Distinct per threshold, because one person gets both a seven-day and a
    one-day text about the same hearing. Distinct per number, so a party
    with two cell numbers on file is reached on both, while the same number
    stored in two formats (which DISTINCT cannot collapse) is texted once.

    Distinct per court date and per person, but not per hearing. One person
    with two cases on one day gets one text, carrying the earlier time. Two
    people sharing a phone each have an id, so the second is not dropped for
    the first (the pipeline still collapses them when their texts would be
    word for word the same). A person is the court's PartyID, not a name:
    two people on one phone can share a first name, or both have none.
    Someone in court on consecutive days still hears about each.

    The number and PartyID are hashed rather than included. The sender
    prints this id when it suppresses a duplicate, CloudWatch keeps logs for
    years, and a phone number ties a person to a court case.
    """
    day = _court_day(hearing.event_datetime)
    return f"{label}:{day:%Y%m%d}:{_tag(f'{to}|{hearing.party_id}')}"


def _court_day(event_datetime) -> date:
    """The calendar day a hearing falls on, court-local like the query."""
    return _court_datetime(event_datetime).date()


def _court_datetime(event_datetime) -> datetime:
    if isinstance(event_datetime, datetime):
        return event_datetime
    # A driver that hands back a string still has to produce a stable id.
    return datetime.fromisoformat(str(event_datetime))


def _tag(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:8]
