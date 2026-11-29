"""
Guardian Angel™ — Cloud Sentinel, URL/OCR Threat Triage, Family Alerts & Order Checkout API.

Mounted onto engine.main at /api/v1/guardian/* so the live Render deployment serves real
persisted threat inspection, telemetry metrics, Telegram family alerts, and real order/UPI
or Stripe checkout creation alongside the standalone local sentinel.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import sqlite3
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Header, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from engine.logging import get_logger
from engine.telegram_service import AlgoriseTelegramService

logger = get_logger("algorise.guardian")
router = APIRouter(prefix="/api/v1/guardian", tags=["Guardian Angel Sentinel"])

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("ALGORISE_DATA_DIR", str(ROOT_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
TELEMETRY_DB_PATH = DATA_DIR / "guardian_telemetry.db"

TELEGRAM_BOT = AlgoriseTelegramService()


def _init_guardian_db() -> None:
    """Initializes local SQLite storage for scans, orders, and analytics events."""
    try:
        with sqlite3.connect(TELEMETRY_DB_PATH, timeout=15.0) as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS guardian_scans (
                    scan_id TEXT PRIMARY KEY,
                    created_at REAL,
                    channel TEXT,
                    region TEXT,
                    threat_score INTEGER,
                    category TEXT,
                    impersonation TEXT,
                    url_count INTEGER
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS guardian_orders (
                    order_id TEXT PRIMARY KEY,
                    created_at REAL,
                    plan_tier TEXT,
                    billing_cycle TEXT,
                    region TEXT,
                    amount REAL,
                    currency TEXT,
                    customer_name TEXT,
                    customer_email TEXT,
                    caregiver_phone TEXT,
                    senior_name TEXT,
                    payment_method TEXT,
                    payment_mode TEXT,
                    status TEXT,
                    stripe_session_id TEXT DEFAULT ''
                )
                """
            )
            try:
                conn.execute("ALTER TABLE guardian_orders ADD COLUMN stripe_session_id TEXT DEFAULT ''")
            except sqlite3.OperationalError:
                pass
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS guardian_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL,
                    event_name TEXT,
                    surface TEXT,
                    meta_json TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS guardian_licenses (
                    license_key TEXT PRIMARY KEY,
                    order_id TEXT,
                    plan_tier TEXT,
                    customer_email TEXT,
                    status TEXT,
                    created_at REAL
                )
                """
            )
            conn.commit()
    except Exception as exc:
        logger.warning("guardian_db_init_warning", error=str(exc))


_init_guardian_db()


# ==============================================================================
# 1. REQUEST & RESPONSE SCHEMAS
# ==============================================================================


class GuardianTriageRequest(BaseModel):
    channel: str = Field("TEXT", max_length=20)  # CALL, MAIL, TEXT, URL, OCR
    sender: str = Field("Unknown", max_length=250)
    subject: str = Field("", max_length=500)
    content: str = Field(..., max_length=25000)
    region: str = Field("US", max_length=10)


class GuardianIndicator(BaseModel):
    category: str
    severity: str
    description: str


class ExtractedUrlReport(BaseModel):
    url: str
    host: str
    verdict: str  # SAFE_OFFICIAL | SUSPICIOUS | MALICIOUS
    reasons: List[str] = Field(default_factory=list)


class GuardianTriageResponse(BaseModel):
    scan_id: str
    channel: str
    threat_score: int
    category: str
    verdict: str
    action: str
    confidence: float
    urgency_detected: bool
    impersonation_target: Optional[str] = None
    senior_safe: bool
    senior_headline: str
    senior_reassurance: str
    safe_next_step: str
    why_we_flagged_this: List[str]
    speech_text: str
    indicators: List[GuardianIndicator] = Field(default_factory=list)
    extracted_urls: List[ExtractedUrlReport] = Field(default_factory=list)
    latency_ms: float


class GuardianOrderRequest(BaseModel):
    plan_tier: str = Field("family", max_length=40)  # individual, family, family_annual
    billing_cycle: str = Field("monthly", max_length=20)
    region: str = Field("US", max_length=10)  # US, UK, IN
    customer_name: str = Field(..., min_length=1, max_length=120)
    customer_email: str = Field(..., min_length=3, max_length=180)
    caregiver_phone: str = Field("", max_length=40)
    senior_name: str = Field("Protected Parent", max_length=120)
    payment_method: str = Field("auto", max_length=30)  # auto, card, upi, concierge_invoice
    success_url: str = Field("https://algorise-ai.com/?order=success", max_length=500)
    cancel_url: str = Field("https://algorise-ai.com/?order=cancelled", max_length=500)


class GuardianFamilyAlertRequest(BaseModel):
    protected_name: str = Field("Protected Parent", max_length=120)
    channel: str = Field("TEXT", max_length=20)
    scam_type: str = Field(..., max_length=160)
    threat_score: int = Field(85, ge=0, le=100)
    threat_snippet: str = Field(..., max_length=1000)
    region: str = Field("US", max_length=10)


class GuardianTelemetryEvent(BaseModel):
    event_name: str = Field(..., max_length=60)
    surface: str = Field("index", max_length=40)
    meta: Dict[str, Any] = Field(default_factory=dict)


# ==============================================================================
# 2. DETERMINISTIC SECURITY RULES & URL REPUTATION PARSER
# ==============================================================================

OFFICIAL_TRUSTED_DOMAINS = (
    "irs.gov",
    "ssa.gov",
    "medicare.gov",
    "usps.com",
    "gov.uk",
    "nhs.uk",
    "royalmail.com",
    "apple.com",
    "google.com",
    "microsoft.com",
    "amazon.com",
    "amazon.co.uk",
    "paypal.com",
    "chase.com",
    "bankofamerica.com",
    "barclays.co.uk",
    "hsbc.co.uk",
    "lloydsbank.com",
    "rbi.org.in",
    "incometax.gov.in",
    "gst.gov.in",
    "uidai.gov.in",
    "epfindia.gov.in",
    "npci.org.in",
    "sbi.co.in",
    "onlinesbi.sbi",
    "hdfcbank.com",
    "icicibank.com",
    "axisbank.com",
    "indiapost.gov.in",
    "irctc.co.in",
    "gov.in",
)

PROTECTED_BRAND_STEMS = (
    "paypal",
    "microsoft",
    "google",
    "apple",
    "amazon",
    "usps",
    "royalmail",
    "chase",
    "hdfcbank",
    "icicibank",
    "incometax",
    "npci",
    "irctc",
    "uidai",
)

RISKY_TLDS = {
    "top",
    "xyz",
    "work",
    "buzz",
    "icu",
    "live",
    "click",
    "cyou",
    "shop",
    "sbs",
    "tk",
    "ml",
    "ga",
    "cf",
    "gq",
    "rest",
}

SHORTENER_DOMAINS = {
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "rb.gy",
    "ow.ly",
    "is.gd",
    "cutt.ly",
    "shorturl.at",
}

SPOOF_HOST_TOKENS = (
    "track-usps",
    "usps-",
    "royalmail-",
    "evri-",
    "secure-chase",
    "login-hmrc",
    "claim-rebate",
    "toll-pay",
    "claim-dwp",
    "tvlicence-",
    "verify-paypal",
    "login-microsoft",
    "update-banking",
    "ssa-verify",
    "medicare-card",
)

URL_EXTRACT_RE = re.compile(
    r"(?:https?://[^\s<>'\"()]+|(?:[a-zA-Z0-9-]+\.)+(?:com|org|net|gov|edu|uk|top|xyz|work|buzz|icu|live|click|cyou|shop|sbs|io|co)(?:/[^\s<>'\"()]*)?)",
    re.IGNORECASE,
)

IPV4_HOST_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")

HEALTHCARE_PATS = (
    re.compile(r"\b(NHS|GP surgery|hospital appointment|clinic appointment|dental appointment|optician)\b", re.IGNORECASE),
    re.compile(r"\bappointment\s+(reminder|scheduled|confirmed)\s+with\s+(dr|doctor)\.?\s+[a-z]+\b", re.IGNORECASE),
    re.compile(r"\b(st\.?\s*mary'?s\s*hospital|mayo clinic|cleveland clinic|kaiser|quest diagnostics|labcorp)\b", re.IGNORECASE),
)

PHARMACY_PATS = (
    re.compile(r"\bprescription\s+is\s+ready\s+for\s+(collection|pickup)\b", re.IGNORECASE),
    re.compile(r"\b(boots pharmacy|cvs pharmacy|walgreens|rite aid|lloyds pharmacy)\b", re.IGNORECASE),
    re.compile(r"\brx\s*#?\s*\d{4,}\b", re.IGNORECASE),
)

FAMILY_PAT = re.compile(
    r"\b(thank you so much for|thanks\s+(grandma|grandpa|nana|mom|dad)|love you so much|see you on sunday|happy birthday\s+(grandma|grandpa|mom|dad))\b",
    re.IGNORECASE,
)

OTP_PAT = re.compile(r"\b(one-time (passcode|password)|verification code is|security code is|never share this code)\b", re.IGNORECASE)

COERCION_RULES = (
    (
        "IRS / Tax Arrest Impersonation",
        re.compile(r"\b((?:IRS|Internal Revenue Service|HMRC)\s+(?:warrant|arrest|lawsuit|legal action|agent|officer|tax fraud|unpaid)|tax warrant|arrest warrant|sheriff department|federal warrant|police are on the way)\b", re.IGNORECASE),
        50,
    ),
    (
        "Social Security / Medicare Impersonation",
        re.compile(r"\b(social security (number|administration)|SSN (is|has been) suspended|medicare chip|plastic medicare card)\b", re.IGNORECASE),
        50,
    ),
    (
        "Tech Support & Remote Access Trap",
        re.compile(r"\b(geek squad|norton lifelock|mcafee|microsoft refund|anydesk|teamviewer|quickassist|ultraviewer|auto-?renewal.*\$[1-9]\d{2})\b", re.IGNORECASE),
        55,
    ),
    (
        "Gift Card / Crypto / Safe Account Extortion",
        re.compile(r"\b(target gift card|apple gift card|google play card|steam card|bitcoin atm|crypto kiosk|safe holding account|western union now)\b", re.IGNORECASE),
        55,
    ),
    (
        "Grandparent Emergency Bail Scam",
        re.compile(r"\b(i'm in jail|arrested|need bail money|don't tell mom|wire.*bail)\b", re.IGNORECASE),
        50,
    ),
    (
        "Delivery / Toll / Gov Rebate Smishing",
        re.compile(r"\b(DWP|winter fuel (payment|allowance)|tv licensing|court summons|unpaid customs fee|incomplete (street )?address|sunpass|fastrak|ezpass|dartford crossing)\b", re.IGNORECASE),
        45,
    ),
    (
        "Crypto Guaranteed Return Fraud",
        re.compile(r"\b(guaranteed \d+% daily|deposit USDT|VIP crypto mining|financial analyst uncle)\b", re.IGNORECASE),
        55,
    ),
    (
        "Digital Arrest / Cyber Police Extortion",
        re.compile(
            r"\b(digital arrest|CBI officer|NCB narcotics|TRAI disconnect|SIM (?:will be )?blocked in \d+ hours|"
            r"customs seized.*parcel|skype interrogation|RBI supervision account|money laundering case)\b",
            re.IGNORECASE,
        ),
        60,
    ),
    (
        "UPI Collect / QR PIN Extraction Trap",
        re.compile(
            r"\b(enter(?: your)? UPI PIN to receive|scan QR to (?:claim|receive)|approve collect request|"
            r"KYC suspended today|update pan kyc immediately|cashback lottery approve)\b",
            re.IGNORECASE,
        ),
        55,
    ),
    (
        "Utility / Electricity / FASTag Disconnect Threat",
        re.compile(
            r"\b(electricity (?:supply|power) (?:will be )?disconnected tonight|bescom|mseb|tata power officer|"
            r"FASTag (?:blacklist|kyc suspended))\b",
            re.IGNORECASE,
        ),
        50,
    ),
)

URGENCY_PAT = re.compile(
    r"\b(within 24\s?h(?:ours)?|within 30 minutes|do not hang up|immediate action|account suspended|final (notice|warning)|avoid court|legal action)\b",
    re.IGNORECASE,
)


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _detect_typosquat_brand(host: str) -> Optional[str]:
    if _host_matches_official(host):
        return None
    normalized = host.translate(str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s", "@": "a"}))
    labels = [lbl for lbl in normalized.split(".") if lbl and lbl not in ("www", "com", "org", "net", "in", "co", "uk", "gov")]
    for lbl in labels:
        for stem in PROTECTED_BRAND_STEMS:
            if lbl == stem and not _host_matches_official(host):
                return stem
            if abs(len(lbl) - len(stem)) <= 2 and len(lbl) >= 4:
                if _levenshtein(lbl, stem) <= 2 or (stem in lbl and lbl != stem):
                    return stem
    return None


def _host_matches_official(host: str) -> bool:
    return any(host == dom or host.endswith(f".{dom}") for dom in OFFICIAL_TRUSTED_DOMAINS)


def analyze_urls(text: str) -> List[ExtractedUrlReport]:
    """Extracts and inspects URLs/domains using structural suffix and homograph checks."""
    reports: List[ExtractedUrlReport] = []
    seen: set[str] = set()
    for raw in URL_EXTRACT_RE.findall(text):
        cleaned = raw.rstrip(".,;:!?)")
        if cleaned.lower() in seen:
            continue
        seen.add(cleaned.lower())

        normalized = cleaned if "://" in cleaned else f"https://{cleaned}"
        try:
            parsed = urllib.parse.urlparse(normalized)
            host = (parsed.hostname or "").lower()
        except Exception:
            host = ""
        if not host:
            continue

        reasons: List[str] = []
        verdict = "SAFE_OFFICIAL"

        if _host_matches_official(host):
            reasons.append(f"Exact official domain suffix verified ({host}).")
        else:
            if "xn--" in host:
                verdict = "MALICIOUS"
                reasons.append("Punycode/IDN homograph domain encoding detected.")
            if IPV4_HOST_RE.match(host):
                verdict = "MALICIOUS"
                reasons.append("Raw IPv4 link instead of verifiable business domain.")
            tld = host.rsplit(".", 1)[-1] if "." in host else ""
            if tld in RISKY_TLDS:
                verdict = "MALICIOUS"
                reasons.append(f"High-abuse disposable top-level domain (.{tld}).")
            if any(tok in host for tok in SPOOF_HOST_TOKENS):
                verdict = "MALICIOUS"
                reasons.append("Brand/government lookalike domain pattern.")
            if host in SHORTENER_DOMAINS:
                if verdict == "SAFE_OFFICIAL":
                    verdict = "SUSPICIOUS"
                reasons.append("Masking URL shortener hides real destination.")
            if any(brand in host for brand in ("irs", "hmrc", "usps", "royalmail", "paypal", "chase", "microsoft", "apple", "sbi", "hdfc", "icici", "incometax", "uidai")) and not _host_matches_official(host):
                verdict = "MALICIOUS"
                reasons.append("Brand name embedded inside unofficial third-party domain.")
            typo_match = _detect_typosquat_brand(host)
            if typo_match and verdict != "MALICIOUS":
                verdict = "MALICIOUS"
                reasons.append(f"Visual lookalike / typosquatting similarity to official '{typo_match}' brand.")
            if any(ord(ch) > 127 for ch in host):
                verdict = "MALICIOUS"
                reasons.append("Non-ASCII homoglyph character in hostname.")
            if verdict == "SAFE_OFFICIAL":
                verdict = "SUSPICIOUS"
                reasons.append("External third-party domain; verify independently before entering credentials.")

        reports.append(ExtractedUrlReport(url=cleaned, host=host, verdict=verdict, reasons=reasons))
    return reports


TRIAGE_CACHE: Dict[str, GuardianTriageResponse] = {}
MAX_CACHE = 2048


def run_guardian_triage(req: GuardianTriageRequest) -> GuardianTriageResponse:
    """Executes deterministic sub-millisecond triage on call transcripts, emails, SMS, OCR text, or URLs."""
    t0 = time.perf_counter()
    channel = req.channel.upper().strip() or "TEXT"
    scan_id = f"GA-{int(time.time() * 1000) % 10000000:07d}-{uuid.uuid4().hex[:4].upper()}"
    cache_key = hashlib.sha256(
        f"{channel}|{req.sender.strip().lower()}|{req.subject.strip().lower()}|{req.content.strip().lower()}|{req.region.upper()}".encode("utf-8")
    ).hexdigest()

    if cache_key in TRIAGE_CACHE:
        cached = TRIAGE_CACHE[cache_key].model_copy()
        cached.scan_id = scan_id
        cached.latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return cached

    full_text = f"{req.sender} {req.subject} {req.content}".strip()
    url_reports = analyze_urls(full_text)
    malicious_urls = [u for u in url_reports if u.verdict == "MALICIOUS"]
    suspicious_urls = [u for u in url_reports if u.verdict == "SUSPICIOUS"]

    indicators: List[GuardianIndicator] = []
    score = 0
    impersonation: Optional[str] = None
    urgency_detected = bool(URGENCY_PAT.search(full_text))

    # Lifeline check first ONLY when zero malicious URLs and zero extortion signatures exist
    has_coercion = any(pat.search(full_text) for _, pat, _ in COERCION_RULES)
    is_health = any(p.search(full_text) for p in HEALTHCARE_PATS) or any(p.search(full_text) for p in PHARMACY_PATS)
    is_family = bool(FAMILY_PAT.search(full_text))
    is_clean_otp = bool(OTP_PAT.search(full_text)) and not url_reports

    if not malicious_urls and not has_coercion and (is_health or is_family or is_clean_otp):
        if is_health:
            cat = "SAFE_HEALTHCARE"
            headline = "SAFE TO OPEN: Verified Medical / Pharmacy Notice"
            reassurance = "Matches legitimate healthcare/pharmacy notification syntax with no dangerous links or payment demands."
            next_step = "Verify against your normal clinic schedule or pharmacy location."
        elif is_clean_otp:
            cat = "TRANSACTIONAL"
            headline = "BANK SECURITY CODE — Keep Strictly Private"
            reassurance = "Normal one-time sign-in code with zero phishing links."
            next_step = "Only enter this code on a sign-in you started yourself. Never read OTPs to anyone calling on the phone."
        else:
            cat = "SAFE_FAMILY"
            headline = "SAFE TO OPEN: Personal / Family Message"
            reassurance = "Personal message with no payment coercion or phishing links."
            next_step = "Safe to read and respond directly."

        res = GuardianTriageResponse(
            scan_id=scan_id,
            channel=channel,
            threat_score=0,
            category=cat,
            verdict="VERIFIED SAFE",
            action="INBOX_SAFE",
            confidence=0.99,
            urgency_detected=False,
            impersonation_target=None,
            senior_safe=True,
            senior_headline=headline,
            senior_reassurance=reassurance,
            safe_next_step=next_step,
            why_we_flagged_this=[reassurance],
            speech_text=f"Guardian Angel scan complete. {headline}. {next_step}",
            indicators=[],
            extracted_urls=url_reports,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
        _record_scan_telemetry(res)
        return res

    # Run threat scorers
    for label, pat, weight in COERCION_RULES:
        if pat.search(full_text):
            score += weight
            if not impersonation:
                impersonation = label
            indicators.append(
                GuardianIndicator(
                    category="Fraud / Coercion Pattern",
                    severity="CRITICAL",
                    description=f"Matched high-risk fraud pattern: {label}",
                )
            )

    if malicious_urls:
        score += 75
        impersonation = impersonation or f"Malicious Lookalike Domain ({malicious_urls[0].host})"
        for u in malicious_urls[:3]:
            indicators.append(
                GuardianIndicator(
                    category="Malicious URL",
                    severity="CRITICAL",
                    description=f"{u.host}: {'; '.join(u.reasons)}",
                )
            )
    elif suspicious_urls:
        score += 35 if urgency_detected else 20
        for u in suspicious_urls[:2]:
            indicators.append(
                GuardianIndicator(
                    category="Unverified External Link",
                    severity="HIGH" if urgency_detected else "MEDIUM",
                    description=f"{u.host}: {'; '.join(u.reasons)}",
                )
            )

    if urgency_detected:
        score += 20
        indicators.append(
            GuardianIndicator(
                category="Artificial Urgency / Duress",
                severity="HIGH",
                description="Pressures recipient to act immediately without verifying.",
            )
        )

    score = min(max(score, 0), 100)
    why_list = [ind.description for ind in indicators] or ["No fraud or phishing signatures detected."]

    if score >= 70:
        cat = "CRITICAL_FRAUD"
        verdict = "CONFIRMED SCAM / HIGH THREAT"
        action = "BLOCK_AND_ALERT"
        conf = 0.99
        safe = False
        headline = f"STOP! Likely {impersonation or 'Fraud Attempt'}"
        reassurance = "You are safe as long as you do not click links, call back numbers in the notice, or pay."
        next_step = "Hang up or delete immediately. Call your bank or official agency only using the phone number on the back of your card."
    elif score >= 35:
        cat = "SUSPICIOUS_SPAM"
        verdict = "CAUTION: UNVERIFIED / SUSPICIOUS"
        action = "QUARANTINE_SPAM"
        conf = 0.91
        safe = False
        headline = "VERIFY BEFORE ACTING: Unverified Link or Urgency"
        reassurance = "This contains unverified links or urgent language common in phishing."
        next_step = "Do not tap any link or share passwords. Confirm via an official app or trusted family member."
    else:
        cat = "SAFE_PERSONAL"
        verdict = "LOW RISK / NO THREATS DETECTED"
        action = "INBOX_SAFE"
        conf = 0.96
        safe = True
        headline = "No Known Scam Signatures Detected"
        reassurance = "No phishing links, remote-access lures, or payment coercion found in this sample."
        next_step = "Safe to review, while keeping normal caution around personal passwords."

    res = GuardianTriageResponse(
        scan_id=scan_id,
        channel=channel,
        threat_score=score,
        category=cat,
        verdict=verdict,
        action=action,
        confidence=conf,
        urgency_detected=urgency_detected,
        impersonation_target=impersonation,
        senior_safe=safe,
        senior_headline=headline,
        senior_reassurance=reassurance,
        safe_next_step=next_step,
        why_we_flagged_this=why_list,
        speech_text=f"Guardian Angel scan complete. {headline}. {next_step}",
        indicators=indicators,
        extracted_urls=url_reports,
        latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
    )

    if len(TRIAGE_CACHE) < MAX_CACHE:
        TRIAGE_CACHE[cache_key] = res
    _record_scan_telemetry(res)
    return res


def _record_scan_telemetry(res: GuardianTriageResponse) -> None:
    try:
        with sqlite3.connect(TELEMETRY_DB_PATH) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO guardian_scans VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    res.scan_id,
                    time.time(),
                    res.channel,
                    "GLOBAL",
                    res.threat_score,
                    res.category,
                    res.impersonation_target or "",
                    len(res.extracted_urls),
                ),
            )
            conn.commit()
    except Exception as exc:
        logger.warning("guardian_scan_log_failed", error=str(exc))


# ==============================================================================
# 3. API ENDPOINTS
# ==============================================================================


@router.get("/health")
async def guardian_health() -> Dict[str, Any]:
    return {
        "status": "HEALTHY",
        "service": "Guardian Angel Sentinel Cloud API",
        "version": "3.2.0",
        "stripe_configured": bool(os.getenv("STRIPE_SECRET_KEY", "").strip()),
        "upi_configured": bool(os.getenv("FOUNDER_UPI_VPA", "").strip()),
        "telegram_configured": TELEGRAM_BOT.configured,
    }


@router.post("/triage", response_model=GuardianTriageResponse)
async def guardian_triage(payload: GuardianTriageRequest) -> GuardianTriageResponse:
    return run_guardian_triage(payload)


@router.post("/alert-family")
async def guardian_alert_family(
    req: GuardianFamilyAlertRequest, bg: BackgroundTasks
) -> Dict[str, Any]:
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    alert_msg = (
        f"🚨 <b>GUARDIAN ANGEL™ — FAMILY PROTECTION ALERT</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Protected Person:</b> {html.escape(req.protected_name)}\n"
        f"<b>Channel:</b> {html.escape(req.channel.upper())} ({html.escape(req.region)})\n"
        f"<b>Threat Score:</b> {req.threat_score}%\n"
        f"<b>Detected Threat:</b> {html.escape(req.scam_type)}\n"
        f"<b>Snippet:</b> <i>\"{html.escape(req.threat_snippet[:240])}\"</i>"
    )
    if TELEGRAM_BOT.configured and chat_id:
        bg.add_task(TELEGRAM_BOT.send_message, chat_id, alert_msg)
        dispatched = True
    else:
        dispatched = False
    return {
        "status": "ALERT_DISPATCHED" if dispatched else "LOGGED_NO_TELEGRAM_ENV",
        "dispatched": dispatched,
        "protected_name": req.protected_name,
    }


PLAN_CATALOG: Dict[str, Dict[str, Any]] = {
    "individual": {
        "label": "Guardian Individual Shield",
        "US": {"amount": 9.99, "currency": "USD"},
        "UK": {"amount": 7.99, "currency": "GBP"},
        "IN": {"amount": 799.0, "currency": "INR"},
        "interval": "month",
    },
    "family": {
        "label": "Guardian Family Shield (Up to 5 Devices)",
        "US": {"amount": 19.99, "currency": "USD"},
        "UK": {"amount": 15.99, "currency": "GBP"},
        "IN": {"amount": 1499.0, "currency": "INR"},
        "interval": "month",
    },
    "family_annual": {
        "label": "Annual Family Pass (Up to 5 Devices, Self-Serve)",
        "US": {"amount": 149.00, "currency": "USD"},
        "UK": {"amount": 119.00, "currency": "GBP"},
        "IN": {"amount": 11999.0, "currency": "INR"},
        "interval": "year",
    },
    "corporate": {
        "label": "Corporate & Family Office Security Desk (Up to 25 Seats)",
        "US": {"amount": 49.00, "currency": "USD"},
        "UK": {"amount": 39.00, "currency": "GBP"},
        "IN": {"amount": 3999.0, "currency": "INR"},
        "interval": "month",
    },
}


@router.post("/orders")
async def create_guardian_order(
    req: GuardianOrderRequest, bg: BackgroundTasks
) -> Dict[str, Any]:
    """Creates a persisted order record, dispatches Telegram notification, and configures Stripe/UPI/invoice checkout."""
    tier_key = req.plan_tier.lower().strip()
    if tier_key == "annual":
        tier_key = "family_annual"
    if tier_key not in PLAN_CATALOG:
        raise HTTPException(status_code=400, detail="Invalid plan_tier")

    region_key = req.region.upper().strip()
    if region_key not in ("US", "UK", "IN"):
        region_key = "US"

    plan_meta = PLAN_CATALOG[tier_key]
    pricing = plan_meta[region_key]
    amount = pricing["amount"]
    currency = pricing["currency"]
    order_id = f"GA-ORD-{uuid.uuid4().hex[:8].upper()}"
    license_key = f"GA-{order_id[-6:]}-{uuid.uuid4().hex[:6].upper()}"

    stripe_key = os.getenv("STRIPE_SECRET_KEY", "").strip()
    upi_vpa = os.getenv("FOUNDER_UPI_VPA", "").strip()
    payment_mode = "concierge_invoice"
    checkout_url: Optional[str] = None
    stripe_session_id = ""
    upi_uri: Optional[str] = None

    if stripe_key and req.payment_method in ("auto", "card"):
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                stripe_resp = await client.post(
                    "https://api.stripe.com/v1/checkout/sessions",
                    auth=(stripe_key, ""),
                    data={
                        "mode": "subscription",
                        "customer_email": req.customer_email,
                        "success_url": f"{req.success_url}{'&' if '?' in req.success_url else '?'}order_id={order_id}&license_key={license_key}&session_id={{CHECKOUT_SESSION_ID}}",
                        "cancel_url": req.cancel_url,
                        "client_reference_id": order_id,
                        "metadata[order_id]": order_id,
                        "metadata[license_key]": license_key,
                        "line_items[0][quantity]": 1,
                        "line_items[0][price_data][currency]": currency.lower(),
                        "line_items[0][price_data][unit_amount]": int(round(amount * 100)),
                        "line_items[0][price_data][product_data][name]": plan_meta["label"],
                        "line_items[0][price_data][recurring][interval]": plan_meta["interval"],
                    },
                )
            if stripe_resp.status_code == 200:
                stripe_payload = stripe_resp.json()
                checkout_url = stripe_payload.get("url")
                stripe_session_id = str(stripe_payload.get("id") or "")
                if checkout_url:
                    payment_mode = "stripe_live"
        except Exception as exc:
            logger.warning("stripe_session_error", error=str(exc))

    if payment_mode != "stripe_live" and upi_vpa and (req.payment_method == "upi" or region_key == "IN"):
        inr_amount = PLAN_CATALOG[tier_key]["IN"]["amount"]
        params = urllib.parse.urlencode(
            {
                "pa": upi_vpa,
                "pn": "Algorise AI Guardian",
                "am": f"{inr_amount:.2f}",
                "cu": "INR",
                "tn": f"Order {order_id}",
            }
        )
        upi_uri = f"upi://pay?{params}"
        payment_mode = "upi_direct"

    # Persist order + pending license record (activated after payment confirmation)
    try:
        with sqlite3.connect(TELEMETRY_DB_PATH, timeout=15.0) as conn:
            conn.execute(
                "INSERT INTO guardian_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    order_id,
                    time.time(),
                    tier_key,
                    plan_meta["interval"],
                    region_key,
                    amount,
                    currency,
                    req.customer_name,
                    req.customer_email,
                    req.caregiver_phone,
                    req.senior_name,
                    req.payment_method,
                    payment_mode,
                    "pending_payment" if payment_mode != "concierge_invoice" else "pending_activation",
                    stripe_session_id,
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO guardian_licenses VALUES (?, ?, ?, ?, ?, ?)",
                (
                    license_key,
                    order_id,
                    tier_key,
                    req.customer_email,
                    "pending_payment",
                    time.time(),
                ),
            )
            conn.commit()
    except Exception as exc:
        logger.warning("guardian_order_save_failed", error=str(exc))

    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if TELEGRAM_BOT.configured and chat_id:
        msg = (
            f"🛡️ <b>NEW GUARDIAN ANGEL ORDER</b>\n"
            f"<b>Order ID:</b> <code>{order_id}</code>\n"
            f"<b>License Key (Pending):</b> <code>{license_key}</code>\n"
            f"<b>Plan:</b> {html.escape(plan_meta['label'])} ({currency} {amount}/{plan_meta['interval']})\n"
            f"<b>Customer:</b> {html.escape(req.customer_name)} &lt;{html.escape(req.customer_email)}&gt;\n"
            f"<b>Phone / Caregiver:</b> <code>{html.escape(req.caregiver_phone or 'N/A')}</code>\n"
            f"<b>Protected Parent:</b> {html.escape(req.senior_name)}\n"
            f"<b>Payment Rail:</b> <code>{payment_mode}</code>"
        )
        bg.add_task(TELEGRAM_BOT.send_message, chat_id, msg)

    telegram_activation_url = (
        f"https://t.me/Aassqqee_bot?start={urllib.parse.quote(f'guardian_{order_id}')}"
    )

    return {
        "order_id": order_id,
        "license_key": license_key,
        "license_status": "pending_payment",
        "status": "CREATED",
        "plan_name": plan_meta["label"],
        "amount": amount,
        "currency": currency,
        "interval": plan_meta["interval"],
        "payment_mode": payment_mode,
        "checkout_url": checkout_url,
        "upi_uri": upi_uri,
        "upi_vpa": upi_vpa if payment_mode == "upi_direct" else None,
        "telegram_activation_url": telegram_activation_url,
    }


def _lookup_license(license_key: str) -> Optional[Dict[str, Any]]:
    clean_key = (license_key or "").strip().upper()
    if not clean_key:
        return None
    try:
        with sqlite3.connect(TELEMETRY_DB_PATH) as conn:
            row = conn.execute(
                "SELECT license_key, order_id, plan_tier, status FROM guardian_licenses WHERE license_key = ?",
                (clean_key,),
            ).fetchone()
            if not row:
                return None
            return {
                "license_key": row[0],
                "order_id": row[1],
                "plan_tier": row[2],
                "status": row[3],
                "active": row[3] == "active",
            }
    except Exception as exc:
        logger.warning("license_lookup_error", error=str(exc))
        return None


@router.get("/license/verify")
async def verify_guardian_license(license_key: str = Query(..., min_length=4, max_length=64)) -> Dict[str, Any]:
    rec = _lookup_license(license_key)
    if not rec:
        return {"valid": False, "active": False, "status": "not_found"}
    return {
        "valid": True,
        "active": rec["active"],
        "license_key": rec["license_key"],
        "order_id": rec["order_id"],
        "plan_tier": rec["plan_tier"],
        "status": rec["status"],
    }


class LicenseActivateRequest(BaseModel):
    license_key: str = Field(..., min_length=4, max_length=64)


@router.post("/license/activate")
async def activate_guardian_license(
    req: LicenseActivateRequest,
    x_admin_secret: str = Header("", alias="X-Admin-Secret"),
) -> Dict[str, Any]:
    expected = os.getenv("ADMIN_SECRET", "").strip()
    if not expected or not hmac.compare_digest(x_admin_secret.strip(), expected):
        raise HTTPException(status_code=403, detail="Admin authentication required")
    clean_key = req.license_key.strip().upper()
    with sqlite3.connect(TELEMETRY_DB_PATH) as conn:
        cur = conn.execute(
            "UPDATE guardian_licenses SET status = 'active' WHERE license_key = ?",
            (clean_key,),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="License key not found")
    return {"activated": True, "license_key": clean_key, "status": "active"}


def _activate_order_and_license(order_id: str) -> Optional[str]:
    """Marks a persisted order PAID and activates its associated Guardian license."""
    clean_order = (order_id or "").strip().upper()
    if not clean_order:
        return None
    with sqlite3.connect(TELEMETRY_DB_PATH, timeout=15.0) as conn:
        conn.execute(
            "UPDATE guardian_orders SET status = 'PAID' WHERE order_id = ?",
            (clean_order,),
        )
        conn.execute(
            "UPDATE guardian_licenses SET status = 'active' WHERE order_id = ?",
            (clean_order,),
        )
        row = conn.execute(
            "SELECT license_key FROM guardian_licenses WHERE order_id = ?",
            (clean_order,),
        ).fetchone()
        conn.commit()
    return row[0] if row else None


@router.get("/orders/{order_id}/verify-session")
async def verify_stripe_order_session(
    order_id: str,
    session_id: Optional[str] = Query(default=None, max_length=200),
) -> Dict[str, Any]:
    """Verifies Stripe Checkout payment status server-side and auto-activates license."""
    clean_order = order_id.strip().upper()
    with sqlite3.connect(TELEMETRY_DB_PATH, timeout=15.0) as conn:
        order_row = conn.execute(
            "SELECT order_id, status, stripe_session_id FROM guardian_orders WHERE order_id = ?",
            (clean_order,),
        ).fetchone()
        lic_row = conn.execute(
            "SELECT license_key, status FROM guardian_licenses WHERE order_id = ?",
            (clean_order,),
        ).fetchone()
    if not order_row:
        raise HTTPException(status_code=404, detail="Order not found")

    lic_key = lic_row[0] if lic_row else None
    lic_status = lic_row[1] if lic_row else "pending_payment"
    if order_row[1] == "PAID" or lic_status == "active":
        return {
            "verified": True,
            "paid": True,
            "order_id": clean_order,
            "license_key": lic_key,
            "status": "active",
        }

    stripe_key = os.getenv("STRIPE_SECRET_KEY", "").strip()
    sid = (session_id or order_row[2] or "").strip()
    if not stripe_key or not sid:
        return {
            "verified": False,
            "paid": False,
            "order_id": clean_order,
            "license_key": lic_key,
            "status": lic_status,
        }

    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.get(
            f"https://api.stripe.com/v1/checkout/sessions/{urllib.parse.quote(sid)}",
            auth=(stripe_key, ""),
        )
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail="Unable to verify Stripe checkout session")
    session_obj = resp.json()
    ref_match = (
        session_obj.get("client_reference_id") == clean_order
        or (session_obj.get("metadata") or {}).get("order_id") == clean_order
    )
    if ref_match and session_obj.get("payment_status") in ("paid", "no_payment_required"):
        activated_key = _activate_order_and_license(clean_order) or lic_key
        return {
            "verified": True,
            "paid": True,
            "order_id": clean_order,
            "license_key": activated_key,
            "status": "active",
        }
    return {
        "verified": False,
        "paid": False,
        "order_id": clean_order,
        "license_key": lic_key,
        "status": lic_status,
    }


def _verify_stripe_webhook_signature(raw_body: bytes, sig_header: str, secret: str) -> None:
    parts = [p.strip() for p in (sig_header or "").split(",") if "=" in p]
    ts = ""
    v1_sigs: List[str] = []
    for p in parts:
        k, v = p.split("=", 1)
        if k == "t":
            ts = v
        elif k == "v1":
            v1_sigs.append(v)
    if not ts or not v1_sigs:
        raise HTTPException(status_code=400, detail="Missing Stripe-Signature parameters")
    try:
        ts_int = int(ts)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid Stripe signature timestamp") from exc
    if abs(time.time() - ts_int) > 300:
        raise HTTPException(status_code=400, detail="Expired Stripe webhook timestamp")
    signed_payload = f"{ts}.".encode("utf-8") + raw_body
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, sig) for sig in v1_sigs):
        raise HTTPException(status_code=400, detail="Invalid Stripe webhook signature")


@router.post("/stripe/webhook")
async def guardian_stripe_webhook(
    request: Request,
    stripe_signature: str = Header("", alias="Stripe-Signature"),
) -> Dict[str, Any]:
    """Handles signed Stripe checkout.session.completed webhooks for auto-activation."""
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="Stripe webhook secret not configured")
    raw_body = await request.body()
    _verify_stripe_webhook_signature(raw_body, stripe_signature, secret)
    try:
        event = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Malformed Stripe webhook payload") from exc

    event_type = event.get("type", "")
    activated_license: Optional[str] = None
    if event_type == "checkout.session.completed":
        obj = (event.get("data") or {}).get("object") or {}
        if obj.get("payment_status") in ("paid", "no_payment_required"):
            order_id = str(
                obj.get("client_reference_id")
                or (obj.get("metadata") or {}).get("order_id")
                or ""
            )
            if order_id:
                activated_license = _activate_order_and_license(order_id)
    return {
        "received": True,
        "event_type": event_type,
        "activated_license": activated_license,
    }


@router.get("/package/extension")
async def download_paid_extension(license_key: str = Query(..., min_length=4, max_length=64)):
    """Serves the paid Chrome Extension archive only for verified active licenses."""
    rec = _lookup_license(license_key)
    if not rec or not rec["active"]:
        raise HTTPException(
            status_code=403,
            detail="Active paid Guardian Angel license required to download the Chrome Extension.",
        )
    pkg_path = ROOT_DIR / "engine" / "packages" / "guardian_angel_extension_v3.2.0.zip"
    if not pkg_path.exists():
        raise HTTPException(status_code=404, detail="Extension package unavailable")
    return FileResponse(
        path=str(pkg_path),
        media_type="application/zip",
        filename="guardian_angel_extension_v3.2.0.zip",
    )


@router.get("/clips")
async def get_guardian_clips() -> Dict[str, Any]:
    return {
        "total_clips": 3,
        "clips": [
            {
                "id": "reel_irs_tea",
                "title": "IRS Arrest Scam Call vs. Earl Grey Tea",
                "duration_sec": 24,
                "video_url": "/assets/reels/reel_irs_tea.mp4",
                "caption": "Scammer threatens IRS arrest warrant; Margaret keeps him busy over Earl Grey tea.",
            },
            {
                "id": "reel_geeksquad_desk",
                "title": "Geek Squad $499 AnyDesk Trap vs. 1964 Oak Desk",
                "duration_sec": 25,
                "video_url": "/assets/reels/reel_geeksquad_desk.mp4",
                "caption": "Scammer begs for AnyDesk; Margaret thinks he means her oak writing desk.",
            },
            {
                "id": "reel_bail_kevin",
                "title": "Grandson Bail Extortion vs. Cousin Kevin's Parakeet",
                "duration_sec": 24,
                "video_url": "/assets/reels/reel_bail_kevin.mp4",
                "caption": "Bail scammer demands $3,000; Margaret asks about Cousin Kevin's parakeet.",
            },
        ],
    }


@router.post("/telemetry")
async def record_guardian_telemetry(ev: GuardianTelemetryEvent) -> Dict[str, Any]:
    try:
        with sqlite3.connect(TELEMETRY_DB_PATH) as conn:
            conn.execute(
                "INSERT INTO guardian_events (created_at, event_name, surface, meta_json) VALUES (?, ?, ?, ?)",
                (time.time(), ev.event_name[:60], ev.surface[:40], json.dumps(ev.meta)[:500]),
            )
            conn.commit()
    except Exception as exc:
        logger.warning("guardian_telemetry_error", error=str(exc))
    return {"recorded": True}


@router.get("/stats")
async def get_guardian_stats() -> Dict[str, Any]:
    """Returns real non-fabricated aggregate database counts."""
    scans_total = 0
    critical_blocked = 0
    orders_total = 0
    events_total = 0
    try:
        with sqlite3.connect(TELEMETRY_DB_PATH) as conn:
            scans_total = conn.execute("SELECT COUNT(*) FROM guardian_scans").fetchone()[0]
            critical_blocked = conn.execute(
                "SELECT COUNT(*) FROM guardian_scans WHERE category = 'CRITICAL_FRAUD'"
            ).fetchone()[0]
            orders_total = conn.execute("SELECT COUNT(*) FROM guardian_orders").fetchone()[0]
            events_total = conn.execute("SELECT COUNT(*) FROM guardian_events").fetchone()[0]
    except Exception as exc:
        logger.warning("guardian_stats_read_failed", error=str(exc))

    return {
        "scans_processed": scans_total,
        "scams_blocked": critical_blocked,
        "orders_created": orders_total,
        "events_recorded": events_total,
    }
