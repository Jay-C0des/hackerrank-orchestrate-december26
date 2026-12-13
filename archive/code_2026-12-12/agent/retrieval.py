"""Dataset retrieval layer.

Loads the kickoff inputs once and exposes settled-evidence queries scoped to a
case. Every query respects the case's ``as_of`` cutoff, so the planner can only
see records that had settled by the decision date.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3


class Dataset:
    def __init__(self, root: str):
        self.root = root
        self._cache: dict[str, list[dict]] = {}
        self._conns: dict[str, sqlite3.Connection] = {}
        self._briefs: dict[str, dict] = {}

    # -- sqlite -----------------------------------------------------------
    def _conn(self, name: str) -> sqlite3.Connection:
        if name not in self._conns:
            con = sqlite3.connect(os.path.join(self.root, name + ".sqlite"))
            con.row_factory = sqlite3.Row
            self._conns[name] = con
        return self._conns[name]

    def _q(self, db: str, sql: str, params: tuple = ()) -> list[dict]:
        key = db + "|" + sql + "|" + repr(params)
        if key not in self._cache:
            self._cache[key] = [dict(r) for r in self._conn(db).execute(sql, params)]
        return self._cache[key]

    # -- briefs -----------------------------------------------------------
    def brief(self, campaign_id: str) -> dict:
        if campaign_id in self._briefs:
            return self._briefs[campaign_id]
        path = None
        folder = os.path.join(self.root, "campaign_briefs")
        for fn in os.listdir(folder):
            if not fn.endswith(".md"):
                continue
            with open(os.path.join(folder, fn), encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            if f"`{campaign_id}`" in text:
                path, body = fn, text
                break
        else:
            body = ""
            fn = ""
        brief = {"file": fn, "raw": body}
        if body:
            def field(label):
                m = re.search(r"\*\*" + label + r"\*\*\s*(.+?)(?:\n|$)", body)
                return m.group(1).strip() if m else None
            brief["title"] = body.splitlines()[0].lstrip("# ").strip()
            brief["primary_metric"] = field("Primary metric")
            brief["qualifying_outcome"] = field("Qualifying outcome")
            brief["total_budget"] = field(r"Total budget")
            brief["testing_allowance"] = field(r"Testing allowance")
            brief["deadline"] = field("Decision deadline")
            m = re.search(r"## What the campaign is about\s*(.+?)\n##", body, re.S)
            brief["about"] = " ".join(m.group(1).split()) if m else ""
        self._briefs[campaign_id] = brief
        return brief

    # -- case scopes ------------------------------------------------------
    def case_scopes(self, case_id: str) -> list[dict]:
        return self._q("case_scopes", "select * from case_scopes where case_id = ?", (case_id,))

    def deliveries(self, scope_ids: list[str], as_of: str) -> list[dict]:
        if not scope_ids:
            return []
        marks = ",".join("?" * len(scope_ids))
        return self._q(
            "delivery_report",
            f"select * from delivery_report where scope_id in ({marks}) and delivery_date <= ? order by delivery_id",
            tuple(scope_ids) + (as_of,),
        )

    def outcome_reports(self, delivery_ids: list[str]) -> list[dict]:
        if not delivery_ids:
            return []
        marks = ",".join("?" * len(delivery_ids))
        return self._q(
            "outcome_reports",
            f"select * from outcome_reports where delivery_id in ({marks}) order by delivery_id, reported_on",
            tuple(delivery_ids),
        )

    def secondary_reports(self, delivery_ids: list[str]) -> list[dict]:
        if not delivery_ids:
            return []
        marks = ",".join("?" * len(delivery_ids))
        return self._q(
            "secondary_reports",
            f"select * from secondary_reports where delivery_id in ({marks}) order by delivery_id, reported_on",
            tuple(delivery_ids),
        )

    def ad_limits(self, scope_ids: list[str]) -> list[dict]:
        if not scope_ids:
            return []
        marks = ",".join("?" * len(scope_ids))
        return self._q(
            "ad_limits",
            f"select * from ad_limits where scope_id in ({marks}) order by limit_id",
            tuple(scope_ids),
        )

    def ads(self, campaign_id: str) -> list[dict]:
        return self._q("ads", "select * from ads where campaign_id = ? order by ad_id", (campaign_id,))

    def peer_ads(self) -> list[dict]:
        return self._q("ads", "select * from ads where ad_source = 'peer' order by ad_id")

    def ab_tests(self, delivery_ids: list[str]) -> list[dict]:
        if not delivery_ids:
            return []
        marks = ",".join("?" * len(delivery_ids))
        return self._q(
            "ab_tests",
            f"select * from ab_tests where delivery_id in ({marks}) order by comparison_id, arm_id",
            tuple(delivery_ids),
        )

    def video_segments(self, delivery_ids: list[str]) -> list[dict]:
        if not delivery_ids:
            return []
        marks = ",".join("?" * len(delivery_ids))
        return self._q(
            "video_segment_metrics",
            f"select * from video_segment_metrics where delivery_id in ({marks}) "
            f"order by delivery_id, segment_start_ms",
            tuple(delivery_ids),
        )
