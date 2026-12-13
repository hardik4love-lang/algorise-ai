"""
Algorise Aria AI — Executive Assistant Copilot & Autonomous AI Influencer Studio API.

Unifies Aria's previously disconnected capabilities into a single persistent FastAPI router
mounted at /api/v1/aria/*:
1. Executive Assistant Copilot:
   - Cross-suite live operational queries across PeopleOS HRMS, FieldCRM GPS,
     Guardian Angel, BooksOS, and Meta LeadShield.
   - Persistent multi-turn conversation memory and executive action tasks.
   - Daily founder briefing generator with optional Telegram dispatch.
2. Autonomous AI Influencer & Creator Studio:
   - Multi-platform Reel / YouTube Short script & storyboard generation
     backed by AriaYouTubeInfluencerEngine controversy/brand-safety checks.
   - Persistent publishing calendar (`DRAFT` -> `SAFETY_APPROVED` -> `SCHEDULED` -> `PUBLISHED`).
   - Hosted flagship MP4 studio library (`/assets/kailasa_viral_reel_aria.mp4`, etc.).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from aria.model_router import FreeModelRouter
from engine.aria_agent_orchestrator import AriaInfluencerOrchestrator
from engine.aria_content_studio import AriaAutonomousContentStudio
from engine.aria_video_renderer import render_aria_reel_mp4, synthesize_tts_with_boundaries
from engine.aria_youtube_influencer import AriaYouTubeInfluencerEngine
from engine.logging import get_logger
from engine.security import verify_api_key
from engine.telegram_service import AlgoriseTelegramService

logger = get_logger("algorise.aria")
router = APIRouter(prefix="/api/v1/aria", tags=["Aria AI Assistant & Influencer"])

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("ALGORISE_DATA_DIR", str(ROOT_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
ARIA_DB_PATH = DATA_DIR / "aria_studio.db"
ARIA_REELS_DIR = DATA_DIR / "aria_reels"
ARIA_REELS_DIR.mkdir(parents=True, exist_ok=True)
SAFE_REEL_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.(?:mp4|mp3|jpg)$")

_yt_engine = AriaYouTubeInfluencerEngine()
_studio_engine = AriaAutonomousContentStudio()
_orchestrator = AriaInfluencerOrchestrator()
_telegram = AlgoriseTelegramService()
_model_router = FreeModelRouter()

VALID_CALENDAR_STATUSES = ("DRAFT", "SAFETY_APPROVED", "SCHEDULED", "PUBLISHED")
VALID_TASK_STATUSES = ("OPEN", "IN_PROGRESS", "DONE")


def _connect() -> sqlite3.Connection:
    ARIA_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(ARIA_DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def _init_aria_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS aria_profiles (
                workspace_id TEXT PRIMARY KEY,
                brand_name TEXT NOT NULL,
                persona_name TEXT NOT NULL DEFAULT 'Aria Executive AI',
                voice_tone TEXT NOT NULL DEFAULT 'Confident, concise, ROI-focused',
                primary_languages TEXT NOT NULL DEFAULT 'English, Hindi, Gujarati',
                target_channels TEXT NOT NULL DEFAULT 'YouTube Shorts, Instagram Reels, WhatsApp, Telegram',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS aria_messages (
                msg_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                intent TEXT DEFAULT 'general',
                data_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS aria_tasks (
                task_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                title TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'HIGH',
                category TEXT NOT NULL DEFAULT 'EXECUTIVE',
                status TEXT NOT NULL DEFAULT 'OPEN',
                due_hint TEXT DEFAULT 'Today',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS aria_content_calendar (
                content_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                title TEXT NOT NULL,
                topic TEXT NOT NULL,
                platform TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'English',
                hook TEXT NOT NULL,
                script TEXT NOT NULL,
                storyboard_json TEXT NOT NULL DEFAULT '[]',
                tags_json TEXT NOT NULL DEFAULT '[]',
                pinned_cta TEXT NOT NULL,
                safety_cleared INTEGER NOT NULL DEFAULT 1,
                safety_score REAL NOT NULL DEFAULT 0.99,
                status TEXT NOT NULL DEFAULT 'SAFETY_APPROVED',
                scheduled_for TEXT DEFAULT '',
                video_url TEXT DEFAULT '',
                audio_url TEXT DEFAULT '',
                poster_url TEXT DEFAULT '',
                duration_sec REAL DEFAULT 0.0,
                voice_engine TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS aria_briefings (
                brief_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                headline TEXT NOT NULL,
                summary_text TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                dispatched_telegram INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            """
        )
        for col_ddl in (
            "ALTER TABLE aria_content_calendar ADD COLUMN video_url TEXT DEFAULT ''",
            "ALTER TABLE aria_content_calendar ADD COLUMN audio_url TEXT DEFAULT ''",
            "ALTER TABLE aria_content_calendar ADD COLUMN poster_url TEXT DEFAULT ''",
            "ALTER TABLE aria_content_calendar ADD COLUMN duration_sec REAL DEFAULT 0.0",
            "ALTER TABLE aria_content_calendar ADD COLUMN voice_engine TEXT DEFAULT ''",
        ):
            try:
                conn.execute(col_ddl)
            except sqlite3.OperationalError:
                pass


