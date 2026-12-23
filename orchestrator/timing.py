"""How long each step took, read from what the ledger already records.

No table or event of its own: the seconds sit in the payload of events
Relay writes anyway. A step's verdict event carries the time from its
dispatch to its report being written; a time-limit stop carries how long
the role ran; a Security step adopted from a run beside the Reviewer
carries that run's time. The files backend keeps no events, so it has none.
"""

import db
from settings import _sqlite_enabled, get_db_connection


def _whole_seconds(value) -> int | None:
    # Python: bool is a kind of int, so it is ruled out by name.
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def step_durations(task_id: str, config: dict) -> dict[int, int]:
    """Seconds each step took, by step number, for the steps Relay has a
    time for. Where a step has more than one, the adopted run's time wins,
    then the first verdict's, then a time-limit stop's."""
    if not _sqlite_enabled(config):
        return {}
    adopted, verdicts, stops = {}, {}, {}
    for event in db.get_events(get_db_connection(), task_id):
        payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = event["event_type"]
        if kind == db.EVENT_PARALLEL_GATE and payload.get("what") == "adopted":
            step, seconds = payload.get("step"), _whole_seconds(payload.get("duration_seconds"))
            if isinstance(step, int) and seconds is not None:
                adopted[step] = seconds
        elif kind == db.EVENT_VERDICT_RECORDED:
            seconds = _whole_seconds(payload.get("duration_seconds"))
            if isinstance(event["step"], int) and seconds is not None:
                verdicts.setdefault(event["step"], seconds)
        elif kind == db.EVENT_TIME_LIMIT_STOP:
            seconds = _whole_seconds(payload.get("ran_seconds"))
            if isinstance(event["step"], int) and seconds is not None:
                stops[event["step"]] = seconds
    return {**stops, **verdicts, **adopted}


def seconds_by_phase(history, durations: dict[int, int]) -> dict[str, int]:
    """The timed steps' seconds added up per phase, in the order each phase
    first ran."""
    totals: dict[str, int] = {}
    for entry in history or []:
        if (not isinstance(entry, dict) or not isinstance(entry.get("step"), int)
                or entry["step"] not in durations):
            continue
        phase = str(entry.get("phase"))
        totals[phase] = totals.get(phase, 0) + durations[entry["step"]]
    return totals


def in_words(seconds: int) -> str:
    """"45 s", "12 min" or "2 h 5 min"."""
    if seconds < 60:
        return f"{seconds} s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"
