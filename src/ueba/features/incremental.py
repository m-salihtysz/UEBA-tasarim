"""Incremental (event-by-event) feature engine. Same definitions as features.batch; used by live replay.

Events must be fed in (ts, channel rank, id) order. State that the batch version derives from 'days < d'
(personal hours, usual/shared PCs) is folded when the first event of a new day arrives.
"""
import json
from collections import defaultdict, deque
from datetime import datetime, timedelta

import numpy as np

from ueba.features.spec import (BUCKETS, CHANNEL_RANK, default_bounds, load_categories, personal_bounds,
                                signal_categories, usual_mask)

HOUR = timedelta(hours=1)


def bucket_of(ts: datetime) -> datetime:
    """Ceil to the full hour: an event at exactly h:00:00 belongs to bucket h."""
    floor = ts.replace(minute=0, second=0, microsecond=0)
    return floor if ts == floor else floor + HOUR


def sort_key(e: dict):
    return (e["ts"], CHANNEL_RANK[e["channel"]], e["id"])


class FeatureEngine:
    def __init__(self, cfg: dict, d0, categories: dict | None = None):
        p = cfg["features"]
        self.p, self.d0 = p, d0
        self._pct = tuple(p["offhours_percentiles"])
        self.upcs = defaultdict(set)
        self.default = default_bounds(cfg)
        self.cap = timedelta(hours=p["session_max_hours"])
        self.cur_di = None
        self.hist = defaultdict(lambda: np.zeros(24, dtype=np.int64))        # completed days
        self.today_hist = defaultdict(lambda: np.zeros(24, dtype=np.int64))
        self.first_logon_di = {}                                             # first day with a bounds event
        self.bounds_types = set(p["bounds_events"])
        self.tot_days = defaultdict(int)
        self.today_logon = set()
        self.pcdays = defaultdict(lambda: defaultdict(int))                  # user -> pc -> completed days
        self.today_pcs = defaultdict(set)
        self.pc_users = defaultdict(set)                                     # completed-day users per pc
        self.usual, self.ucount, self.elig3, self.shared = {}, defaultdict(int), {}, set()
        self.sess = defaultdict(lambda: deque(maxlen=8))                     # (u, pc) -> [(ts, type)]
        self.dev_last = {}
        self.seen_dom, self.seen_rcpt = defaultdict(set), defaultdict(set)
        self.events = defaultdict(deque)                                     # u -> (bucket, flags, pc|None)
        self.first_bucket = {}
        self.cats = load_categories(cfg) if categories is None else categories
        self.sig = signal_categories(cfg)
        self.seen_pcs = defaultdict(set)

    # --- day folding -------------------------------------------------------------------------
    def _fold(self, new_di: int) -> None:
        if self.cur_di is not None:
            for u in self.today_logon:
                self.tot_days[u] += 1
            for u, th in self.today_hist.items():
                self.hist[u] += th
            for u, pcs in self.today_pcs.items():
                for pc in pcs:
                    self.pcdays[u][pc] += 1
                    self.pc_users[pc].add(u)
            self.today_hist.clear(); self.today_logon.clear(); self.today_pcs.clear()
        self.cur_di = new_di
        self.usual, self.ucount, self.elig3 = {}, defaultdict(int), {}
        for u in set(self.tot_days):
            tot = self.tot_days[u]
            us = {pc for pc, n in self.pcdays[u].items() if usual_mask(n, tot, self.p["usual_pc_share_pct"])}
            self.usual[u] = us
            for pc in us:
                self.ucount[pc] += 1
            self.elig3[u] = tot >= self.p["min_history_days"] and 0 < len(us) <= self.p["usual_pc_max_set"]
        self.shared = {pc for pc, us in self.pc_users.items() if len(us) >= self.p["shared_pc_min_users"]}

    def _bounds(self, u: str) -> tuple[int, int]:
        first = self.first_logon_di.get(u)
        hist_days = 0 if first is None else self.cur_di - first
        lo, hi = personal_bounds(self.hist[u], hist_days, self.p["min_history_days"],
                                 *self._pct, self.default)
        return int(lo), int(hi)

    # --- processing --------------------------------------------------------------------------
    def process(self, e: dict) -> None:
        ts, u, pc = e["ts"], e["user"], e["pc"]
        di = (ts.date() - self.d0).days
        if self.cur_di is None or di > self.cur_di:
            self._fold(di)
        flags = dict.fromkeys(BUCKETS, 0)
        ch, et = e["channel"], e["event_type"]
        if ch == "logon":
            self._logon(e, u, pc, ts, et, flags)
        elif ch == "device":
            if et == "Connect":
                flags["usb"] = 1
                lo, hi = self._bounds(u)
                flags["usb_off"] = int(ts.hour < lo or ts.hour > hi)
            self.dev_last[(u, pc)] = (ts, et)
        elif ch == "file":
            flags["file"] = 1
            d = self.dev_last.get((u, pc))
            flags["file_usb"] = int(d is not None and d[1] == "Connect" and ts <= d[0] + self.cap)
        elif ch == "email":
            det = e["details"]
            ext = {a for k in ("to", "cc", "bcc") for a in det.get(k, []) if a.startswith("d:")}
            if ext:
                flags["email_ext"] = 1
                if (det.get("attachments") or 0) > 0:
                    flags["email_ext_mb"] = (det.get("size") or 0) / 1e6
            flags["new_ext_rcpt"] = len(ext - self.seen_rcpt[u])
            self.seen_rcpt[u] |= ext
        elif ch == "http":
            flags["http"] = 1
            dom = e["details"]["domain"]
            cat = self.cats.get(dom)
            flags["signal_visits"] = int(cat in self.sig)
            flags["job_visits"] = int(cat == "job_search")
            if dom not in self.seen_dom[u]:
                flags["new_domains"] = 1
                flags["new_signal_domains"] = int(cat in self.sig)
                self.seen_dom[u].add(dom)
        b = bucket_of(ts)
        self.first_bucket.setdefault(u, b)
        self.events[u].append((b, flags, pc if (ch == "logon" and et == "Logon") else None))

    def _logon(self, e, u, pc, ts, et, flags) -> None:
        if et == "Logon":
            lo, hi = self._bounds(u)
            flags["logon_off"] = int(ts.hour < lo or ts.hour > hi)
            usual = self.usual.get(u, set())
            flags["foreign_pc"] = int(self.elig3.get(u, False) and pc not in usual and pc not in self.seen_pcs[u]
                                      and self.ucount.get(pc, 0) >= 1 and pc not in self.shared)
            self.seen_pcs[u].add(pc)
            if pc not in self.shared:
                for q in self.upcs[u]:
                    if q == pc or q in self.shared:
                        continue
                    last = next((x for x in reversed(self.sess[(u, q)]) if x[0] < ts), None)
                    if last and last[1] == "Logon" and ts <= last[0] + self.cap:
                        flags["concurrent"] = 1
                        break
            self.today_logon.add(u)
            self.today_pcs[u].add(pc)
        if et in self.bounds_types:
            self.first_logon_di.setdefault(u, self.cur_di)
            self.today_hist[u][ts.hour] += 1
        self.sess[(u, pc)].append((ts, et))
        self.upcs[u].add(pc)

    # --- query -------------------------------------------------------------------------------
    def snapshot(self, u: str, h: datetime) -> dict:
        """Feature row at full hour h; call after feeding all events with ts <= h."""
        out = {f"b_{c}": 0 for c in BUCKETS}
        out.update({f"f_{c}": 0 for c in BUCKETS})
        pcs = set()
        lo_b = h - 24 * HOUR
        for b, flags, pc in self.events[u]:
            if lo_b < b <= h:
                for c in BUCKETS:
                    out[f"f_{c}"] += flags[c]
                    if b == h:
                        out[f"b_{c}"] += flags[c]
                if pc is not None:
                    pcs.add(pc)
        out["f_pcs"] = len(pcs)
        return out


def replay(cfg: dict, events: list[dict], d0, categories: dict | None = None) -> dict:
    """Feed sorted events and snapshot every started user at every full hour (parity helper)."""
    eng = FeatureEngine(cfg, d0, categories)
    evs = sorted(events, key=sort_key)
    if not evs:
        return {}
    h = bucket_of(evs[0]["ts"])
    hmax = max(bucket_of(e["ts"]) for e in evs)
    out, i = {}, 0
    while h <= hmax:
        while i < len(evs) and evs[i]["ts"] <= h:
            eng.process(evs[i]); i += 1
        for u, fb in eng.first_bucket.items():
            if fb <= h:
                out[(u, h)] = eng.snapshot(u, h)
        h += HOUR
    return out
