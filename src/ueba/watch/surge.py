"""Hour-by-hour state of the watch list: consecutive USB days and a recent career-site surge against the user's norm.

Every flag at hour h uses only events with ts <= h.
"""
import numpy as np


class SurgeState:
    def __init__(self, params: dict, users: int, days: int):
        self.win, self.ratio = int(params["surge_window_days"]), float(params["surge_ratio"])
        self.lookback, self.min_hist = int(params["surge_lookback_days"]), int(params["surge_min_history_days"])
        self.run = int(params["usb_run_days"])
        self.career = np.zeros((users, days))
        self.usb = np.zeros((users, days))
        self.surged = np.zeros((users, days), dtype=bool)
        self.usual = np.zeros((users, days))                      # own expected window count, for the list entry
        self._day, self._before = None, None

    def step(self, d: int, career: np.ndarray, usb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Add this hour's counts for day d; return (usb on each of the last `run` days, surge in the lookback)."""
        self.career[:, d] += np.nan_to_num(career)
        self.usb[:, d] += np.nan_to_num(usb)
        start = d - self.win + 1                                 # first day of the current window
        if start >= self.min_hist:
            if d != self._day:
                self._day, self._before = d, self.career[:, :start].sum(1)
            now = self.career[:, start:d + 1].sum(1)
            own = self._before / start * self.win
            self.usual[:, d] = own
            self.surged[:, d] |= (now > 0) & ((now + 1) / (own + 1) >= self.ratio)
        recent = self.surged[:, max(0, d - self.lookback + 1):d + 1].any(1)
        if d < self.run - 1:
            return np.zeros(len(recent), dtype=bool), recent
        return (self.usb[:, d - self.run + 1:d + 1] > 0).all(1), recent
