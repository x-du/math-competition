#!/usr/bin/env python3
"""
Build a single JSON file from database CSVs for the student search frontend.
Run from repo root: python scripts/build_search_data.py
Output: docs/data.json, docs/teams.json (team rosters), docs/mathcounts_state_rosters.json (MC nationals by state)
"""
import csv
import json
import subprocess
import sys
from pathlib import Path

if __package__:
    from .bmt_results_dedupe import HIGH_DISTINCTION, TOP_SCORES
else:
    from bmt_results_dedupe import HIGH_DISTINCTION, TOP_SCORES

REPO_ROOT = Path(__file__).resolve().parent.parent
DATABASE = REPO_ROOT / "database"
STUDENTS_CSV = DATABASE / "students" / "students.csv"
CONTESTS_DIR = DATABASE / "contests"
CONTESTS_CSV = CONTESTS_DIR / "contests.csv"
OUTPUT_JSON = REPO_ROOT / "docs" / "data.json"
OUTPUT_TEAMS_JSON = REPO_ROOT / "docs" / "teams.json"
OUTPUT_MC_STATE_ROSTERS_JSON = REPO_ROOT / "docs" / "mathcounts_state_rosters.json"

CONTESTS_SKIP_FOR_SEARCH = {
    "mathcounts-national",  # Roster CSVs only; listed in contest popover, not in student search
    "mk-national",  # Record only (statement info); not shown on website, no MCP
}

BMT_CONTESTS = {"bmt", "bmt-algebra", "bmt-calculus", "bmt-discrete", "bmt-geometry"}
BMT_HIGH_DISTINCTION_POINTS = 188  # per subject, before time decay
SMT_CONTESTS = {"smt-general", "smt-algebra", "smt-calculus", "smt-discrete", "smt-geometry"}
MPFG_SLUGS = {"mpfg", "mpfg-olympiad", "egmo"}  # Gender-restricted: count toward MCP-W only
MATHCOUNTS_SLUG = "mathcounts-national-rank"
# Contests where state comes from results.csv (not students.csv): the state the student
# represented at that competition, which may differ from their current state.
CONTESTS_WITH_CSV_STATE = {MATHCOUNTS_SLUG, "amo", "jmo"}
GRAND_SLAM_SLUGS = {"imo", "egmo", "rmm"}  # Award-based points: Gold=100%, Silver=75%, Bronze=50%

# US states: full name -> USPS abbreviation. Exported in data.json as us_state_lookup (abbr -> full).
STATE_TO_ABBR: dict[str, str] = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR",
    "California": "CA", "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE",
    "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI",
    "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS",
    "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
    "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS",
    "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
    "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK",
    "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC",
    "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT",
    "Vermont": "VT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV",
    "Wisconsin": "WI", "Wyoming": "WY",
}
US_STATE_ABBRS = frozenset(STATE_TO_ABBR.values())
ABBR_TO_FULL: dict[str, str] = {abbr: full for full, abbr in STATE_TO_ABBR.items()}


def compress_record_state(raw: str) -> str:
    """Store USPS code for US states/proper DC; keep full string for non-US (e.g. provinces)."""
    s = (raw or "").strip()
    if not s:
        return ""
    if s in STATE_TO_ABBR:
        return STATE_TO_ABBR[s]
    su = s.upper()
    if len(su) == 2 and su in US_STATE_ABBRS:
        return su
    return s


K_STEEPNESS = 3

