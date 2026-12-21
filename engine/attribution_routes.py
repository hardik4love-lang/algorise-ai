"""
Attribution API.

Exposes the comment-to-revenue funnel and the outcome recorder that
populates it. Both are read-only against the existing tables plus the new
CommentOutcome table.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.attribution import CommentOutcome, build_funnel
from engine.security import require_api_key

router = APIRouter(prefix="/api/v1/attribution", tags=["attribution"])


class OutcomeRequest(BaseModel):
    comment_id: str = Field(min_length=4, max_length=128)
    client_id: Optional[str] = Field(default=None, max_length=64)
    outcome: str = Field(pattern="^(converted|lost|pending)$")
    outcome_value_inr: Optional[float] = Field(default=None, ge=0)
    recorded_by: Optional[str] = Field(default=None, max_length=128)
    notes: Optional[str] = Field(default=None, max_length=2000)


def _session():
    from engine.database import sync_session

    return sync_session()


@router.get("/funnel")
def funnel(client_id: Optional[str] = None, _: Any = Depends(require_api_key)):
    """The comment-to-revenue funnel for a client."""
    from engine.attribution import CommentOutcome

    session = _session()
    try:
        CommentOutcome.__table__.create(bind=session.get_bind(), checkfirst=True)
        return build_funnel(session, client_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"attribution unavailable: {exc}") from exc
    finally:
        session.close()


@router.get("/pending")
def pending_outcomes(
    limit: int = 50, _: Any = Depends(require_api_key)
):
    """Enquiries with no recorded outcome, for the operator to triage.

    An enquiry whose tracking code resolved to a comment is marked as
    attributed. One that did not is still listed, because an unattributed
    enquiry is a real enquiry and hiding it would understate the business.
    """
    from engine.whatsapp_webhook import InboundMessage, ensure_inbound_table

    session = _session()
    try:
        ensure_inbound_table(session)
        recorded = {
            c.comment_id
            for c in session.query(CommentOutcome).all()
        }
        rows = (
            session.query(InboundMessage)
            .order_by(InboundMessage.id.desc())
            .limit(min(limit * 4, 400))
            .all()
        )
        out = [
            {
                "wa_message_id": r.wa_message_id,
                "client_id": r.client_id,
                "from_phone": r.from_phone,
                "profile_name": r.profile_name,
                "body": r.body,
                "lead_id": r.lead_id,
                "tracked_comment_id": r.tracked_comment_id,
                "received_at": r.received_at.isoformat()
                if r.received_at else None,
            }
            for r in rows
            if (r.tracked_comment_id not in recorded) and (r.wa_message_id not in recorded)
        ][:limit]
        return {
            "count": len(out),
            "enquiries": out,
            "note": (
                "Conversion is recorded by a person, never inferred. An "
                "enquiry left as pending counts toward neither conversion "
                "nor loss, so the rate reflects only decided cases."
            ),
        }
    finally:
        session.close()


def _resolve_outcome_client_id(session, req: OutcomeRequest) -> str:
    if req.client_id:
        return req.client_id
    from engine.enquiry_tracking import EnquiryTracking, ensure_table as ensure_tracking_table
    from engine.models_sqlalchemy import Lead
    from engine.whatsapp_webhook import InboundMessage, ensure_inbound_table

    ensure_tracking_table(session)
    trk = session.query(EnquiryTracking).filter(EnquiryTracking.comment_id == req.comment_id).first()
    if trk and trk.client_id:
        return trk.client_id
    lead = session.query(Lead).filter(Lead.fb_comment_id == req.comment_id).first()
    if lead and lead.client_id:
        return lead.client_id
    ensure_inbound_table(session)
    inb = session.query(InboundMessage).filter(
        (InboundMessage.tracked_comment_id == req.comment_id) | (InboundMessage.wa_message_id == req.comment_id)
    ).first()
    if inb and inb.client_id:
        return inb.client_id
    return "unassigned"


@router.post("/outcome", status_code=201)
def record_outcome(req: OutcomeRequest, _: Any = Depends(require_api_key)):
    """Record what actually happened to a comment-derived lead.

    Idempotent per comment: recording twice overwrites rather than
    double-counting a conversion.
    """
    from engine.attribution import CommentOutcome

    session = _session()
    try:
        CommentOutcome.__table__.create(bind=session.get_bind(), checkfirst=True)
        resolved_client_id = _resolve_outcome_client_id(session, req)
        existing = (
            session.query(CommentOutcome)
            .filter(CommentOutcome.comment_id == req.comment_id)
            .first()
        )
        if existing is None:
            row = CommentOutcome(
                comment_id=req.comment_id,
                client_id=resolved_client_id,
                outcome=req.outcome,
                outcome_value_inr=req.outcome_value_inr,
                recorded_by=req.recorded_by,
                notes=req.notes,
            )
        else:
            row = existing
            if req.client_id or row.client_id in (None, "", "unknown", "unassigned"):
                row.client_id = resolved_client_id
            row.outcome = req.outcome
            row.outcome_value_inr = req.outcome_value_inr
            row.recorded_by = req.recorded_by or row.recorded_by
            row.notes = req.notes or row.notes
        session.add(row)
        session.commit()

        capi_result: Dict[str, Any] = {"sent": False, "status": "not_converted"}
        if req.outcome == "converted":
            import asyncio
            from engine.capi import dispatch_capi_event
            from engine.merchant_context import load_merchant_context
            from engine.models_sqlalchemy import Client, Lead

            cli = session.query(Client).filter(Client.id == resolved_client_id).first()
            lead_row = session.query(Lead).filter(Lead.fb_comment_id == req.comment_id).first()
            merchant = load_merchant_context(cli) if cli is not None else None
            meta = (lead_row.metadata_json or {}) if (lead_row and isinstance(lead_row.metadata_json, dict)) else {}
            capi_result = asyncio.run(
                dispatch_capi_event(
                    pixel_id=merchant.meta_pixel_id if merchant else None,
                    access_token=merchant.meta_capi_token if merchant else None,
                    event_name="Purchase",
                    phone=lead_row.phone if lead_row else None,
                    email=lead_row.email if lead_row else None,
                    lead_id=str(meta.get("leadgen_id") or "") or None,
                    ctwa_clid=meta.get("ctwa_clid"),
                    fbclid=meta.get("fbclid"),
                    value_inr=req.outcome_value_inr,
                    event_id=f"outcome_{req.comment_id}",
                )
            )

        return {"recorded": True, "outcome": row.to_json(), "capi": capi_result}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"could not record outcome: {exc}") from exc
    finally:
        session.close()