_init_aria_db()


async def _authorize_workspace(workspace_id: str, api_key: str) -> None:
    if (workspace_id or "").strip().startswith("demo_"):
        return
    if not api_key:
        raise HTTPException(status_code=401, detail="X-Algorise-Key required for production Aria workspaces")
    valid, _ = await verify_api_key(api_key)
    if not valid:
        raise HTTPException(status_code=401, detail="Invalid X-Algorise-Key")


def _safe_sqlite_metrics() -> Dict[str, Any]:
    """Reads live summary metrics across all sibling Algorise product databases safely."""
    metrics: Dict[str, Any] = {
        "hrms_employees": 0,
        "hrms_punched_today": 0,
        "hrms_low_stock": 0,
        "hrms_low_stock_skus": [],
        "hrms_pending_leaves": 0,
        "hrms_stock_skus": 0,
        "field_reps_total": 0,
        "field_reps_on_duty": 0,
        "field_pipeline_inr": "0.00",
        "field_complaints_open": 0,
        "field_complaints_sla_risk": 0,
        "field_amc_expiring": 0,
        "books_companies": 0,
        "books_vouchers": 0,
        "guardian_scans": 0,
        "guardian_scams_blocked": 0,
    }
    try:
        import engine.hrms_routes as hr

        hrms_db = Path(hr.HRMS_DB_PATH)
        if hrms_db.exists():
            with sqlite3.connect(str(hrms_db), timeout=5.0) as conn:
                conn.row_factory = sqlite3.Row
                metrics["hrms_employees"] = conn.execute(
                    "SELECT COUNT(*) FROM hrms_employees WHERE status = 'ACTIVE'"
                ).fetchone()[0]
                today = datetime.now(timezone.utc).date().isoformat()
                metrics["hrms_punched_today"] = conn.execute(
                    "SELECT COUNT(DISTINCT emp_code) FROM hrms_punches WHERE punched_at LIKE ?",
                    (f"{today}%",),
                ).fetchone()[0]
                stock = conn.execute("SELECT sku, item_name, current_qty, reorder_level FROM hrms_stock_items").fetchall()
                metrics["hrms_stock_skus"] = len(stock)
                low_list = [
                    f"{s['sku']} ({s['current_qty']}/{s['reorder_level']})"
                    for s in stock
                    if Decimal(str(s["current_qty"] or 0)) <= Decimal(str(s["reorder_level"] or 0))
                ]
                metrics["hrms_low_stock"] = len(low_list)
                metrics["hrms_low_stock_skus"] = low_list[:5]
                metrics["hrms_pending_leaves"] = conn.execute(
                    "SELECT COUNT(*) FROM hrms_leaves WHERE status = 'PENDING'"
                ).fetchone()[0]
    except Exception:
        pass

    try:
        import engine.accounting as ac

        acct_db = Path(ac.accounting_store.db_path)
        if acct_db.exists():
            with sqlite3.connect(str(acct_db), timeout=5.0) as conn:
                metrics["books_companies"] = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
                metrics["books_vouchers"] = conn.execute("SELECT COUNT(*) FROM vouchers WHERE is_cancelled = 0").fetchone()[0]
    except Exception:
        pass

    try:
        import engine.field_crm_routes as fr

        field_db = Path(fr.FIELD_DB_PATH)
        if field_db.exists():
            with sqlite3.connect(str(field_db), timeout=5.0) as conn:
                conn.row_factory = sqlite3.Row
                reps = conn.execute("SELECT duty_status FROM field_reps").fetchall()
                metrics["field_reps_total"] = len(reps)
                metrics["field_reps_on_duty"] = sum(1 for r in reps if r["duty_status"] == "ON_DUTY")
                leads = conn.execute("SELECT estimated_value_inr, stage FROM field_leads").fetchall()
                pipe = sum(
                    (Decimal(str(l["estimated_value_inr"] or 0)) for l in leads if l["stage"] not in ("LOST",)),
                    Decimal("0.00"),
                )
                metrics["field_pipeline_inr"] = f"{pipe:.2f}"
                now_dt = datetime.now(timezone.utc)
                now_iso = now_dt.isoformat()
                cmps = conn.execute(
                    "SELECT status, sla_due_at, COALESCE(archived_at, '') AS arch FROM field_complaints"
                ).fetchall()
                open_cmps = [c for c in cmps if not c["arch"] and c["status"] not in ("RESOLVED", "CANCELED")]
                metrics["field_complaints_open"] = len(open_cmps)
                metrics["field_complaints_sla_risk"] = sum(
                    1
                    for c in open_cmps
                    if c["status"] not in ("PENDING", "OUTSIDE_REPAIR", "QUOTATION_GIVEN")
                    and c["sla_due_at"]
                    and c["sla_due_at"] < now_iso
                )
                assets = conn.execute("SELECT expiry_date FROM field_service_products").fetchall()
                exp_cnt = 0
                for a in assets:
                    raw_exp = str(a["expiry_date"] or "").strip()[:10]
                    if raw_exp:
                        try:
                            exp_d = datetime.fromisoformat(raw_exp).date()
                            if (exp_d - now_dt.date()).days <= 30:
                                exp_cnt += 1
                        except Exception:
                            pass
                metrics["field_amc_expiring"] = exp_cnt
    except Exception:
        pass

    try:
        import engine.guardian_routes as gr

        gdb = Path(gr.TELEMETRY_DB_PATH)
        if gdb.exists():
            with sqlite3.connect(str(gdb), timeout=5.0) as conn:
                metrics["guardian_scans"] = conn.execute("SELECT COUNT(*) FROM guardian_scans").fetchone()[0]
                metrics["guardian_scams_blocked"] = conn.execute(
                    "SELECT COUNT(*) FROM guardian_scans WHERE category = 'CRITICAL_FRAUD'"
                ).fetchone()[0]
    except Exception:
        pass

    return metrics


