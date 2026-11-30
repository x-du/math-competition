"""Regression checks for verified IMO profile links and the generated website.

Patrek's verified Iceland result was deleted by 62e80fb despite his existing
US-based profile. National team and profile state must not be conflated.
Source: https://www.imo-official.org/results/individual/year/2026/
"""

import csv
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
IMO = ROOT / "database/contests/imo/year=2026"


def rows(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


class IMOProfileRecordsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = rows(IMO / "results.csv")
        cls.official = rows(IMO / "official-scores.csv")
        cls.registry = rows(ROOT / "database/students/students.csv")
        cls.data = json.loads((ROOT / "docs/data.json").read_text(encoding="utf-8"))

    def test_verified_patrek_profile_link_is_preserved(self):
        official = next(r for r in self.official if r["Contestant Code"] == "35777")
        profile = next(r for r in self.registry if r["student_id"] == "6801")
        self.assertEqual(profile["student_name"], official["Contestant"])
        linked = [r for r in self.results if r["student_id"] == "6801"]
        self.assertEqual(len(linked), 1, "Restore the verified IMO result on Patrek's existing profile 6801")
        self.assertEqual(linked[0]["country"], "Iceland")
        self.assertEqual(linked[0]["award"], "Bronze medal")
        self.assertEqual(linked[0]["rank"], "227")
        self.assertEqual(linked[0]["total"], "20")

    def test_all_linked_2026_results_agree_with_official_scoreboard(self):
        registry = {r["student_id"]: r for r in self.registry}
        for result in self.results:
            with self.subTest(student=result["student_name"]):
                student = registry[result["student_id"]]
                names = {" ".join(n.casefold().split()) for n in
                         [result["student_name"], student["student_name"], *student["alias"].split("|")]
                         if n.strip()}
                # Validate existing links, including aliases and omitted middle
                # names; this never creates new same-name profile associations.
                candidates = [r for r in self.official if r["Country Name"] == result["country"] and (
                    r["Contestant"].casefold() in names or (
                        len(r["Contestant"].split()) > 2 and
                        " ".join([r["Contestant"].split()[0], r["Contestant"].split()[-1]]).casefold() in names
                    ))]
                self.assertEqual(len(candidates), 1, "Result needs an unambiguous official scoreboard row")
                official = candidates[0]
                for local, source in [("award", "Award"), ("rank", "Rank"), ("total", "Total")]:
                    self.assertEqual(result[local], official[source])
                for question in range(1, 7):
                    self.assertEqual(result[f"q{question}"], official[f"P{question}"])

    def test_generated_profiles_include_every_linked_result(self):
        key_map = self.data["key_map"]
        profiles = {str(s["id"]): s for s in self.data["students"]}
        imo_index = self.data["slug_index"].index("imo")
        for result in self.results:
            with self.subTest(student=result["student_name"]):
                profile = profiles[result["student_id"]]
                records = [{key_map.get(k, k): v for k, v in r.items()} for r in profile["rec"]]
                linked = [r for r in records if r["c"] == imo_index and r["year"] == "2026"]
                self.assertEqual(len(linked), 1, "Rebuild docs/data.json after changing results.csv")
                for field in ["country", "award", "rank", "total", *[f"q{i}" for i in range(1, 7)]]:
                    self.assertEqual(linked[0][field], result[field])

    def test_non_us_results_do_not_get_us_ranks(self):
        for result in self.results:
            if result["country"] != "United States of America":
                with self.subTest(student=result["student_name"]):
                    self.assertEqual(result["us_rank"], "")
                    self.assertEqual(result["mcp_rank"], "")


if __name__ == "__main__":
    unittest.main()