# MCP v2: (competition_size_N, min_pts) per (slug, year).
# N = total participants; min_pts = 10 for open, higher for selective.
# Each slug maps to { year: (N, min_pts) }; use "default" for years not explicitly listed.
# Subject tests inherit from parent (e.g. hmmt-feb-algebra-number-theory -> hmmt-feb).
# BMT: N from published HM+ lists (rows in results.csv / 0.5). Slug "bmt" = General exam CSV only;
# bmt-* = subject exams. Subject slugs without a year entry fall back to competition-level "bmt".
# See docs/articles/mcp.md for source.
MCP_V2_PARAMS = {
    "hmmt-feb": {"default": (800, 100)},
    "hmmt-nov": {"default": (720, 10)},
    "pumac-a": {"default": (180, 10)},
    "pumac-b": {"default": (180, 10)},
    # General: database/contests/bmt/year=*/results.csv (subject column General); default = latest year General N
    "bmt": {"default": (500, 10), 2023: (260, 10), 2024: (384, 10), 2025: (610, 10), 2026: (1012, 10)},
    "bmt-algebra": {2023: (344, 10), 2024: (598, 10), 2025: (650, 10), 2026: (906, 10)},
    "bmt-calculus": {2023: (80, 10), 2024: (210, 10), 2025: (224, 10), 2026: (276, 10)},
    "bmt-discrete": {2023: (192, 10), 2024: (332, 10), 2025: (316, 10), 2026: (410, 10)},
    "bmt-geometry": {2023: (230, 10), 2024: (362, 10), 2025: (350, 10), 2026: (508, 10)},
    # SMT subjects: N ≈ 4 × published HM+ rows (HM = top 25%). General (smt-general) has no MCP tier.
    # "smt-general" default is N fallback for subject slugs only (not used for General MCP).
    "smt-general": {"default": (400, 10)},
    "smt-algebra": {2026: (388, 10)},
    "smt-calculus": {2026: (160, 10)},
    "smt-discrete": {2026: (308, 10)},
    "smt-geometry": {2026: (264, 10)},
    "arml": {"default": (1600, 10)},
    "amo": {"default": (280, 200)},
    # AMM: application-selective; awards to over half of field
    "amm": {"default": (500, 100)},
    "jmo": {"default": (220, 200)},
    "cmimc": {"default": (500, 10)},
    "bamo-12": {"default": (240, 10)},
    "bamo-8": {"default": (420, 10)},
    "mathcounts-national-rank": {"default": (224, 100)},  # N=224; unranked roster uses mcp_rank (55+N)/2
    "mpfg": {"default": (275, 100)},
    "mpfg-olympiad": {"default": (75, 100)},
    "mmaths": {"default": (750, 10)},
    "dmm": {"default": (270, 10)},
    "cmm": {"default": (400, 10)},
    # BrUMO A: CSV is top 10% only (ranks 1–10 + DHM Top 10%); N ≈ row_count × 10
    "brumo-a": {"default": (240, 10), 2025: (230, 10), 2026: (240, 10)},
    "jhmt": {"default": (150, 10)},
    "emcc": {"default": (150, 10)},
}


def get_mcp_v2_params(slug: str, year: str) -> tuple[int | None, int | None]:
    """Return (N, min_pts) for MCP v2. Returns (None, None) if not in map (fallback to v1)."""
    base_slug = slug
    if slug not in MCP_V2_PARAMS:
        if slug.startswith("hmmt-feb-"):
            base_slug = "hmmt-feb"
        elif slug.startswith("hmmt-nov-"):
            base_slug = "hmmt-nov"
        elif slug.startswith("pumac-b-"):
            base_slug = "pumac-b"
        elif slug.startswith("pumac-a-"):
            base_slug = "pumac-a"
        elif slug.startswith("bmt-"):
            base_slug = "bmt"
        elif slug == "smt-general" or slug.startswith("smt-"):
            base_slug = "smt-general"
        elif slug.startswith("cmimc-"):
            base_slug = "cmimc"
        else:
            return (None, None)

    params = MCP_V2_PARAMS[base_slug]
    try:
        y = int(year)
    except (ValueError, TypeError):
        y = None
    if isinstance(params, dict):
        if y is not None and y in params:
            return params[y]
        if "default" in params:
            return params["default"]
        # BMT / SMT subject exam: no N for this year — use competition-level parent slug
        if base_slug in BMT_CONTESTS and base_slug != "bmt":
            return get_mcp_v2_params("bmt", year)
        if base_slug in SMT_CONTESTS and base_slug != "smt-general":
            return get_mcp_v2_params("smt-general", year)
        return (None, None)
    return (None, None)


GRAND_SLAM_AWARD_MULTIPLIERS = {
    "gold": 1.0,
    "silver": 0.75,
    "bronze": 0.50,
}


def compute_grand_slam_mcp_points(award: str, tier: int, weight: float = 1.0) -> int | None:
    """Grand Slam: points by medal. Gold=100%, Silver=75%, Bronze=50%. Returns None if no recognized award.
    Looks for 'gold', 'silver', or 'bronze' in the award text (case-insensitive). Handles variants like 'Gold Medal'."""
    if not award:
        return None
    a = award.strip().lower()
    for key, mult in GRAND_SLAM_AWARD_MULTIPLIERS.items():
        if key in a:
            return round(tier * weight * mult)
    return None


def compute_mcp_points(
    mcp_rank: float,
    N: int,
    tier: int,
    weight: float = 1.0,
    min_pts: float | None = None,
) -> int:
    """MCP v2 power-law: rank 1 -> max_pts, rank N -> min_pts.
    If min_pts is None (v1 fallback), use 50% of max_pts."""
    max_pts = tier * weight
    if min_pts is None:
        min_pts = tier * 0.5 * weight
    if N <= 1:
        return round(max_pts)
    return round(min_pts + (max_pts - min_pts) * ((N - mcp_rank) / (N - 1)) ** K_STEEPNESS)


