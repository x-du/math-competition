"""BMT 2026 in-person results: https://berkeley.mt/archives/bmt-2026/results.pdf"""

import csv
import json
import unittest
from collections import Counter
from pathlib import Path

from scripts.bmt_results_dedupe import (
    DISTINGUISHED_HM, HIGH_DISTINCTION, HONORABLE_MENTION, TOP_SCORES,
    assign_bmt_mcp_ranks, dedupe_bmt_dict_rows,
)

ROOT = Path(__file__).resolve().parents[1]
# Top Scores are also listed under High Distinction in the PDF. Count them once.
COUNTS = {
    "bmt": (10, 27, 211, 258),
    "bmt-algebra": (10, 22, 85, 336),
    "bmt-calculus": (3, 7, 37, 91),
    "bmt-discrete": (5, 10, 89, 101),
    "bmt-geometry": (5, 17, 80, 152),
}


def rows(slug, filename="results.csv"):
    path = ROOT / "database/contests" / slug / "year=2026" / filename
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


class BMTResultsTest(unittest.TestCase):
    def test_rosters_and_awards(self):
        roster = {}
        for team in rows("bmt-teams", "teams.csv"):
            bids = team["bmt_student_ids"].split("|")
            ids = team["student_ids"].split("|")
            self.assertEqual(len(bids), len(ids))
            for bid, sid in zip(bids, ids):
                self.assertEqual(bid[:3], team["team_id"])
                self.assertNotIn(bid, roster)
                roster[bid] = sid
        self.assertEqual(len(roster), 1171)
        self.assertEqual(len(set(roster.values())), 1171)
        listed = set()
        for slug, counts in COUNTS.items():
            results = rows(slug)
            tiers = (TOP_SCORES, HIGH_DISTINCTION, DISTINGUISHED_HM, HONORABLE_MENTION)
            self.assertEqual(Counter(r["award"] for r in results), dict(zip(tiers, counts)))
            self.assertEqual(len({r["student_id"] for r in results}), len(results))
            for row in results:
                bid = row["bmt_student_id"]
                listed.add(bid)
                self.assertEqual(roster[bid], row["student_id"])
            self.assertEqual(dedupe_bmt_dict_rows(results), results)
            normalized = [r.copy() for r in results]
            assign_bmt_mcp_ranks(normalized)
            self.assertEqual(normalized, results)
        self.assertEqual(listed, set(roster))

    def test_generated_points_and_decay(self):
        data = json.loads((ROOT / "docs/data.json").read_text(encoding="utf-8"))
        expected = {(slug, int(r["student_id"])): r for slug in COUNTS for r in rows(slug)}
        latest = {slug: max(map(int, years)) for slug, years in data["contest_year_files"].items()
                  if slug in COUNTS or slug.startswith("pumac-")}
        for student in data["students"]:
            for rec in student["rec"]:
                slug = data["slug_index"][rec["c"]]
                if slug not in latest:
                    continue
                year = int(rec["y"])
                if slug in COUNTS and year == 2026:
                    row = expected.pop((slug, student["id"]))
                    self.assertEqual((rec["bi"], rec["aw"]), (row["bmt_student_id"], row["award"]))
                    if slug == "bmt" or rec["aw"] in (DISTINGUISHED_HM, HONORABLE_MENTION):
                        self.assertNotIn("mp", rec)
                    elif rec["aw"] == HIGH_DISTINCTION:
                        self.assertEqual(rec["mp"], 188)
                    else:
                        self.assertGreater(rec["mp"], 188)
                        self.assertLessEqual(rec["mp"], 250)
                age = latest[slug] - year
                weight = 0.5 ** age if 0 <= age <= 3 else 0
                self.assertEqual(rec.get("mc", 0), round(rec.get("mp", 0) * weight, 2))
        self.assertFalse(expected)
