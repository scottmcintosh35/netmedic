"""Dates in the time zone that the administrator chose; without a choice, in the server's own."""
import datetime
import time

from . import settings


def zone():
    name = settings.current()["timezone"]
    if name:
        try:
            import zoneinfo                                # Python 3.9 and later; before that the server's zone is used
            return zoneinfo.ZoneInfo(name)
        except (ImportError, OSError, ValueError, LookupError):
            pass
    return None


def parts(seconds):
    """The local date and time of a moment."""
    return datetime.datetime.fromtimestamp(seconds, zone())


def moment(year, month, day, hour=0, minute=0):
    """The moment of a local date and time. Day and month may be out of range, as in "the 32nd"."""
    month -= 1
    year, month = year + month // 12, month % 12 + 1
    date = datetime.date(year, month, 1) + datetime.timedelta(days=day - 1)
    local = datetime.datetime(date.year, date.month, date.day, hour, minute, tzinfo=zone())
    return local.timestamp()


def zone_name(seconds=None):
    return settings.current()["timezone"] if zone() else time.strftime("%Z", time.localtime(seconds))
