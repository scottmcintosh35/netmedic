"""How much of the time something was available. The pages, the reports, the calendar and the comparisons all count here, so they cannot disagree.

* Only time counts in which somebody watched. What nobody watched is neither good nor bad: it is missing, and the pages say how much is missing.
* Planned maintenance does not count. An outage that began in it and went on afterwards counts from the end of the maintenance.
* Every second counts once, however many tests, parts or interruptions there were in it.
* 100 % only when nothing at all was missing.
"""
ENOUGH = 0.5                                           # the share of a day that must have been watched to say that it was good


def join(spans):
    """Sorted spans without overlaps."""
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def length(spans):
    """Seconds of joined spans."""
    return sum(b - a for a, b in spans)


def common(a, b):
    """The pieces that are in both lists of spans."""
    a, b, out, i, k = join(a), join(b), [], 0, 0
    while i < len(a) and k < len(b):
        start, end = max(a[i][0], b[k][0]), min(a[i][1], b[k][1])
        if end > start:
            out.append([start, end])
        if a[i][1] < b[k][1]:
            i += 1
        else:
            k += 1
    return out


def percent(watched, down):
    """Of two numbers of seconds. None: nobody watched. Rounded down, so that 100 means that nothing at all was missing."""
    if not watched:
        return None
    return 100.0 if not down else max(0.0, min(99.999, int(100000 * (1 - min(1.0, float(down) / watched))) / 1000.0))


def availability(watched, downs):
    """(percent or None, seconds watched, seconds down). watched: outside maintenance."""
    watched = join(watched)
    seen, down = float(length(watched)), float(length(common(watched, downs)))
    return percent(seen, down), seen, down


def share(watched, possible):
    """The part of the time that was watched, from 0 to 1. None: there was no time yet."""
    return None if possible <= 0 else round(min(1.0, float(watched) / possible), 4)


def enough(watched, possible):
    return possible > 0 and watched >= ENOUGH * possible
