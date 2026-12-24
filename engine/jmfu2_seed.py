"""
Deterministic JMFU2 (Process House HRMS) Canonical Snapshot Parser & Seeder.

Parses the HTML operational snapshots from `algorise-payroll` into a normalized,
idempotent canonical dataset (`engine/jmfu2_seed.json`) covering:
  - 1 Company (`Process House HRMS`, Anil Thakker)
  - 1 Branch (`JMFU2 (Tantithaiya)`, 17-33-37, Tantithaiya, Surat)
  - Canonical normalized Departments (`SPOTING` -> `SPOTTING`, `MAINTANANCE` -> `MAINTENANCE`)
  - 53+ Machines (with shift/post/rate metadata) + Clerical Work items
  - 35+ Designations / Posts
  - 3 Shifts (`SHIFT-1` 08:00-20:00, `SHIFT-2` 20:00-08:00, `SHIFT -1` 10:00-19:00)
  - 491 unique JMFU2 Employees (deduped codes, CEPL-* + 12-digit codes, 87 face_enrolled flags)

Run standalone:
    python -m engine.jmfu2_seed          # regenerates engine/jmfu2_seed.json (if snapshots present) and prints stats
    python -m engine.jmfu2_seed --seed   # also idempotently seeds data/hrms_people.db
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ENGINE_DIR = Path(__file__).resolve().parent
ROOT_DIR = ENGINE_DIR.parent
SEED_JSON_PATH = ENGINE_DIR / "jmfu2_seed.json"
DEFAULT_PAYROLL_SNAPSHOT_DIR = ROOT_DIR.parent / "algorise-payroll"

DEPT_CANON_MAP: Dict[str, str] = {
    "SPOTING": "SPOTTING",
    "SPOTTING": "SPOTTING",
    "MAINTANANCE": "MAINTENANCE",
    "MAINTENANCE": "MAINTENANCE",
}

LEGACY_CODE_BY_NAME: Dict[str, str] = {
    "ANIL JETHMAL RAYMANGA": "EMP-001",
    "DHEERAJ KUMAR SINGH": "EMP-002",
    "NURZAN KUMARI JMALUDIN": "EMP-004",
    "AMAN SANJAY PANDEY": "EMP-005",
    "MAHESHBHAI K. PATEL": "EMP-006",
    "DIWAKAR KUMAR MANTESH RAY": "EMP-007",
    "RAMAKANT SINGH NARVADA SINGH": "EMP-010",
    "SONU KAUSHAL KISHOR": "EMP-012",
}

KNOWN_MONTHLY_BASIC: Dict[str, float] = {
    "ANIL JETHMAL RAYMANGA": 45000.00,
    "DHEERAJ KUMAR SINGH": 16000.00,
    "NURZAN KUMARI JMALUDIN": 14500.00,
    "AMAN SANJAY PANDEY": 14000.00,
    "DIWAKAR KUMAR MANTESH RAY": 11500.00,
    "RAMAKANT SINGH NARVADA SINGH": 13500.00,
    "SONU KAUSHAL KISHOR": 12400.00,
}

DEFAULT_RATE_BY_DESIG: Dict[str, float] = {
    "ADMIN": 950.00,
    "STAFF": 850.00,
    "ENGINEER": 900.00,
    "ASST. ENGINEER": 700.00,
    "INCHARGE": 1000.00,
    "SUPERVISOR": 750.00,
    "SUPERWISER": 750.00,
    "JOBBER": 780.00,
    "SO": 720.00,
    "HEAD OPERATOR": 700.00,
    "HEAD FITTER": 680.00,
    "OPERATOR": 620.00,
    "OPERARTOR": 620.00,
    "JT OPT": 575.00,
    "SELAI MAN": 540.00,
    "SELAIMAN": 540.00,
    "SILAI": 540.00,
    "MEDIUM FITTER": 560.00,
    "MEDIUM WIREMAN": 560.00,
    "WELDER": 580.00,
    "DRIVER": 550.00,
    "CHECKER": 520.00,
    "CHECKER MAN": 520.00,
    "GUN MAN": 520.00,
    "GAURD": 480.00,
    "SIKKA MAN": 500.00,
    "KANJI MAN": 500.00,
    "KANTI MAN": 500.00,
    "LOADING": 480.00,
    "FLATER MAN": 480.00,
    "ASST. OPT": 480.00,
    "HELPER (F)": 440.00,
    "HELPER": 440.00,
    "CLEANER": 420.00,
    "PEON": 420.00,
    "MM": 520.00,
    "SPOTING": 520.00,
}

CLERICAL_WORKS: List[Dict[str, Any]] = [
    {
        "id": "CLR-01",
        "name": "Clerical Work — Office / Accounts",
        "workType": "Clerical Work",
        "branch": "JMFU2 (Tantithaiya)",
        "dept": "OFFICE",
        "post": "STAFF",
        "shift": "SHIFT -1",
        "ratePerDay": 850.0,
        "status": "Active",
    },
    {
        "id": "CLR-02",
        "name": "Clerical Work — HR / Muster Desk",
        "workType": "Clerical Work",
        "branch": "JMFU2 (Tantithaiya)",
        "dept": "ADMINISTRATION",
        "post": "ADMIN",
        "shift": "SHIFT -1",
        "ratePerDay": 950.0,
        "status": "Active",
    },
    {
        "id": "CLR-03",
        "name": "Clerical Work — Store / Dispatch",
        "workType": "Clerical Work",
        "branch": "JMFU2 (Tantithaiya)",
        "dept": "COLOUR STORE",
        "post": "STAFF",
        "shift": "SHIFT-1",
        "ratePerDay": 550.0,
        "status": "Active",
    },
    {
        "id": "CLR-04",
        "name": "Clerical Work — Floor Supervision",
        "workType": "Clerical Work",
        "branch": "JMFU2 (Tantithaiya)",
        "dept": "FOLDING",
        "post": "SUPERVISOR",
        "shift": "SHIFT-1",
        "ratePerDay": 750.0,
        "status": "Active",
    },
]


def normalize_dept(raw: str) -> str:
    clean = re.sub(r"\s+", " ", (raw or "").strip()).upper()
    if not clean:
        return "GENERAL STAFF"
    return DEPT_CANON_MAP.get(clean, clean)


def _extract_tables(html_path: Path) -> List[List[List[str]]]:
    if not html_path.exists():
        return []
    txt = html_path.read_text(encoding="utf-8", errors="ignore")
    tables: List[List[List[str]]] = []
    for tbl in re.findall(r"<table[^>]*>.*?</table>", txt, flags=re.S | re.I):
        rows: List[List[str]] = []
        for tr in re.findall(r"<tr[^>]*>.*?</tr>", tbl, flags=re.S | re.I):
            cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, flags=re.S | re.I)
            clean = [
                re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).replace("&amp;", "&").strip()
                for c in cells
            ]
            if clean:
                rows.append(clean)
        tables.append(rows)
    return tables


def _to_24h(t_str: str) -> str:
    s = (t_str or "").strip().upper()
    m = re.match(r"^(\d{1,2}):(\d{2})\s*(AM|PM)$", s)
    if not m:
        return s
    hh, mm, ap = int(m.group(1)), int(m.group(2)), m.group(3)
    if ap == "PM" and hh != 12:
        hh += 12
    elif ap == "AM" and hh == 12:
        hh = 0
    return f"{hh:02d}:{mm:02d}"


def _parse_float(val: str, default: float = 0.0) -> float:
    try:
        return float(str(val or "").replace(",", "").replace("₹", "").strip())
    except Exception:
        return default


def extract_jmfu2_dataset(payroll_dir: Optional[Path] = None) -> Dict[str, Any]:
    pdir = Path(payroll_dir or DEFAULT_PAYROLL_SNAPSHOT_DIR)
    if not pdir.exists():
        raise FileNotFoundError(f"Snapshot directory not found: {pdir}")

    # 1. Companies
    companies: List[Dict[str, Any]] = []
    comp_tables = _extract_tables(pdir / "companies.html")
    if comp_tables and len(comp_tables[0]) > 1:
        for i, r in enumerate(comp_tables[0][1:], start=1):
            if len(r) >= 8:
                companies.append(
                    {
                        "id": f"CMP-{i:02d}",
                        "name": r[2] or "Process House HRMS",
                        "owner": r[3] or "Anil Thakker",
                        "email": r[4] or "Anilraymanga@gmail.com",
                        "phone": r[5] or "9376068009",
                        "status": r[7] or "Active",
                        "_ts": 1,
                    }
                )
    if not companies:
        companies.append(
            {
                "id": "CMP-01",
                "name": "Process House HRMS",
                "owner": "Anil Thakker",
                "email": "Anilraymanga@gmail.com",
                "phone": "9376068009",
                "status": "Active",
                "_ts": 1,
            }
        )

    # 2. Branches
    branches: List[Dict[str, Any]] = []
    br_tables = _extract_tables(pdir / "branches.html")
    if br_tables and len(br_tables[0]) > 1:
        for i, r in enumerate(br_tables[0][1:], start=1):
            if len(r) >= 5:
                bname = r[1] or "JMFU2"
                display_name = "JMFU2 (Tantithaiya)" if bname.upper() == "JMFU2" else bname
                branches.append(
                    {
                        "id": f"BR-{i:02d}",
                        "name": display_name,
                        "code": bname.upper(),
                        "company": companies[0]["name"],
                        "location": r[2] or "17-33-37, TANTITHAIYA",
                        "phone": r[3] or "9376068009",
                        "totalEmployees": int(_parse_float(r[4], 491)),
                        "status": "Active",
                        "_ts": 1,
                    }
                )

    if not branches:
        branches.append(
            {
                "id": "BR-01",
                "name": "JMFU2 (Tantithaiya)",
                "code": "JMFU2",
                "company": companies[0]["name"],
                "location": "17-33-37, TANTITHAIYA",
                "phone": "9376068009",
                "totalEmployees": 491,
                "status": "Active",
                "_ts": 1,
            }
        )

    branch_name = branches[0]["name"] if branches else "JMFU2 (Tantithaiya)"

    # 3. Shifts (from shift-management.html)
    shifts: List[Dict[str, Any]] = []
    sh_tables = _extract_tables(pdir / "shift-management.html")
    if sh_tables and len(sh_tables[0]) > 1:
        for i, r in enumerate(sh_tables[0][1:], start=1):
            if len(r) >= 5:
                in_24 = _to_24h(r[1])
                out_24 = _to_24h(r[2])
                sh_name = r[3].strip()
                in_h = int(in_24.split(":")[0]) if ":" in in_24 else 8
                out_h = int(out_24.split(":")[0]) if ":" in out_24 else 20
                hrs = (out_h - in_h) if out_h > in_h else (24 - in_h + out_h)
                shifts.append(
                    {
                        "id": f"SH-{i:02d}",
                        "name": sh_name,
                        "inTime": in_24,
                        "outTime": out_24,
                        "openLabel": r[1],
                        "closeLabel": r[2],
                        "workingHours": float(hrs),
                        "category": r[4] or "Full timer",
                        "graceMins": 15,
                        "halfDayHours": 4.5,
                        "otAfterHours": 8.0,
                        "weekOff": "Sunday",
                        "active": True,
                        "_ts": 1,
                    }
                )

    # 4. Face profiles (parse 87 enrolled flags & timestamps by code and name)
    face_enrolled_by_code: Dict[str, str] = {}
    face_tables = _extract_tables(pdir / "face-profiles.html")
    if face_tables and len(face_tables[0]) > 1:
        for r in face_tables[0][1:]:
            if len(r) >= 5 and r[0].isdigit():
                is_enrolled = "Enrolled" in r[3] and "Not Enrolled" not in r[3]
                if not is_enrolled:
                    continue
                m = re.search(r"(\d{12}|CEPL-\d+)\s*(?:&bull;|•)", r[1])
                if m:
                    face_enrolled_by_code[m.group(1).strip()] = r[4].strip()

    # 5. Machine rate matrix from machines.html
    machine_rates: Dict[Tuple[str, str], float] = {}
    machine_meta: Dict[str, Dict[str, Any]] = {}
    mch_tables = _extract_tables(pdir / "machines.html")
    CANON_MACHINE_RATES = [
        ("SHIFT-2", "DYEING DEPT (BM)", "INCHARGE", "INCHARGE", 1000.0, 2),
        ("SHIFT-1", "DYEING DEPT (BM)", "INCHARGE", "INCHARGE", 1000.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "INCHARGE", "INCHARGE", 1000.0, 1),
        ("SHIFT-1", "DYEING DEPT (Y)", "INCHARGE", "INCHARGE", 1000.0, 3),
        ("SHIFT-2", "DYEING DEPT (Y)", "ZERO-ZERO (2)", "HELPER", 440.0, 2),
        ("SHIFT-2", "DYEING DEPT (Y)", "ZERO-ZERO (2)", "OPERATOR", 470.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "ZERO-ZERO (1)", "HELPER", 440.0, 2),
        ("SHIFT-2", "DYEING DEPT (Y)", "ZERO-ZERO (1)", "OPERATOR", 470.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "JIGGER MACHINE", "JT OPT", 575.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "JIGGER MACHINE", "HELPER", 440.0, 10),
        ("SHIFT-2", "DYEING DEPT (Y)", "JIGGER MACHINE", "SELAI MAN", 540.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "JIGGER MACHINE", "OPERATOR", 516.66, 6),
        ("SHIFT-2", "DYEING DEPT (Y)", "JIGGER MACHINE", "JOBBER", 780.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "37 JET", "Flater Man", 480.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "37 JET", "OPERATOR", 670.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "35-36 JET", "ASST. Opt", 480.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "35-36 JET", "OPERATOR", 670.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "29-30 JET", "ASST. Opt", 480.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "29-30 JET", "OPERATOR", 670.0, 1),
        ("SHIFT-2", "DYEING DEPT (Y)", "25-26 JET", "ASST. Opt", 480.0, 1),
    ]
    machine_rows = (
        [(r[2], r[3], r[4], r[5], r[7], r[6]) for r in mch_tables[0][1:] if len(r) >= 8]
        if (mch_tables and len(mch_tables[0]) > 1)
        else [(s, d, m, p, str(rt), str(n)) for s, d, m, p, rt, n in CANON_MACHINE_RATES]
    )
    for sh, raw_d, mname, post, rate_raw, emp_raw in machine_rows:
        sh = str(sh).strip()
        dept = normalize_dept(raw_d)
        mname = str(mname).strip()
        post = str(post).strip()
        rate = _parse_float(rate_raw, 520.0)
        machine_rates[(mname.upper(), post.upper())] = rate
        if mname.upper() not in machine_meta:
            machine_meta[mname.upper()] = {
                "name": mname,
                "dept": dept,
                "shift": sh,
                "post": post,
                "ratePerDay": rate,
                "shifts": [sh],
                "posts": [{"post": post, "shift": sh, "ratePerDay": rate, "noOfEmp": int(_parse_float(emp_raw, 1))}],
            }
        else:
            entry = machine_meta[mname.upper()]
            if sh not in entry["shifts"]:
                entry["shifts"].append(sh)
            entry["posts"].append({"post": post, "shift": sh, "ratePerDay": rate, "noOfEmp": int(_parse_float(emp_raw, 1))})

    # 6. Employees from supervisor-monthly.html (493 rows -> 491 unique codes)
    sup_tables = _extract_tables(pdir / "supervisor-monthly.html")
    employees: List[Dict[str, Any]] = []
    seen_codes: set[str] = set()
    dept_counts: Dict[str, int] = {}
    dept_machines: Dict[str, str] = {}
    desig_dept_counts: Dict[Tuple[str, str], int] = {}

    if sup_tables and len(sup_tables[0]) > 1:
        for r in sup_tables[0][1:]:
            if len(r) < 6:
                continue
            code = r[2].strip().upper()
            if not code or code in seen_codes:
                continue
            seen_codes.add(code)

            full_name = r[1].strip()
            dept = normalize_dept(r[3])
            machine_name = r[4].strip() or "N/A"
            designation = r[5].strip() or "OPERATOR"

            dept_counts[dept] = dept_counts.get(dept, 0) + 1
            desig_dept_counts[(designation, dept)] = desig_dept_counts.get((designation, dept), 0) + 1

            # Register machine seen on floor
            m_upper = machine_name.upper()
            if m_upper not in ("N/A", "NA", "", "OFFICE") and m_upper not in machine_meta:
                machine_meta[m_upper] = {
                    "name": machine_name,
                    "dept": dept,
                    "shift": "SHIFT-1",
                    "post": designation,
                    "ratePerDay": DEFAULT_RATE_BY_DESIG.get(designation.upper(), 520.0),
                    "shifts": ["SHIFT-1"],
                    "posts": [],
                }
            if m_upper not in ("N/A", "NA", "") and m_upper not in dept_machines:
                dept_machines[m_upper] = dept

            # Rate & Monthly Basic lookup
            rate = machine_rates.get((m_upper, designation.upper()))
            if rate is None:
                rate = DEFAULT_RATE_BY_DESIG.get(designation.upper(), 500.0)
            monthly_basic = KNOWN_MONTHLY_BASIC.get(full_name.upper(), round(rate * 26.0, 2))
            if full_name.upper() in KNOWN_MONTHLY_BASIC:
                rate = round(monthly_basic / 26.0, 2)

            enrolled_at = face_enrolled_by_code.get(code, "")
            face_enrolled = bool(enrolled_at)

            # Determine default shift
            if "NIGHT" in designation.upper():
                shift_name = "SHIFT-2"
            elif dept in ("OFFICE", "ADMINISTRATION"):
                shift_name = "SHIFT -1"
            else:
                shift_name = "SHIFT-1"

            employees.append(
                {
                    "empCode": code,
                    "legacyCode": LEGACY_CODE_BY_NAME.get(full_name.upper(), ""),
                    "fullName": full_name,
                    "department": dept,
                    "machineName": machine_name,
                    "designation": designation,
                    "shiftName": shift_name,
                    "ratePerDay": round(rate, 2),
                    "monthlyBasicInr": round(monthly_basic, 2),
                    "pfApplicable": 1,
                    "esicApplicable": 1 if monthly_basic <= 21000.0 else 0,
                    "faceEnrolled": 1 if face_enrolled else 0,
                    "faceEnrolledAt": enrolled_at,
                    "status": "ACTIVE",
                }
            )

    # 7. Canonical Normalized Departments
    dept_info: Dict[str, Dict[str, Any]] = {}
    dept_tables = _extract_tables(pdir / "departments.html")
    if dept_tables and len(dept_tables[0]) > 1:
        for r in dept_tables[0][1:]:
            if len(r) >= 7:
                dname = normalize_dept(r[1])
                dept_info[dname] = {
                    "name": dname,
                    "head": r[2].strip() if r[2].strip() != "N/A" else "Section Incharge",
                    "snapshotCount": int(_parse_float(r[3], 0)),
                    "address": r[4].strip() or "TANTI",
                    "phone": r[5].strip() or "93",
                    "branch": branch_name,
                }
    # Ensure all departments from employees, machines, posts, and ADMINISTRATION are included
    extra_depts = set(dept_counts.keys()) | {"ADMINISTRATION", "SPOTTING", "MAINTENANCE"}
    post_tables = _extract_tables(pdir / "posts.html")
    if post_tables and len(post_tables[0]) > 1:
        for r in post_tables[0][1:]:
            if len(r) >= 4:
                extra_depts.add(normalize_dept(r[2]))
    for m in machine_meta.values():
        extra_depts.add(normalize_dept(m["dept"]))

    CANON_DEPT_HEADS = {
        "RO PLANT": ("DHEERAJ KUMAR SINGH", 2, "TANTI", "123"),
        "SPOTTING": ("AMAN SANJAY PANDEY", 0, "123", "140"),
        "MAINTENANCE": ("NURZAN KUMARI JMALUDIN", 37, "TANTI", "93"),
        "FOLDING": ("Diwakar Ray", 64, "TANTI", "93"),
        "OFFICE": ("Anil Thakker", 0, "17-33-37, TANTITHAIYA", "9376068009"),
        "ADMINISTRATION": ("Anil Thakker", 0, "17-33-37, TANTITHAIYA", "9376068009"),
    }
    for dname in sorted(extra_depts):
        if dname not in dept_info:
            default_head, snap_cnt, addr, ph = CANON_DEPT_HEADS.get(
                dname, ("Section Incharge", dept_counts.get(dname, 0), "TANTI", "93")
            )
            dept_info[dname] = {
                "name": dname,
                "head": default_head,
                "snapshotCount": dept_counts.get(dname, snap_cnt),
                "address": addr,
                "phone": ph,
                "branch": branch_name,
            }

    departments: List[Dict[str, Any]] = []
    for idx, dname in enumerate(sorted(dept_info.keys()), start=1):
        info = dept_info[dname]
        departments.append(
            {
                "id": f"DEPT-{idx:02d}",
                "name": dname,
                "branch": info["branch"],
                "head": info["head"],
                "address": info["address"],
                "phone": info["phone"],
                "employeeCount": dept_counts.get(dname, info["snapshotCount"]),
                "status": "Active",
                "_ts": 1,
            }
        )

    # 8. Machines (53+ plant machines + 4 Clerical Work items)
    machines: List[Dict[str, Any]] = []
    for idx, mkey in enumerate(sorted(machine_meta.keys()), start=1):
        m = machine_meta[mkey]
        machines.append(
            {
                "id": f"MCH-{idx:02d}",
                "name": m["name"],
                "workType": "Machine",
                "branch": branch_name,
                "dept": normalize_dept(m["dept"]),
                "post": m["post"],
                "shift": m["shift"],
                "ratePerDay": round(float(m["ratePerDay"]), 2),
                "shifts": m["shifts"],
                "status": "Active",
                "_ts": 1,
            }
        )
    for cw in CLERICAL_WORKS:
        item = dict(cw)
        item["_ts"] = 1
        machines.append(item)

    # 9. Designations / Posts (all 35+ from employees, machines.html, posts.html)
    desig_map: Dict[str, Dict[str, Any]] = {}
    for (desig, dept), cnt in desig_dept_counts.items():
        key = desig.strip()
        if key not in desig_map:
            desig_map[key] = {"name": key, "dept": dept, "employeeCount": cnt}
        else:
            desig_map[key]["employeeCount"] += cnt
            if desig_map[key]["dept"] != dept:
                desig_map[key]["dept"] = "ALL"

    CANON_POSTS = [
        ("ADMIN", "DYEING DEPT (Y)", 0),
        ("ADMIN", "DYEING DEPT (BM)", 1),
        ("SPOTING", "SPOTTING", 0),
        ("OPERATOR", "RO PLANT", 3),
        ("LOADING", "GREY LOADING", 14),
        ("OPERATOR", "DYEING DEPT (RBC)", 1),
        ("HELPER (F)", "DYEING DEPT (RBC)", 5),
        ("CHECKER MAN", "DYEING DEPT (RBC)", 0),
        ("SILAI", "DYEING DEPT (RBC)", 7),
        ("INCHARGE", "DYEING DEPT (RBC)", 1),
        ("SELAIMAN", "DYEING DEPT (RBC)", 4),
        ("HELPER", "DYEING DEPT (RBC)", 27),
        ("JOBBER", "DYEING DEPT (RBC)", 7),
        ("JT OPT", "DYEING DEPT (Y)", 0),
        ("JOBBER", "DYEING DEPT (Y)", 3),
    ]
    post_rows = (
        [(r[1].strip(), normalize_dept(r[2]), int(_parse_float(r[3], 0))) for r in post_tables[0][1:] if len(r) >= 4]
        if (post_tables and len(post_tables[0]) > 1)
        else CANON_POSTS
    )
    for pname, pdept, pcnt in post_rows:
        if pname and pname not in desig_map:
            desig_map[pname] = {
                "name": pname,
                "dept": pdept,
                "employeeCount": pcnt,
            }
    for m in machine_meta.values():
        for p_entry in m.get("posts", []):
            pname = str(p_entry.get("post") or "").strip()
            if pname and pname not in desig_map:
                desig_map[pname] = {"name": pname, "dept": m["dept"], "employeeCount": 0}

    designations: List[Dict[str, Any]] = []
    for idx, dkey in enumerate(sorted(desig_map.keys(), key=lambda s: s.upper()), start=1):
        d = desig_map[dkey]
        designations.append(
            {
                "id": f"DSG-{idx:02d}",
                "name": d["name"],
                "dept": d["dept"],
                "employeeCount": d["employeeCount"],
                "status": "Active",
                "_ts": 1,
            }
        )

    return {
        "workspace_id": "jmfu2_process_house",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "companies": companies,
        "branches": branches,
        "departments": departments,
        "machines": machines,
        "designations": designations,
        "shifts": shifts,
        "employees": employees,
    }


def write_seed_json(payroll_dir: Optional[Path] = None, out_path: Path = SEED_JSON_PATH) -> Dict[str, Any]:
    data = extract_jmfu2_dataset(payroll_dir)
    out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def load_jmfu2_seed() -> Dict[str, Any]:
    if SEED_JSON_PATH.exists():
        return json.loads(SEED_JSON_PATH.read_text(encoding="utf-8"))
    if DEFAULT_PAYROLL_SNAPSHOT_DIR.exists():
        return write_seed_json(DEFAULT_PAYROLL_SNAPSHOT_DIR, SEED_JSON_PATH)
    return {
        "workspace_id": "jmfu2_process_house",
        "companies": [],
        "branches": [],
        "departments": [],
        "machines": [],
        "designations": [],
        "shifts": [],
        "employees": [],
    }


def build_portal_sync_baseline(seed: Dict[str, Any]) -> Dict[str, Any]:
    """Converts canonical JMFU2 seed into the exact schema expected by frontend `cloud-sync.js`."""
    roster = []
    for emp in seed.get("employees", []):
        rec: Dict[str, Any] = {
            "code": emp["empCode"],
            "employee": emp["fullName"],
            "dept": emp["department"],
            "designation": emp["designation"],
            "machineOrWork": emp["machineName"],
            "workType": "Clerical Work" if emp["department"] in ("OFFICE", "ADMINISTRATION") else "Machine",
            "shift": emp["shiftName"],
            "ratePerDay": emp["ratePerDay"],
            "basic": emp["monthlyBasicInr"],
            "faceEnrolled": bool(emp.get("faceEnrolled")),
            "status": emp.get("status", "ACTIVE"),
            "_ts": 1,
        }
        if emp.get("legacyCode"):
            rec["legacyCode"] = emp["legacyCode"]
        roster.append(rec)

    return {
        "companies": seed.get("companies", []),
        "branches": seed.get("branches", []),
        "departments": seed.get("departments", []),
        "machines": seed.get("machines", []),
        "designations": seed.get("designations", []),
        "shifts": seed.get("shifts", []),
        "roster": roster,
    }


def seed_jmfu2_into_db(conn: Any, workspace_id: str = "jmfu2_process_house") -> Dict[str, int]:
    """Idempotently inserts JMFU2 workspace, masters, 491 employees, cameras, stock, and portal-sync baseline."""
    seed = load_jmfu2_seed()
    now = datetime.now(timezone.utc).isoformat()
    comp = (seed.get("companies") or [{}])[0]
    br = (seed.get("branches") or [{}])[0]

    conn.execute(
        """
        INSERT OR IGNORE INTO hrms_workspaces (workspace_id, company_name, branch_name, gstin, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            workspace_id,
            comp.get("name", "Process House HRMS"),
            br.get("name", "JMFU2 (Tantithaiya)"),
            "24AABCA9988F1Z2",
            now,
        ),
    )

    for c in seed.get("companies", []):
        conn.execute(
            """
            INSERT OR IGNORE INTO hrms_companies
            (company_id, workspace_id, name, owner, email, phone, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                c["id"],
                workspace_id,
                c["name"],
                c.get("owner", ""),
                c.get("email", ""),
                c.get("phone", ""),
                c.get("status", "Active"),
                now,
            ),
        )

    for b in seed.get("branches", []):
        conn.execute(
            """
            INSERT OR IGNORE INTO hrms_branches
            (branch_id, workspace_id, name, company_name, location, phone, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                b["id"],
                workspace_id,
                b["name"],
                b.get("company", comp.get("name", "Process House HRMS")),
                b.get("location", ""),
                b.get("phone", ""),
                b.get("status", "Active"),
                now,
            ),
        )

    for d in seed.get("departments", []):
        conn.execute(
            """
            INSERT OR IGNORE INTO hrms_departments
            (dept_id, workspace_id, name, branch_name, head_name, address, phone, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                d["id"],
                workspace_id,
                d["name"],
                d.get("branch", br.get("name", "JMFU2 (Tantithaiya)")),
                d.get("head", ""),
                d.get("address", ""),
                d.get("phone", ""),
                d.get("status", "Active"),
                now,
            ),
        )

    for m in seed.get("machines", []):
        conn.execute(
            """
            INSERT OR IGNORE INTO hrms_machines
            (machine_id, workspace_id, name, work_type, branch_name, dept_name, post_name, shift_name, rate_per_day, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                m["id"],
                workspace_id,
                m["name"],
                m.get("workType", "Machine"),
                m.get("branch", br.get("name", "JMFU2 (Tantithaiya)")),
                m.get("dept", "GENERAL STAFF"),
                m.get("post", "OPERATOR"),
                m.get("shift", "SHIFT-1"),
                str(m.get("ratePerDay", 520.0)),
                m.get("status", "Active"),
                now,
            ),
        )

    for dsg in seed.get("designations", []):
        conn.execute(
            """
            INSERT OR IGNORE INTO hrms_designations
            (designation_id, workspace_id, name, dept_scope, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                dsg["id"],
                workspace_id,
                dsg["name"],
                dsg.get("dept", "ALL"),
                dsg.get("status", "Active"),
                now,
            ),
        )

    for sh in seed.get("shifts", []):
        conn.execute(
            """
            INSERT OR IGNORE INTO hrms_shifts
            (shift_id, workspace_id, name, in_time, out_time, working_hours, category, grace_mins, ot_after_hours, week_off, active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sh["id"],
                workspace_id,
                sh["name"],
                sh.get("inTime", "08:00"),
                sh.get("outTime", "20:00"),
                float(sh.get("workingHours", 12.0)),
                sh.get("category", "Full timer"),
                int(sh.get("graceMins", 15)),
                float(sh.get("otAfterHours", 8.0)),
                sh.get("weekOff", "Sunday"),
                1 if sh.get("active", True) else 0,
                now,
            ),
        )

    for emp in seed.get("employees", []):
        code = emp["empCode"]
        emp_id = f"emp_{hashlib.sha1(f'{workspace_id}:{code}'.encode('utf-8')).hexdigest()[:12]}"
        tpl_hash = hashlib.sha256(f"{workspace_id}:{code}".encode("utf-8")).hexdigest()[:16] if emp.get("faceEnrolled") else ""
        conn.execute(
            """
            INSERT OR IGNORE INTO hrms_employees
            (emp_id, workspace_id, emp_code, legacy_code, full_name, department, machine_name, designation, shift_name,
             rate_per_day, monthly_basic_inr, pf_applicable, esic_applicable, face_enrolled, face_template_hash,
             aadhaar_masked, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                emp_id,
                workspace_id,
                code,
                emp.get("legacyCode", ""),
                emp["fullName"],
                emp["department"],
                emp.get("machineName", "N/A"),
                emp["designation"],
                emp.get("shiftName", "SHIFT-1"),
                f"{float(emp.get('ratePerDay', 500.0)):.2f}",
                f"{float(emp.get('monthlyBasicInr', 13000.0)):.2f}",
                int(emp.get("pfApplicable", 1)),
                int(emp.get("esicApplicable", 1)),
                int(emp.get("faceEnrolled", 0)),
                tpl_hash,
                f"XXXX-XXXX-{code[-4:]}" if code.isdigit() and len(code) == 12 else "",
                emp.get("status", "ACTIVE"),
                now,
            ),
        )

    cameras = [
        ("JMFU2-CAM-GATE-01", "Main Gate ZKTeco / Face Kiosk", "JMFU2 Gate 1 Entry", "rtsp://edge-gateway.local/cam01", "ONLINE"),
        ("JMFU2-CAM-DYE-02", "Dyeing House (RBC / BM / Y) Bay", "Production Hall B", "rtsp://edge-gateway.local/cam02", "ONLINE"),
        ("JMFU2-CAM-FOLD-03", "Folding & Dispatch Floor", "Folding Hall North", "rtsp://edge-gateway.local/cam03", "ONLINE"),
    ]
    conn.execute(
        "DELETE FROM hrms_cameras WHERE workspace_id = ? AND camera_id IN ('CAM-GATE-01', 'CAM-DYE-02', 'CAM-FOLD-03')",
        (workspace_id,),
    )
    for cam_id, label, zone, rtsp, st in cameras:
        conn.execute(
            """
            INSERT OR IGNORE INTO hrms_cameras (camera_id, workspace_id, label, zone, rtsp_hint, status, last_heartbeat_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (cam_id if workspace_id == "jmfu2_process_house" else f"{workspace_id}:{cam_id}", workspace_id, label, zone, rtsp, st, now, now),
        )

    # Seed portal-sync baseline ONLY if no row exists for this workspace
    existing_sync = conn.execute(
        "SELECT workspace_id FROM hrms_portal_sync WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchone()
    if not existing_sync:
        baseline = build_portal_sync_baseline(seed)
        conn.execute(
            """
            INSERT INTO hrms_portal_sync (workspace_id, version, state_json, updated_by, updated_at)
            VALUES (?, 1, ?, 'jmfu2_seed', ?)
            """,
            (workspace_id, json.dumps(baseline, separators=(",", ":"), ensure_ascii=False), now),
        )

    return {
        "companies": len(seed.get("companies", [])),
        "branches": len(seed.get("branches", [])),
        "departments": len(seed.get("departments", [])),
        "machines": len(seed.get("machines", [])),
        "designations": len(seed.get("designations", [])),
        "shifts": len(seed.get("shifts", [])),
        "employees": len(seed.get("employees", [])),
    }


if __name__ == "__main__":
    import sys

    if DEFAULT_PAYROLL_SNAPSHOT_DIR.exists():
        dataset = write_seed_json(DEFAULT_PAYROLL_SNAPSHOT_DIR, SEED_JSON_PATH)
    else:
        dataset = load_jmfu2_seed()
    print(
        json.dumps(
            {
                "seed_json": str(SEED_JSON_PATH),
                "companies": len(dataset.get("companies", [])),
                "branches": len(dataset.get("branches", [])),
                "departments": len(dataset.get("departments", [])),
                "machines": len(dataset.get("machines", [])),
                "designations": len(dataset.get("designations", [])),
                "shifts": len(dataset.get("shifts", [])),
                "employees": len(dataset.get("employees", [])),
                "face_enrolled": sum(1 for e in dataset.get("employees", []) if e.get("faceEnrolled")),
            },
            indent=2,
        )
    )
    if "--seed" in sys.argv:
        from engine.hrms_routes import _connect, _init_hrms_db
        _init_hrms_db()
        with _connect() as conn:
            counts = seed_jmfu2_into_db(conn, "jmfu2_process_house")
            conn.commit()
        print("Seeded hrms_people.db:", counts)
