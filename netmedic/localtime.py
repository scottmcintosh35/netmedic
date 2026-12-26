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


def offset(seconds):
    """How many seconds the local time is ahead of UTC at a moment."""
    d = parts(seconds)
    return (d if d.tzinfo else d.astimezone()).utcoffset().total_seconds()


def moment(year, month, day, hour=0, minute=0):
    """The moment of a local date and time. Day and month may be out of range, as in "the 32nd"."""
    month -= 1
    year, month = year + month // 12, month % 12 + 1
    date = datetime.date(year, month, 1) + datetime.timedelta(days=day - 1)
    local = datetime.datetime(date.year, date.month, date.day, hour, minute, tzinfo=zone())
    return local.timestamp()


def zone_name(seconds=None):
    return settings.current()["timezone"] if zone() else time.strftime("%Z", time.localtime(seconds))


def lasting(seconds):
    """How long something lasted, for a reader: 45 seconds, 12 min, 3 h 20 min, 2 days 4 h."""
    s = int(round(seconds))
    if s < 60:
        return "%d second%s" % (s, "" if s == 1 else "s")
    if s < 3600:
        return "%d min" % round(s / 60.0)
    if s < 86400:
        return "%d h" % (s // 3600) + (" %d min" % (s % 3600 // 60) if s % 3600 >= 60 else "")
    return "%d day%s" % (s // 86400, "" if s < 172800 else "s") + (" %d h" % (s % 86400 // 3600) if s % 86400 >= 3600 else "")
