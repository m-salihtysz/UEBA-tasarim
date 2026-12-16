"""Demo replay cursor over the stored replay: start / pause / resume / seek, with speed 1x (1 event-hour per system
second), 10x, 50x or max (jump to the end). The scoring itself ran offline (`ueba replay`); the dashboard walks the stored
decisions along the event clock."""
import time
from datetime import datetime, timedelta

SPEEDS = {"1x": 1.0, "10x": 10.0, "50x": 50.0, "max": float("inf")}


def _bounds(repo) -> tuple[datetime, datetime]:
    st = repo.get_replay()
    end = datetime.fromisoformat(str(st.get("last_event_time", "2011-05-17 23:00:00")))
    start = datetime.fromisoformat(str(st.get("demo_start", "2011-01-01 00:00:00")))
    return start, end


def current(repo) -> dict:
    st = repo.get_replay()
    start, end = _bounds(repo)
    cur = datetime.fromisoformat(st["demo_cursor"]) if st.get("demo_cursor") else start
    running, speed = bool(st.get("demo_running", False)), st.get("demo_speed", "1x")
    if running:
        elapsed = time.time() - float(st.get("demo_anchor", time.time()))
        cur = end if SPEEDS[speed] == float("inf") else min(end, cur + timedelta(hours=elapsed * SPEEDS[speed]))
    return {"event_time": cur.isoformat(sep=" "), "system_time": datetime.now().isoformat(sep=" ", timespec="seconds"),
            "running": running and cur < end, "speed": speed, "start": start.isoformat(sep=" "), "end": end.isoformat(sep=" ")}


def _set(repo, cursor: datetime, running: bool, speed: str | None = None) -> dict:
    repo.set_replay("demo_cursor", cursor.isoformat(sep=" "))
    repo.set_replay("demo_running", running)
    repo.set_replay("demo_anchor", time.time())
    if speed:
        repo.set_replay("demo_speed", speed)
    repo.commit()
    return current(repo)


def start(repo, speed: str = "1x") -> dict:
    if speed not in SPEEDS:
        raise ValueError(f"speed must be one of {list(SPEEDS)}")
    return _set(repo, _bounds(repo)[0], True, speed)


def pause(repo) -> dict:
    c = current(repo)
    return _set(repo, datetime.fromisoformat(c["event_time"]), False)


def resume(repo, speed: str | None = None) -> dict:
    if speed and speed not in SPEEDS:
        raise ValueError(f"speed must be one of {list(SPEEDS)}")
    c = current(repo)
    return _set(repo, datetime.fromisoformat(c["event_time"]), True, speed)


def seek(repo, to: str) -> dict:
    start_, end = _bounds(repo)
    t = min(max(datetime.fromisoformat(to), start_), end)
    c = current(repo)
    return _set(repo, t, bool(c["running"]))