def _ensure_aria_workspace(conn: sqlite3.Connection, workspace_id: str) -> None:
    row = conn.execute("SELECT 1 FROM aria_profiles WHERE workspace_id = ?", (workspace_id,)).fetchone()
    if row:
        return
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO aria_profiles
        (workspace_id, brand_name, persona_name, voice_tone, primary_languages, target_channels, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            workspace_id,
            "Algorise AI Demo Workspace" if workspace_id.startswith("demo_") else f"Brand Workspace ({workspace_id})",
            "Aria Executive AI",
            "Executive, data-grounded, multilingual commerce & creator storytelling",
            "English, Hindi, Gujarati",
            "YouTube Shorts, Instagram Reels, Facebook Pages, WhatsApp, Telegram",
            now,
        ),
    )
    if workspace_id.startswith("demo_"):
        seed_tasks = [
            ("Review morning factory attendance & low-stock SKUs in PeopleOS", "HIGH", "OPERATIONS", "Today 10:00 AM"),
            ("Approve Instagram Reel campaign for Festive Pre-Book S-6XL drop", "HIGH", "INFLUENCER", "Today 02:00 PM"),
            ("Follow up on Surat Textile Market FieldCRM proposal (₹2,40,000)", "MEDIUM", "SALES", "Tomorrow"),
        ]
        for title, prio, cat, due in seed_tasks:
            conn.execute(
                "INSERT INTO aria_tasks (task_id, workspace_id, title, priority, category, status, due_hint, created_at) VALUES (?, ?, ?, ?, ?, 'OPEN', ?, ?)",
                (f"ATSK-{uuid.uuid4().hex[:6].upper()}", workspace_id, title, prio, cat, due, now),
            )

        pkg = _studio_engine.produce_kailasa_flagship()
        reel = pkg.viral_reels[0]
        conn.execute(
            """
            INSERT INTO aria_content_calendar
            (content_id, workspace_id, title, topic, platform, language, hook, script, storyboard_json, tags_json, pinned_cta, safety_cleared, safety_score, status, scheduled_for, video_url, audio_url, poster_url, duration_sec, voice_engine, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0.99, 'SCHEDULED', 'Daily 19:00 IST', '/assets/kailasa_viral_reel_aria.mp4', '/assets/kailasa_aria_voiceover.mp3', '', 28.0, 'edge-tts:en-US-JennyNeural', ?)
            """,
            (
                f"CNT-{uuid.uuid4().hex[:8].upper()}",
                workspace_id,
                "The Impossible Monolith: Kailasa Temple Cave 16 | Aria #Shorts",
                pkg.topic_name,
                "YOUTUBE_SHORTS",
                "English",
                reel.hook,
                reel.full_script,
                json.dumps(pkg.chapters[:3]),
                json.dumps(pkg.metadata_tags[:6]),
                "Watch the full breakdown and explore Algorise AI at https://algorise-ai.com",
                now,
            ),
        )
        demo_script = (
            "Wholesale buyers ask why top Surat boutiques never lose Meta ad inquiries to brokers. "
            "With Algorise LeadShield + Aria catalog automation, phone comments hide cleanly and verified WhatsApp quotes go out in seconds across S to 6XL."
        )
        conn.execute(
            """
            INSERT INTO aria_content_calendar
            (content_id, workspace_id, title, topic, platform, language, hook, script, storyboard_json, tags_json, pinned_cta, safety_cleared, safety_score, status, scheduled_for, video_url, audio_url, poster_url, duration_sec, voice_engine, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0.99, 'SAFETY_APPROVED', 'Daily 20:30 IST', '/assets/reels/aria_enterprise_pitch_reel.mp4', '/assets/reels/aria_enterprise_pitch_reel.mp3', '/assets/reels/aria_enterprise_pitch_reel.jpg', 19.6, 'edge-tts:en-IN-NeerjaNeural', ?)
            """,
            (
                f"CNT-{uuid.uuid4().hex[:8].upper()}",
                workspace_id,
                "Boutique Festive Drop & Zero Lead Leakage | Aria Reel",
                "Boutique AI Commerce & LeadShield",
                "INSTAGRAM_REELS",
                "Hinglish",
                "Stop losing half your Facebook & Instagram ad comments to competitor scrapers.",
                demo_script,
                json.dumps([
                    {"timestamp": "00:00-00:08", "chapter": "Hook", "focus": "Show live boutique reel & buyer inquiries"},
                    {"timestamp": "00:08-00:25", "chapter": "LeadShield Action", "focus": "Mask buyer phone & route private WhatsApp catalog"},
                ]),
                json.dumps(["SuratTextiles", "AIInfluencer", "LeadShield", "AlgoriseAI"]),
                "Pre-book sizes S to 6XL directly via https://algorise-ai.com/marketer.html",
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO aria_messages (msg_id, workspace_id, role, content, intent, created_at)
            VALUES (?, ?, 'assistant', ?, 'greeting', ?)
            """,
            (
                f"MSG-{uuid.uuid4().hex[:8].upper()}",
                workspace_id,
                "Hello! I am Aria — your AI Executive Assistant & AI Influencer Producer. Ask me for a cross-suite business briefing, generate a viral YouTube/Instagram reel script with safety clearance, or queue executive follow-up tasks.",
                now,
            ),
        )
        conn.commit()


class AriaChatRequest(BaseModel):
    workspace_id: str = Field("demo_aria_brand", min_length=2, max_length=64)
    message: str = Field(..., min_length=1, max_length=2000)


class AriaTaskCreateRequest(BaseModel):
    workspace_id: str = Field("demo_aria_brand", min_length=2, max_length=64)
    title: str = Field(..., min_length=2, max_length=240)
    priority: str = Field("HIGH", max_length=16)
    category: str = Field("EXECUTIVE", max_length=32)
    due_hint: str = Field("Today", max_length=64)


class AriaTaskPatchRequest(BaseModel):
    workspace_id: str = Field("demo_aria_brand", min_length=2, max_length=64)
    status: str = Field(..., max_length=24)


class AriaTtsRequest(BaseModel):
    workspace_id: str = Field("demo_aria_brand", min_length=2, max_length=64)
    text: str = Field(..., min_length=1, max_length=2400)
    language: str = Field("English", max_length=32)


class InfluencerGenerateRequest(BaseModel):
    workspace_id: str = Field("demo_aria_brand", min_length=2, max_length=64)
    brand_name: str = Field("Demo Textile Atelier", min_length=2, max_length=120)
    topic: str = Field(..., min_length=3, max_length=240)
    platform: str = Field("INSTAGRAM_REELS", max_length=32)
    language: str = Field("English", max_length=32)
    cta_url: str = Field("https://algorise-ai.com/marketer.html", max_length=300)
    scheduled_for: str = Field("Tomorrow 19:30 IST", max_length=64)
    product_image_b64: Optional[str] = Field(default=None, max_length=3_000_000)
    product_video_b64: Optional[str] = Field(default=None, max_length=14_000_000)


class CalendarPatchRequest(BaseModel):
    workspace_id: str = Field("demo_aria_brand", min_length=2, max_length=64)
    status: str = Field(..., max_length=32)


class BriefingRequest(BaseModel):
    workspace_id: str = Field("demo_aria_brand", min_length=2, max_length=64)
    push_telegram: bool = False


def _generate_assistant_reply(
    conn: sqlite3.Connection, workspace_id: str, user_text: str, metrics: Dict[str, Any]
) -> Dict[str, Any]:
    low = user_text.lower()
    open_tasks = conn.execute(
        "SELECT COUNT(*) FROM aria_tasks WHERE workspace_id = ? AND status != 'DONE'",
        (workspace_id,),
    ).fetchone()[0]
    cal_items = conn.execute(
        "SELECT COUNT(*) FROM aria_content_calendar WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchone()[0]

    # Action intent: explicit task creation ("remind", "add task", "todo")
    if any(k in low for k in ("add task", "remind me", "create task", "todo:")):
        clean_title = user_text.strip()
        for prefix in ("add task:", "add task", "remind me to", "remind me", "create task:", "create task", "todo:"):
            if clean_title.lower().startswith(prefix):
                clean_title = clean_title[len(prefix):].strip(" :-")
                break
        if len(clean_title) >= 3:
            tid = f"ATSK-{uuid.uuid4().hex[:6].upper()}"
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO aria_tasks (task_id, workspace_id, title, priority, category, status, due_hint, created_at) VALUES (?, ?, ?, 'HIGH', 'EXECUTIVE', 'OPEN', 'Today', ?)",
                (tid, workspace_id, clean_title[:200], now),
            )
            return {
                "intent": "task_created",
                "reply": f"Added high-priority executive task ({tid}): \"{clean_title[:200]}\". You now have {open_tasks + 1} open action items.",
                "meta": {"task_id": tid, "metrics": metrics},
            }

    if any(k in low for k in ("stock", "inventory", "reorder", "godown", "sku")):
        low_skus = metrics.get("hrms_low_stock_skus") or []
        sku_detail = ", ".join(low_skus) if low_skus else "All SKUs above reorder threshold"
        return {
            "intent": "inventory_audit",
            "reply": (
                f"PeopleOS Godown Inventory Audit: tracking {metrics['hrms_stock_skus']} active SKUs with {metrics['hrms_low_stock']} low-stock alert(s).\n"
                f"• Actionable items: {sku_detail}.\n"
                f"• Pending employee leave approvals waiting: {metrics.get('hrms_pending_leaves', 0)}."
            ),
            "meta": {"metrics": metrics},
        }

    if any(k in low for k in ("brief", "status", "summary", "report", "today", "business", "how are")):
        reply = (
            f"Live Cross-Suite Business Pulse:\n"
            f"• Workforce & Inventory (PeopleOS): {metrics['hrms_employees']} active staff, {metrics['hrms_punched_today']} biometric punches today, {metrics['hrms_low_stock']} low-stock alert(s), {metrics.get('hrms_pending_leaves', 0)} pending leaves.\n"
            f"• Accounting & GST (BooksOS): {metrics.get('books_companies', 0)} active entities, {metrics.get('books_vouchers', 0)} Merkle-chained GST vouchers.\n"
            f"• Field Sales & Service (FieldCRM): {metrics['field_reps_on_duty']}/{metrics['field_reps_total']} reps on duty, {metrics['field_complaints_open']} open tickets ({metrics['field_complaints_sla_risk']} SLA overdue), {metrics['field_amc_expiring']} AMCs expiring in 30d, pipeline INR {metrics['field_pipeline_inr']}.\n"
            f"• Security (Guardian Angel): {metrics['guardian_scans']} threat scans processed ({metrics['guardian_scams_blocked']} high-risk scams blocked).\n"
            f"• AI Influencer & Executive Queue: {cal_items} studio reels queued, {open_tasks} open action tasks."
        )
        return {"intent": "executive_brief", "reply": reply, "meta": {"metrics": metrics}}

    if any(k in low for k in ("reel", "video", "youtube", "instagram", "script", "influencer", "viral", "couture")):
        reply = (
            "Aria Creator Studio can immediately produce a brand-safe Reel/Short script with storyboard chapters, controversy clearance, hashtags, and canvas video preview. "
            "Switch to the AI Influencer Studio tab above (or submit a topic like 'Banarasi Bridal Drop' or 'BooksOS GST Automation') and I will queue it straight to your publishing calendar."
        )
        return {"intent": "influencer_studio", "reply": reply, "meta": {"calendar_count": cal_items}}

    if any(k in low for k in ("whatsapp", "draft", "reply", "customer", "follow up", "followup")):
        reply = (
            "Here is a high-conversion WhatsApp follow-up draft ready for your team:\n\n"
            "\"Namaste! Sharing our latest verified catalog & automated GST quote per your inquiry. Sizes/specs are ready for dispatch — reply YES to confirm your priority slot.\""
        )
        return {"intent": "sales_draft", "reply": reply, "meta": {}}

    return {
        "intent": "concierge_overview",
        "reply": (
            f"I am connected to all 6 live Algorise suites ({metrics['hrms_employees']} HRMS staff, INR {metrics['field_pipeline_inr']} FieldCRM pipeline, {cal_items} scheduled Aria reels, {open_tasks} open tasks). "
            "Ask me for a 'morning brief', type 'add task: Call buyer before 5pm', ask me to 'draft a WhatsApp follow-up', or generate a Reel campaign."
        ),
        "meta": {"metrics": metrics},
    }


@router.get("/overview")
async def get_aria_overview(
    workspace_id: str = Query("demo_aria_brand", max_length=64),
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(workspace_id, x_algorise_key)
    metrics = _safe_sqlite_metrics()
    with _connect() as conn:
        _ensure_aria_workspace(conn, workspace_id)
        profile = dict(conn.execute("SELECT * FROM aria_profiles WHERE workspace_id = ?", (workspace_id,)).fetchone())
        messages = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM aria_messages WHERE workspace_id = ? ORDER BY created_at ASC LIMIT 40",
                (workspace_id,),
            ).fetchall()
        ]
        tasks = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM aria_tasks WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 30",
                (workspace_id,),
            ).fetchall()
        ]
        calendar_items = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM aria_content_calendar WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 30",
                (workspace_id,),
            ).fetchall()
        ]
        briefs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM aria_briefings WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 10",
                (workspace_id,),
            ).fetchall()
        ]

    orch_status = _orchestrator.get_orchestration_status()
    hosted_reels = [
        {
            "id": "aria_textile_couture",
            "title": "Aria × Textile Commerce Showcase (Hinglish Neural Voice)",
            "video_url": "/assets/reels/aria_enterprise_pitch_reel.mp4",
            "audio_url": "/assets/reels/aria_enterprise_pitch_reel.mp3",
            "poster_url": "/assets/reels/aria_enterprise_pitch_reel.jpg",
            "channel": "Instagram Reels & WhatsApp Commerce",
        },
        {
            "id": "aria_enterprise_pitch",
            "title": "Algorise 6-Suite Enterprise Pitch (Aria Presenter)",
            "video_url": "/assets/reels/aria_enterprise_pitch_reel.mp4",
            "audio_url": "/assets/reels/aria_enterprise_pitch_reel.mp3",
            "poster_url": "/assets/reels/aria_enterprise_pitch_reel.jpg",
            "channel": "YouTube Shorts & LinkedIn Video",
        },
        {
            "id": "kailasa_aria",
            "title": "Kailasa Temple Top-Down Marvel (Aria Narration)",
            "video_url": "/assets/kailasa_viral_reel_aria.mp4",
            "audio_url": "/assets/kailasa_aria_voiceover.mp3",
            "channel": "YouTube Shorts & Instagram",
        },
    ]
    return {
        "workspace_id": workspace_id,
        "profile": profile,
        "live_metrics": metrics,
        "subagents": orch_status,
        "hosted_reels": hosted_reels,
        "messages": messages,
        "tasks": tasks,
        "calendar": calendar_items,
        "briefings": briefs,
        "telegram_configured": _telegram.configured,
    }


@router.post("/assistant/chat")
async def chat_with_aria(
    req: AriaChatRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    metrics = _safe_sqlite_metrics()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as conn:
        _ensure_aria_workspace(conn, req.workspace_id)
        conn.execute(
            "INSERT INTO aria_messages (msg_id, workspace_id, role, content, intent, data_json, created_at) VALUES (?, ?, 'user', ?, 'query', '{}', ?)",
            (f"MSG-{uuid.uuid4().hex[:8].upper()}", req.workspace_id, req.message.strip(), now),
        )
        res = _generate_assistant_reply(conn, req.workspace_id, req.message, metrics)
        llm_provider = "deterministic_ops_engine"
        if res["intent"] in ("concierge_overview", "sales_draft") and _model_router.available():
            sys_prompt = (
                "You are Aria Executive AI for Algorise AI Solutions. Use only the real live workspace metrics provided. "
                f"Live metrics: {json.dumps(metrics)}"
            )
            llm_out = await _model_router.generate(req.message, system=sys_prompt, max_tokens=280)
            if llm_out.get("text"):
                res["reply"] = llm_out["text"].strip()
                llm_provider = f"cloud_llm:{llm_out.get('provider', 'router')}"
        res["meta"]["model_engine"] = llm_provider
        asst_id = f"MSG-{uuid.uuid4().hex[:8].upper()}"
        conn.execute(
            "INSERT INTO aria_messages (msg_id, workspace_id, role, content, intent, data_json, created_at) VALUES (?, ?, 'assistant', ?, ?, ?, ?)",
            (asst_id, req.workspace_id, res["reply"], res["intent"], json.dumps(res["meta"]), now),
        )
        conn.commit()
    return {
        "msg_id": asst_id,
        "intent": res["intent"],
        "reply": res["reply"],
        "meta": res["meta"],
    }


@router.post("/tasks")
async def create_aria_task(
    req: AriaTaskCreateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    now = datetime.now(timezone.utc).isoformat()
    tid = f"ATSK-{uuid.uuid4().hex[:6].upper()}"
    with _connect() as conn:
        _ensure_aria_workspace(conn, req.workspace_id)
        conn.execute(
            "INSERT INTO aria_tasks (task_id, workspace_id, title, priority, category, status, due_hint, created_at) VALUES (?, ?, ?, ?, ?, 'OPEN', ?, ?)",
            (tid, req.workspace_id, req.title.strip(), req.priority.strip().upper(), req.category.strip().upper(), req.due_hint.strip(), now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM aria_tasks WHERE task_id = ?", (tid,)).fetchone()
    return {"created": True, "task": dict(row)}


@router.patch("/tasks/{task_id}")
async def update_aria_task(
    task_id: str,
    req: AriaTaskPatchRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    stg = req.status.strip().upper()
    if stg not in VALID_TASK_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {VALID_TASK_STATUSES}")
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE aria_tasks SET status = ? WHERE task_id = ? AND workspace_id = ?",
            (stg, task_id.strip().upper(), req.workspace_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Task not found")
        row = conn.execute("SELECT * FROM aria_tasks WHERE task_id = ?", (task_id.strip().upper(),)).fetchone()
    return {"updated": True, "task": dict(row)}


@router.post("/tts")
async def synthesize_aria_speech(
    req: AriaTtsRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    return await synthesize_tts_with_boundaries(req.text.strip(), req.language.strip())


@router.post("/influencer/generate")
async def generate_influencer_package(
    req: InfluencerGenerateRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    brand = req.brand_name.strip()
    topic = req.topic.strip()
    plat = req.platform.strip().upper()
    lang = req.language.strip()

    is_safe, score, flags = _yt_engine.evaluate_content_safety(f"{brand} {topic}")
    if not is_safe:
        raise HTTPException(
            status_code=422,
            detail=f"Blocked by Aria Brand Safety Gate: {'; '.join(flags)}",
        )

    lang_prefix = f"Namaste! " if lang.lower() in ("hinglish", "hindi", "gujarati") else ""
    hook = f"{lang_prefix}How {brand} turns {topic} into verified buyer conversions."
    hook_score = 72
    if len(hook) <= 135:
        hook_score += 8
    if any(w in topic.lower() for w in ("zero", "stop", "save", "fast", "s to 6xl", "gst", "festive", "auto")):
        hook_score += 10
    if brand.lower() in hook.lower():
        hook_score += 5
    hook_score = min(98, hook_score)
    retention_pct = round(54.0 + (hook_score * 0.34), 1)
    cta_domain = req.cta_url.replace("https://", "").replace("http://", "").split("/")[0] or "algorise-ai.com"
    script = (
        f"{hook} Stop losing buyers to slow replies. "
        f"{brand} automates WhatsApp follow-up and live tracking at {cta_domain}."
    )
    storyboard = [
        {"scene": "00:00-00:05", "visual": "Bold kinetic hook caption + brand showcase", "voice": hook},
        {"scene": "00:05-00:18", "visual": "Split-screen UI proof & workflow speed highlight", "voice": f"See how {brand} automates {topic} seamlessly."},
        {"scene": "00:18-00:30", "visual": "Customer outcome KPI + direct CTA banner", "voice": f"Start directly at {req.cta_url}."},
    ]
    tags = [
        brand.replace(" ", ""),
        "AlgoriseAI",
        "AriaAIInfluencer",
        plat.title().replace("_", ""),
        "Automation",
    ]
    cid = f"CNT-{uuid.uuid4().hex[:8].upper()}"
    now = datetime.now(timezone.utc).isoformat()
    title = f"{brand}: {topic[:55]} | Aria AI"

    fast_cap_raw = os.getenv("ARIA_MAX_RENDER_SEC", "").strip()
    max_dur = float(fast_cap_raw) if fast_cap_raw else None
    try:
        rendered = await render_aria_reel_mp4(
            content_id=cid,
            brand_name=brand,
            topic=topic,
            script_text=script,
            cta_url=req.cta_url.strip(),
            language=lang,
            out_dir=ARIA_REELS_DIR,
            product_image_b64=req.product_image_b64,
            product_video_b64=req.product_video_b64,
            max_duration_sec=max_dur,
        )
    except Exception as exc:
        logger.error("aria_video_render_failed", content_id=cid, error=str(exc))
        raise HTTPException(status_code=500, detail=f"Aria video synthesis failed: {exc}") from exc
    video_url = f"/api/v1/aria/reels/{cid}.mp4"
    audio_url = f"/api/v1/aria/reels/{cid}.mp3"
    poster_url = f"/api/v1/aria/reels/{cid}.jpg"
    duration_sec = float(rendered["duration_sec"])
    voice_engine = str(rendered["voice_engine"])

    with _connect() as conn:
        _ensure_aria_workspace(conn, req.workspace_id)
        conn.execute(
            """
            INSERT INTO aria_content_calendar
            (content_id, workspace_id, title, topic, platform, language, hook, script, storyboard_json, tags_json, pinned_cta, safety_cleared, safety_score, status, scheduled_for, video_url, audio_url, poster_url, duration_sec, voice_engine, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'SAFETY_APPROVED', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid,
                req.workspace_id,
                title,
                topic,
                plat,
                lang,
                hook,
                script,
                json.dumps(storyboard),
                json.dumps(tags),
                f"Try live at {req.cta_url}",
                score,
                req.scheduled_for.strip(),
                video_url,
                audio_url,
                poster_url,
                duration_sec,
                voice_engine,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM aria_content_calendar WHERE content_id = ?", (cid,)).fetchone()
    return {
        "generated": True,
        "safety_score": score,
        "viral_hook_score": hook_score,
        "estimated_retention_pct": retention_pct,
        "video_url": video_url,
        "audio_url": audio_url,
        "poster_url": poster_url,
        "duration_sec": duration_sec,
        "voice_engine": voice_engine,
        "resolution": rendered["resolution"],
        "tts_cues": rendered.get("tts_cues", {"words": [], "wtimes": [], "wdurations": []}),
        "content": dict(row),
    }


@router.get("/reels/{filename}")
async def get_generated_reel_asset(filename: str) -> FileResponse:
    """Stream synthesized 9:16 H.264 MP4 reels, MP3 neural voiceovers, and poster JPGs."""
    if not SAFE_REEL_FILENAME_RE.match(filename):
        raise HTTPException(status_code=400, detail="Invalid reel asset filename")
    base_dir = ARIA_REELS_DIR.resolve()
    target = (base_dir / filename).resolve()
    if target.parent != base_dir or not target.is_file():
        raise HTTPException(status_code=404, detail="Reel asset not found")
    ext = target.suffix.lower()
    media_type = "video/mp4" if ext == ".mp4" else ("audio/mpeg" if ext == ".mp3" else "image/jpeg")
    return FileResponse(path=target, media_type=media_type, filename=filename)


@router.patch("/calendar/{content_id}")
async def update_calendar_status(
    content_id: str,
    req: CalendarPatchRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    stg = req.status.strip().upper()
    if stg not in VALID_CALENDAR_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {VALID_CALENDAR_STATUSES}")
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE aria_content_calendar SET status = ? WHERE content_id = ? AND workspace_id = ?",
            (stg, content_id.strip().upper(), req.workspace_id),
        )
        conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Calendar item not found")
        row = conn.execute("SELECT * FROM aria_content_calendar WHERE content_id = ?", (content_id.strip().upper(),)).fetchone()
    return {"updated": True, "content": dict(row)}


@router.post("/briefings/generate")
async def generate_executive_briefing(
    req: BriefingRequest,
    x_algorise_key: str = Header("", alias="X-Algorise-Key"),
) -> Dict[str, Any]:
    await _authorize_workspace(req.workspace_id, x_algorise_key)
    metrics = _safe_sqlite_metrics()
    with _connect() as conn:
        _ensure_aria_workspace(conn, req.workspace_id)
        open_tasks = conn.execute(
            "SELECT COUNT(*) FROM aria_tasks WHERE workspace_id = ? AND status != 'DONE'",
            (req.workspace_id,),
        ).fetchone()[0]
        scheduled_reels = conn.execute(
            "SELECT COUNT(*) FROM aria_content_calendar WHERE workspace_id = ? AND status IN ('SAFETY_APPROVED','SCHEDULED')",
            (req.workspace_id,),
        ).fetchone()[0]

        headline = f"Aria Executive Brief — {datetime.now(timezone.utc).strftime('%d %b %Y')}"
        summary = (
            f"PeopleOS Workforce: {metrics['hrms_employees']} active staff, {metrics['hrms_punched_today']} punched today, "
            f"{metrics['hrms_low_stock']} low-stock alert(s). FieldCRM: {metrics['field_reps_on_duty']}/{metrics['field_reps_total']} reps active, "
            f"INR {metrics['field_pipeline_inr']} pipeline. Guardian Angel: {metrics['guardian_scams_blocked']} threats blocked. "
            f"Aria Studio: {scheduled_reels} reels queued, {open_tasks} open executive tasks."
        )
        bid = f"BRF-{uuid.uuid4().hex[:8].upper()}"
        now = datetime.now(timezone.utc).isoformat()
        dispatched = 0
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if req.push_telegram and _telegram.configured and chat_id:
            sent = _telegram.send_message(chat_id, f"<b>{headline}</b>\n{summary}")
            dispatched = 1 if sent else 0

        conn.execute(
            "INSERT INTO aria_briefings (brief_id, workspace_id, headline, summary_text, metrics_json, dispatched_telegram, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (bid, req.workspace_id, headline, summary, json.dumps(metrics), dispatched, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM aria_briefings WHERE brief_id = ?", (bid,)).fetchone()
    return {"generated": True, "briefing": dict(row)}