def get_time_weight(year: str, slug: str, current_year: int) -> float:
    """Time decay: 100% current year, 50% per year older. No decay for MathCounts."""
    if slug == MATHCOUNTS_SLUG:
        return 1.0
    try:
        y = int(year)
    except (ValueError, TypeError):
        return 0.0
    years_ago = current_year - y
    if years_ago < 0 or years_ago > 3:
        return 0.0
    return 0.5 ** years_ago


def load_contests():
    """Load contests.csv -> ({ folder_name: { contest_name, contest_name_long, description, website, ... } }, [order])."""
    by_slug = {}
    order = []
    if not CONTESTS_CSV.exists():
        return by_slug, order
    with open(CONTESTS_CSV, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            folder = (row.get("folder_name") or "").strip()
            if not folder:
                continue
            if folder not in by_slug:
                order.append(folder)
            tier_str = (row.get("mcp_tier") or "").strip()
            weight_str = (row.get("mcp_weight") or "").strip()
            by_slug[folder] = {
                "contest_name": (row.get("contest_name") or "").strip(),
                "contest_name_long": (row.get("contest_name_long") or "").strip(),
                "description": (row.get("description") or "").strip(),
                "website": (row.get("website") or "").strip(),
                "mcp_tier": int(tier_str) if tier_str else None,
                "mcp_weight": float(weight_str) if weight_str else None,
            }
    return by_slug, order


def load_students() -> dict:
    """Load students.csv -> { student_id: { name, aliases (may be empty), state, gender, ... } }."""
    by_id = {}
    with open(STUDENTS_CSV, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            sid = row["student_id"].strip()
            if not sid:
                continue
            try:
                sid = int(sid)
            except ValueError:
                continue
            name = (row.get("student_name") or "").strip()
            state = (row.get("state") or "").strip()
            alias = (row.get("alias") or "").strip()
            aliases = [a.strip() for a in alias.split("|") if a.strip()] if alias else []
            gender = (row.get("gender") or "").strip().lower() or "male"
            grade_in_2026 = (row.get("grade_in_2026") or "").strip()
            by_id[sid] = {"name": name, "aliases": aliases, "state": state, "gender": gender, "grade_in_2026": grade_in_2026 or None}
    return by_id


def collect_result_files() -> list:
    """Return list of (contest_slug, year, path) for every result/competitors CSV.
    Includes all contest dirs (e.g. mathcounts-national-rank, hmmt-feb, pumac-a, etc.)."""
    out = []
    for contest_dir in sorted(CONTESTS_DIR.iterdir()):
        if not contest_dir.is_dir():
            continue
        slug = contest_dir.name
        for year_dir in sorted(contest_dir.iterdir()):
            if not year_dir.is_dir() or not year_dir.name.startswith("year="):
                continue
            year = year_dir.name.replace("year=", "")
            for csv_path in sorted(year_dir.glob("**/*.csv")):
                out.append((slug, year, csv_path))
    return out


def arml_site_bucket(row: dict, csv_path: Path) -> str:
    """Normalize ARML disambiguator for dedup when multiple CSVs exist for the same season.

    Any year may include an optional CSV "site" column; that value wins when present. If "site"
    is absent, results_<suffix>.csv supplies the suffix (e.g. onsite, offsite)—used for ARML 2022,
    which is split across two files. A plain results.csv with no "site" yields "". Any other stem
    (e.g. results_iowa.csv) uses that stem when "site" is absent.
    """
    s = (row.get("site") or "").strip().lower()
    if s:
        return s
    stem = csv_path.stem.lower()
    if stem.startswith("results_"):
        suffix = stem[len("results_") :]
        if suffix:
            return suffix
    if stem == "results":
        return ""
    return stem


def dedupe_arml_mcp_per_season(records_by_id: dict) -> None:
    """If one student has multiple ARML rows in the same season year with MCP, keep only the best rank.

    Applies when a season has more than one results file or overlapping site buckets (e.g. ARML
    2022's two files). One file per season with unique students per (year, site) needs no stripping.
    """
    for recs in records_by_id.values():
        by_year: dict[str, list[dict]] = {}
        for r in recs:
            if r.get("contest_slug") != "arml":
                continue
            y = str(r.get("year") or "").strip()
            if not y:
                continue
            by_year.setdefault(y, []).append(r)
        for group in by_year.values():
            with_mcp: list[dict] = []
            for r in group:
                pts_raw = r.get("mcp_points")
                if pts_raw is None or str(pts_raw).strip() == "":
                    continue
                try:
                    if float(pts_raw) <= 0:
                        continue
                except (TypeError, ValueError):
                    continue
                with_mcp.append(r)
            if len(with_mcp) <= 1:
                continue

            def rank_sort_key(rec: dict) -> tuple:
                mr = rec.get("mcp_rank")
                if mr is None or str(mr).strip() == "":
                    return (10**9, 0.0)
                try:
                    mr_clean = str(mr).strip().replace(" (tie)", "").replace("(tie)", "")
                    rank_val = float(mr_clean)
                except (TypeError, ValueError):
                    return (10**9, 0.0)
                try:
                    pts_val = float(rec.get("mcp_points") or 0)
                except (TypeError, ValueError):
                    pts_val = 0.0
                return (rank_val, -pts_val)

            best = min(with_mcp, key=rank_sort_key)
            for r in with_mcp:
                if r is best:
                    continue
                r.pop("mcp_rank", None)
                r.pop("mcp_points", None)
                r.pop("mcp_contrib", None)


def merge_mathcounts_national_competitors_into_rank(
    year: str,
    records_by_id: dict,
    students: dict,
) -> None:
    """Add mathcounts-national-rank rows from mathcounts-national/year=…/results.csv for students not already listed.

    Each added row has rank "Competitor". MCP rank/points are filled later when that year has rank standings."""
    comp_path = CONTESTS_DIR / "mathcounts-national" / f"year={year}" / "results.csv"
    if not comp_path.is_file():
        return
    slug = MATHCOUNTS_SLUG
    key = (slug, year)
    skip_keys = {"student_id", "student_id ", "student_name", "state", "city", "school"}
    with open(comp_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            sid_raw = row.get("student_id") or row.get("student_id ")
            if sid_raw is not None:
                sid_raw = str(sid_raw).strip()
            if not sid_raw:
                continue
            try:
                sid = int(sid_raw)
            except ValueError:
                continue
            recs = records_by_id.get(sid, [])
            if any((r.get("contest_slug"), r.get("year")) == key for r in recs):
                continue
            record: dict = {
                "year": year,
                "contest_slug": slug,
                "rank": "Competitor",
            }
            for k, v in row.items():
                if k is None:
                    continue
                k = k.strip()
                if not k or k in skip_keys:
                    continue
                if v is not None and str(v).strip() != "":
                    record[k] = v.strip() if isinstance(v, str) else v
            state_val = (row.get("state") or "").strip()
            if state_val:
                record["state"] = compress_record_state(state_val)
            if sid not in records_by_id:
                records_by_id[sid] = []
            records_by_id[sid].append(record)
            if sid not in students:
                name = (row.get("student_name") or "").strip()
                state = (row.get("state") or "").strip()
                students[sid] = {
                    "name": name or f"Student {sid}",
                    "aliases": [],
                    "state": state,
                    "gender": "male",
                    "grade_in_2026": None,
                }


# Some teams folders are shared across a parent + subject group whose parent slug differs
# from the folder stem. The frontend looks up by parent slug (see baseContestSlug in app.js),
# so alias the folder stem to the parent slug here.
# Example: folder `smt-teams` (stem `smt`) serves the parent slug `smt-general`.
TEAMS_FOLDER_TO_PARENT_SLUG = {
    "smt": "smt-general",
}


def build_teams_index() -> dict[str, dict[str, dict[str, list[int]]]]:
    """
    Index database/contests/*-teams/year=*/teams.csv for the website team roster popover.
    Shape: { base_contest_slug: { year: { team_display_name: [student_id, ...] } } }.
    Team label is the `team` column (`team_name` is accepted if a file still uses it).
    """
    out: dict[str, dict[str, dict[str, list[int]]]] = {}
    for teams_path in sorted(CONTESTS_DIR.glob("*-teams/year=*/teams.csv")):
        try:
            rel = teams_path.relative_to(CONTESTS_DIR)
        except ValueError:
            continue
        parts = rel.parts
        if len(parts) != 3:
            continue
        folder = parts[0]
        if not folder.endswith("-teams"):
            continue
        folder_stem = folder[: -len("-teams")]
        base_slug = TEAMS_FOLDER_TO_PARENT_SLUG.get(folder_stem, folder_stem)
        year_part = parts[1]
        if not year_part.startswith("year="):
            continue
        year = year_part.split("=", 1)[1]

        with open(teams_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                label = ((row.get("team") or "").strip() or (row.get("team_name") or "").strip())
                raw = (row.get("student_ids") or "").strip()
                if not label or not raw:
                    continue
                ids: list[int] = []
                for part in raw.split("|"):
                    p = part.strip()
                    if not p:
                        continue
                    try:
                        ids.append(int(p))
                    except ValueError:
                        pass
                if not ids:
                    continue
                if base_slug not in out:
                    out[base_slug] = {}
                if year not in out[base_slug]:
                    out[base_slug][year] = {}
                if label in out[base_slug][year]:
                    seen = set(out[base_slug][year][label])
                    for i in ids:
                        if i not in seen:
                            out[base_slug][year][label].append(i)
                            seen.add(i)
                else:
                    out[base_slug][year][label] = ids
    return out


def build_mathcounts_state_rosters_index(records_by_id: dict[int, list[dict]]) -> dict[str, dict[str, list[int]]]:
    """year -> state key (USPS or non-US string) -> sorted student_ids for MathCounts national rank."""
    buckets: dict[str, dict[str, set[int]]] = {}
    for sid, recs in records_by_id.items():
        for r in recs:
            if (r.get("contest_slug") or "") != MATHCOUNTS_SLUG:
                continue
            st = (r.get("state") or "").strip()
            if not st:
                continue
            y = str(r.get("year") or "").strip()
            if not y:
                continue
            if y not in buckets:
                buckets[y] = {}
            if st not in buckets[y]:
                buckets[y][st] = set()
            buckets[y][st].add(sid)
    return {y: {s: sorted(ids) for s, ids in by.items()} for y, by in buckets.items()}


def enrich_pumac_subject_teams_from_parent(records_by_id: dict[int, list[dict]]) -> None:
    """Subject-round PUMaC CSVs often omit team; copy from division-wide pumac-a / pumac-b rows."""
    parents = frozenset({"pumac-a", "pumac-b"})

    for recs in records_by_id.values():
        lookup: dict[tuple[str, str, str], str] = {}
        for r in recs:
            slug = (r.get("contest_slug") or "").strip()
            if slug not in parents:
                continue
            year = str(r.get("year") or "").strip()
            div = str(r.get("division") or "").strip()
            team = (r.get("team") or r.get("team_name") or "").strip()
            if year and div and team:
                lookup[(slug, year, div)] = team

        for r in recs:
            slug = (r.get("contest_slug") or "").strip()
            if slug in parents:
                continue
            if slug.startswith("pumac-a-"):
                par = "pumac-a"
            elif slug.startswith("pumac-b-"):
                par = "pumac-b"
            else:
                continue
            if (r.get("team") or r.get("team_name") or "").strip():
                continue
            year = str(r.get("year") or "").strip()
            div = str(r.get("division") or "").strip()
            team = lookup.get((par, year, div))
            if team:
                r["team"] = team


def main() -> None:
    students = load_students()
    contests, contest_order = load_contests()
    records_by_id = {}
    contest_year_files = {}  # slug -> { year -> filename or [filenames] }

    result_files = collect_result_files()

    # Determine the most recent year per contest (for time-decay)
    max_year_by_slug = {}
    for slug, year, _ in result_files:
        try:
            y = int(year)
        except ValueError:
            continue
        if slug not in max_year_by_slug or y > max_year_by_slug[slug]:
            max_year_by_slug[slug] = y

    for slug, year, csv_path in result_files:
        if slug in CONTESTS_SKIP_FOR_SEARCH:
            continue
        contest_info = contests.get(slug, {})
        mcp_tier = contest_info.get("mcp_tier")
        mcp_weight = contest_info.get("mcp_weight")

        if slug not in contest_year_files:
            contest_year_files[slug] = {}
        if year not in contest_year_files[slug]:
            contest_year_files[slug][year] = []
        contest_year_files[slug][year].append(csv_path.name)
        with open(csv_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
        if not rows:
            continue

        # MCP v2: N = competition size; min_pts from selection. Fallback: N = awardees, min_pts = 50% of max.
        v2_N, v2_min_pts = get_mcp_v2_params(slug, year)
        if v2_N is not None and v2_min_pts is not None:
            N = v2_N
            min_pts_for_mcp = v2_min_pts
        else:
            N = sum(1 for r in rows if (r.get("mcp_rank") or "").strip())
            min_pts_for_mcp = None

        for row in rows:
            sid = row.get("student_id") or row.get("student_id ")
            if sid is not None:
                sid = str(sid).strip()
            if not sid:
                continue
            try:
                sid = int(sid)
            except ValueError:
                continue
            record = {
                "year": year,
                "contest_slug": slug,
            }
            # team_id: internal roster key only; not shown on the website (see also csv-viewer.html)
            skip_keys = {"student_id", "student_id ", "student_name", "state", "team_id"}
            # Don't expose city/school for MathCounts National (still in roster CSVs)
            if slug == MATHCOUNTS_SLUG:
                skip_keys = skip_keys | {"city", "school"}
            for k, v in row.items():
                if k is None:
                    continue
                k = k.strip()
                if k == "team_name":
                    k = "team"
                if k and k not in skip_keys:
                    if v is not None and str(v).strip() != "":
                        record[k] = v.strip() if isinstance(v, str) else v

            # ARML: optional "site" on any year (copied from CSV above). If missing, infer from
            # results_<suffix>.csv only so multi-file seasons dedupe correctly (2022 = two files).
            if slug == "arml":
                site_bucket = arml_site_bucket(row, csv_path)
                if site_bucket and not (record.get("site") or "").strip():
                    record["site"] = site_bucket

            # For MATHCOUNTS, USAMO, USJMO: store state from the CSV (not students.csv) so we show
            # the state the student represented at that competition, which may differ from their
            # current state in students.csv.
            if slug in CONTESTS_WITH_CSV_STATE:
                state_val = (row.get("state") or "").strip()
                if state_val:
                    record["state"] = compress_record_state(state_val)

            # Compute mcp_points from mcp_rank if MCP-eligible
            mcp_rank_str = (row.get("mcp_rank") or "").strip()
            award_raw = (row.get("award") or "").strip()
            if mcp_tier and mcp_weight:
                pts = None
                # BMT General has no tier. Only ranked subject scores use the rank curve.
                use_rank = slug not in BMT_CONTESTS or award_raw == TOP_SCORES
                if slug in GRAND_SLAM_SLUGS:
                    award = award_raw
                    pts = compute_grand_slam_mcp_points(award, mcp_tier, mcp_weight)
                elif slug in BMT_CONTESTS and award_raw == HIGH_DISTINCTION:
                    pts = BMT_HIGH_DISTINCTION_POINTS
                if pts is None and mcp_rank_str and N > 0 and use_rank:
                    mcp_rank = float(mcp_rank_str)
                    pts = compute_mcp_points(
                        mcp_rank, N, mcp_tier, mcp_weight, min_pts=min_pts_for_mcp
                    )
                if pts is not None:
                    record["mcp_points"] = pts
                    tw = get_time_weight(year, slug, max_year_by_slug.get(slug, 2026))
                    contrib = round(pts * tw, 2)
                    if contrib > 0:
                        record["mcp_contrib"] = int(contrib) if contrib == int(contrib) else contrib

            if sid not in records_by_id:
                records_by_id[sid] = []
            recs = records_by_id[sid]
            if slug == "arml":
                site_key = (record.get("site") or "").strip().lower()
                if any(
                    r.get("contest_slug") == "arml"
                    and str(r.get("year") or "") == str(record["year"])
                    and (r.get("site") or "").strip().lower() == site_key
                    for r in recs
                ):
                    continue
            else:
                key = (record["contest_slug"], record["year"])
                if any((r.get("contest_slug"), r.get("year")) == key for r in recs):
                    continue
            recs.append(record)
            if sid not in students:
                name = (row.get("student_name") or "").strip()
                state = (row.get("state") or "").strip()
                students[sid] = {"name": name or f"Student {sid}", "aliases": [], "state": state, "gender": "male", "grade_in_2026": None}

    dedupe_arml_mcp_per_season(records_by_id)
    enrich_pumac_subject_teams_from_parent(records_by_id)

    # MATHCOUNTS National Rank: include everyone on the national competitors roster for that year
    # (rank "Competitor"; no MCP rank/points). Years with national roster results.csv but no national-rank results.csv get entries here.
    mc_nat_root = CONTESTS_DIR / "mathcounts-national"
    if mc_nat_root.is_dir():
        for year_dir in sorted(mc_nat_root.iterdir()):
            if not year_dir.is_dir() or not year_dir.name.startswith("year="):
                continue
            y = year_dir.name.replace("year=", "")
            merge_mathcounts_national_competitors_into_rank(y, records_by_id, students)

    # No published national-rank results yet: omit MCP for that season (roster-only years).
    # A year counts when mathcounts-national has results.csv but mathcounts-national-rank has no results.csv.
    mc_rank_root = CONTESTS_DIR / "mathcounts-national-rank"
    mc_nat_years_without_rank_results: set[str] = set()
    if mc_nat_root.is_dir():
        for year_dir in sorted(mc_nat_root.iterdir()):
            if not year_dir.is_dir() or not year_dir.name.startswith("year="):
                continue
            y = year_dir.name.replace("year=", "")
            if not (year_dir / "results.csv").is_file():
                continue
            rank_results = mc_rank_root / f"year={y}" / "results.csv"
            if not rank_results.is_file():
                mc_nat_years_without_rank_results.add(y)

    for recs in records_by_id.values():
        for r in recs:
            if r.get("contest_slug") != MATHCOUNTS_SLUG:
                continue
            r.pop("city", None)
            r.pop("school", None)
            # Regression fix: only published national-rank students earn MCP.
            # Roster-only rows (rank="Competitor") remain visible but never receive MCP fields.
            if str(r.get("rank") or "").strip() == "Competitor":
                r.pop("mcp_rank", None)
                r.pop("mcp_points", None)
                r.pop("mcp_contrib", None)
                continue
            if r.get("year") in mc_nat_years_without_rank_results:
                r.pop("mcp_rank", None)
                r.pop("mcp_points", None)
                r.pop("mcp_contrib", None)

    # Normalize any record-level state (US -> abbreviation; non-US unchanged)
    for recs in records_by_id.values():
        for r in recs:
            if r.get("state"):
                r["state"] = compress_record_state(r["state"])

    mc_state_rosters_index = build_mathcounts_state_rosters_index(records_by_id)

    def infer_state_from_records(records: list[dict]) -> str:
        """Best-effort fallback: first non-empty state on a record (already USPS abbr for US)."""
        for r in records:
            state = (r.get("state") or "").strip()
            if state:
                return state
        return ""

    result_students = []
    for sid in sorted(records_by_id.keys()):
        recs = records_by_id[sid]
        recs.sort(key=lambda r: (r.get("year", ""), r.get("contest", "")), reverse=True)
        info = students.get(sid, {"name": f"Student {sid}", "aliases": [], "state": "", "gender": "male", "grade_in_2026": None})
        state = (info.get("state") or "").strip() or infer_state_from_records(recs)
        state = compress_record_state(state) if state else ""

        # Compute MCP and MCP-W totals with time decay
        mcp_total = 0.0
        mcp_w_extra = 0.0
        for r in recs:
            pts = r.get("mcp_points")
            if not pts:
                continue
            slug = r.get("contest_slug", "")
            tw = get_time_weight(r.get("year", ""), slug, max_year_by_slug.get(slug, 2026))
            if tw <= 0:
                continue
            weighted = pts * tw
            if slug in MPFG_SLUGS:
                mcp_w_extra += weighted
            else:
                mcp_total += weighted

        gender = (info.get("gender") or "male").strip().lower() or "male"
        student_entry = {
            "id": sid,
            "name": info["name"],
            "state": state,
            "gender": gender,
            "grade_in_2026": info.get("grade_in_2026"),
            "mcp": round(mcp_total, 2),
            "records": recs,
        }
        aliases = info.get("aliases") or []
        if aliases:
            student_entry["aliases"] = aliases
        if gender == "female" or mcp_w_extra > 0:
            student_entry["mcp_w"] = round(mcp_total + mcp_w_extra, 2)

        result_students.append(student_entry)

    # Normalize contest_year_files: single file -> string, multiple -> array
    for slug in contest_year_files:
        for year in contest_year_files[slug]:
            files = contest_year_files[slug][year]
            if len(files) == 1:
                contest_year_files[slug][year] = files[0]
            # else keep as list for multiple files

    # EGMO: "Competitions in this database" popover and csv-viewer default to the official full
    # scoreboard when official-scores.csv exists (per-year folder); otherwise keep results.csv.
    egmo_root = CONTESTS_DIR / "egmo"
    if egmo_root.is_dir():
        if "egmo" not in contest_year_files:
            contest_year_files["egmo"] = {}
        for year_dir in sorted(egmo_root.iterdir()):
            if not year_dir.is_dir() or not year_dir.name.startswith("year="):
                continue
            y = year_dir.name.replace("year=", "")
            if (year_dir / "official-scores.csv").is_file():
                contest_year_files["egmo"][y] = "official-scores.csv"

    # IMO: prefer full official scoreboard when official-scores.csv exists (same pattern as EGMO).
    imo_root = CONTESTS_DIR / "imo"
    if imo_root.is_dir():
        if "imo" not in contest_year_files:
            contest_year_files["imo"] = {}
        for year_dir in sorted(imo_root.iterdir()):
            if not year_dir.is_dir() or not year_dir.name.startswith("year="):
                continue
            y = year_dir.name.replace("year=", "")
            if (year_dir / "official-scores.csv").is_file():
                contest_year_files["imo"][y] = "official-scores.csv"

    # RMM: same as IMO / EGMO — one link per year (avoid duplicate year entries from results.csv +
    # official-scores.csv both being globbed). Prefer official full scoreboard when present.
    rmm_root = CONTESTS_DIR / "rmm"
    if rmm_root.is_dir():
        if "rmm" not in contest_year_files:
            contest_year_files["rmm"] = {}
        for year_dir in sorted(rmm_root.iterdir()):
            if not year_dir.is_dir() or not year_dir.name.startswith("year="):
                continue
            y = year_dir.name.replace("year=", "")
            if (year_dir / "official-scores.csv").is_file():
                contest_year_files["rmm"][y] = "official-scores.csv"
            elif (year_dir / "results.csv").is_file():
                contest_year_files["rmm"][y] = "results.csv"

    # MATHCOUNTS National competitors: show in contest popover + csv-viewer, but not in search (skipped above).
    mc_nat = CONTESTS_DIR / "mathcounts-national"
    if mc_nat.is_dir():
        if "mathcounts-national" not in contest_year_files:
            contest_year_files["mathcounts-national"] = {}
        for year_dir in sorted(mc_nat.iterdir()):
            if not year_dir.is_dir() or not year_dir.name.startswith("year="):
                continue
            year = year_dir.name.replace("year=", "")
            comp = year_dir / "results.csv"
            if comp.is_file():
                contest_year_files["mathcounts-national"][year] = "results.csv"

    # Build slug_index and replace contest_slug strings with compact numeric indices
    slug_set = set()
    for s in result_students:
        for r in s["records"]:
            slug_set.add(r["contest_slug"])
    slug_index = sorted(slug_set)
    slug_to_idx = {s: i for i, s in enumerate(slug_index)}
    for s in result_students:
        for r in s["records"]:
            r["c"] = slug_to_idx[r.pop("contest_slug")]

    # Shorten record keys; key_map maps short -> long for frontend hydration.
    # Student object keys use the same map (nm, rec, st, …).
    KEY_MAP = {
        "y": "year", "rk": "rank", "sc": "score", "aw": "award",
        "dv": "division", "ts": "total_score", "tn": "team_name",
        "sh": "school", "gr": "grade", "tm": "team", "pz": "prize",
        "pl": "place", "su": "subject", "si": "site",
        "mr": "mcp_rank", "mp": "mcp_points", "mc": "mcp_contrib",
        "fs": "finals_score", "as": "algebra_score", "gs": "geometry_score",
        "cs": "combinatorics_score", "ge": "general_score", "th": "theme_score",
        "ir": "international_rank", "ur": "us_rank", "bi": "bmt_student_id",
        "sti": "smt_student_id",
        "cn": "club_name", "t1": "test1", "t2": "test2", "tt": "total",
        "qa": "q10", "st": "state",
        "nm": "name", "gd": "gender", "g26": "grade_in_2026",
        "rec": "records", "al": "aliases", "mw": "mcp_w",
    }
    long_to_short = {v: k for k, v in KEY_MAP.items()}
    for s in result_students:
        for r in s["records"]:
            for long_key in list(r.keys()):
                if long_key in long_to_short:
                    r[long_to_short[long_key]] = r.pop(long_key)
    for s in result_students:
        for long_key in list(s.keys()):
            if long_key in long_to_short:
                s[long_to_short[long_key]] = s.pop(long_key)

    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)

    # Write branch.json for csv-viewer to fetch from current branch
    branch = "main"
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            branch = result.stdout.strip()
    except (subprocess.SubprocessError, FileNotFoundError):
        pass
    with open(REPO_ROOT / "docs" / "branch.json", "w", encoding="utf-8") as f:
        json.dump({"branch": branch}, f)

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        # Student "st" and record "st" (→ state): USPS 2-letter for US; full string if not US. Client expands via us_state_lookup.
        json.dump(
            {
                "slug_index": slug_index,
                "key_map": KEY_MAP,
                "us_state_lookup": ABBR_TO_FULL,
                "students": result_students,
                "contests": contests,
                "contest_year_files": contest_year_files,
                "contest_order": contest_order,
            },
            f,
            ensure_ascii=False,
            separators=(",", ":"),
        )

    print(f"Wrote {len(result_students)} students with records to {OUTPUT_JSON}")

    teams_index = build_teams_index()
    OUTPUT_TEAMS_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_TEAMS_JSON, "w", encoding="utf-8") as f:
        json.dump(teams_index, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Wrote team rosters to {OUTPUT_TEAMS_JSON}")

    with open(OUTPUT_MC_STATE_ROSTERS_JSON, "w", encoding="utf-8") as f:
        json.dump(mc_state_rosters_index, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Wrote MathCounts state rosters to {OUTPUT_MC_STATE_ROSTERS_JSON}")

    # Build competition_data.json for crank.html
    try:
        subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "build_competition_data.py")],
            cwd=REPO_ROOT,
            check=True,
            timeout=30,
        )
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        pass  # Non-fatal; crank page can use stale competition_data.json


if __name__ == "__main__":
    main()
