from __future__ import annotations

import json
import math
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import Booking, Candidate, Station, utcnow
from app.services.outbox_service import emit_event
from app.state_machine import CandidateStatus, assert_transition


class QuotaExhaustedError(RuntimeError):
    pass


class BookingConflictError(RuntimeError):
    pass


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 2)


def recommend_stations(
    db: Session,
    *,
    lat: float = 31.205,
    lng: float = 121.600,
    area_keyword: str | None = None,
    limit: int = 10,
) -> list[dict[str, object]]:
    stations = list(db.scalars(select(Station)).all())
    ranked: list[tuple[tuple[int, int, float, int], dict[str, object]]] = []
    for st in stations:
        dist = haversine_km(lat, lng, st.lat, st.lng)
        has_quota = 0 if st.open_quota > 0 else 1
        area_bonus = 0 if (area_keyword and (area_keyword in st.name or area_keyword in st.district or area_keyword in st.address)) else 1
        slots = json.loads(st.slots_json or "[]")
        item = {
            "id": st.id,
            "name": st.name,
            "district": st.district,
            "address": st.address,
            "lat": st.lat,
            "lng": st.lng,
            "open_quota": st.open_quota,
            "total_quota": st.total_quota,
            "owner_recruiter_id": st.owner_recruiter_id,
            "available_slots": slots,
            "distance_km": dist,
        }
        # Primary: has open quota; secondary: area match; tertiary: closest distance; tie-break: higher remaining quota
        ranked.append(((has_quota, area_bonus, dist, -st.open_quota), item))
    ranked.sort(key=lambda pair: pair[0])
    return [item for _, item in ranked[:limit]]


def _lock_stations_ordered(db: Session, station_ids: list[str]) -> dict[str, Station]:
    """Acquire deterministic sorted FOR UPDATE row locks on PostgreSQL to prevent deadlocks."""
    unique_ids = sorted(set(station_ids))
    stmt = select(Station).where(Station.id.in_(unique_ids)).order_by(Station.id.asc())
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    rows = list(db.scalars(stmt).all())
    return {s.id: s for s in rows}


def create_booking_atomic(
    db: Session,
    *,
    candidate_id: str,
    station_id: str,
    slot_start: datetime,
    notes: str | None = None,
    operator_id: str = "system",
) -> Booking:
    """Create a booking with atomic station quota decrement (zero overselling under high concurrency)."""
    cand_stmt = select(Candidate).where(Candidate.id == candidate_id)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        cand_stmt = cand_stmt.with_for_update()
    cand = db.scalar(cand_stmt)
    if cand is None:
        raise KeyError(f"Candidate not found: {candidate_id}")

    # Enforce candidate state transition to 'booked' (unless already booked? reject duplicate active booking)
    active_booking = db.scalar(
        select(Booking).where(Booking.candidate_id == candidate_id, Booking.status == "booked")
    )
    if active_booking is not None:
        raise BookingConflictError("Candidate already has an active booking; reschedule or cancel it first")

    assert_transition(cand.status, CandidateStatus.BOOKED)

    # Lock station row on PostgreSQL AND run atomic conditional UPDATE (works on both PG and SQLite)
    stations = _lock_stations_ordered(db, [station_id])
    if station_id not in stations:
        raise KeyError(f"Station not found: {station_id}")

    res = db.execute(
        update(Station)
        .where(Station.id == station_id, Station.open_quota > 0)
        .values(open_quota=Station.open_quota - 1, updated_at=utcnow())
    )
    if res.rowcount != 1:
        db.rollback()
        raise QuotaExhaustedError(f"Station {station_id} has no remaining open_quota")

    booking = Booking(
        candidate_id=candidate_id,
        station_id=station_id,
        slot_start=slot_start,
        status="booked",
        notes=notes,
        created_by=operator_id,
    )
    db.add(booking)
    prev_status = cand.status
    cand.status = CandidateStatus.BOOKED.value
    cand.station_id = station_id
    cand.updated_at = utcnow()
    db.flush()

    emit_event(
        db,
        event_type="booking.created",
        aggregate_type="booking",
        aggregate_id=booking.id,
        payload={
            "booking_id": booking.id,
            "candidate_id": cand.id,
            "station_id": station_id,
            "slot_start": slot_start.isoformat(),
            "previous_candidate_status": prev_status,
            "candidate_status": cand.status,
        },
    )
    db.commit()
    db.refresh(booking)
    return booking


def reschedule_booking_atomic(
    db: Session,
    *,
    booking_id: str,
    new_slot_start: datetime,
    new_station_id: str | None = None,
    notes: str | None = None,
) -> Booking:
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise KeyError(f"Booking not found: {booking_id}")
    if booking.status != "booked":
        raise BookingConflictError(f"Only active 'booked' bookings can be rescheduled (current: {booking.status})")

    old_station_id = booking.station_id
    target_station_id = new_station_id or old_station_id

    if target_station_id != old_station_id:
        locked = _lock_stations_ordered(db, [old_station_id, target_station_id])
        if target_station_id not in locked:
            raise KeyError(f"Target station not found: {target_station_id}")
        dec = db.execute(
            update(Station)
            .where(Station.id == target_station_id, Station.open_quota > 0)
            .values(open_quota=Station.open_quota - 1, updated_at=utcnow())
        )
        if dec.rowcount != 1:
            db.rollback()
            raise QuotaExhaustedError(f"Target station {target_station_id} has no remaining open_quota")
        db.execute(
            update(Station)
            .where(Station.id == old_station_id)
            .values(open_quota=Station.open_quota + 1, updated_at=utcnow())
        )
        booking.station_id = target_station_id
        cand = db.get(Candidate, booking.candidate_id)
        if cand is not None:
            cand.station_id = target_station_id
            cand.updated_at = utcnow()

    booking.slot_start = new_slot_start
    if notes is not None:
        booking.notes = notes
    booking.updated_at = utcnow()
    db.flush()

    emit_event(
        db,
        event_type="candidate.updated",
        aggregate_type="booking",
        aggregate_id=booking.id,
        payload={
            "booking_id": booking.id,
            "candidate_id": booking.candidate_id,
            "old_station_id": old_station_id,
            "station_id": booking.station_id,
            "slot_start": new_slot_start.isoformat(),
            "action": "rescheduled",
        },
    )
    db.commit()
    db.refresh(booking)
    return booking


def cancel_booking_atomic(db: Session, *, booking_id: str, reason: str | None = None) -> Booking:
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise KeyError(f"Booking not found: {booking_id}")
    if booking.status != "booked":
        raise BookingConflictError(f"Booking is already {booking.status}")

    _lock_stations_ordered(db, [booking.station_id])
    res = db.execute(
        update(Booking)
        .where(Booking.id == booking_id, Booking.status == "booked")
        .values(status="cancelled", notes=reason or booking.notes, updated_at=utcnow())
    )
    if res.rowcount != 1:
        db.rollback()
        raise BookingConflictError("Booking already cancelled concurrently")

    db.execute(
        update(Station)
        .where(Station.id == booking.station_id)
        .values(open_quota=Station.open_quota + 1, updated_at=utcnow())
    )
    db.flush()

    emit_event(
        db,
        event_type="booking.cancelled",
        aggregate_type="booking",
        aggregate_id=booking.id,
        payload={
            "booking_id": booking.id,
            "candidate_id": booking.candidate_id,
            "station_id": booking.station_id,
            "reason": reason or "recruiter_cancelled",
        },
    )
    db.commit()
    db.refresh(booking)
    return booking


def update_booking_outcome(db: Session, *, booking_id: str, target_status: str, notes: str | None = None) -> Booking:
    booking = db.get(Booking, booking_id)
    if booking is None:
        raise KeyError(f"Booking not found: {booking_id}")
    if booking.status != "booked":
        raise BookingConflictError(f"Booking is not active (current: {booking.status})")

    booking.status = target_status
    if notes is not None:
        booking.notes = notes
    booking.updated_at = utcnow()

    cand = db.get(Candidate, booking.candidate_id)
    if cand is not None and target_status == "done" and cand.status == CandidateStatus.BOOKED.value:
        cand.status = CandidateStatus.INTERVIEWED.value
        cand.updated_at = utcnow()
        emit_event(
            db,
            event_type="candidate.updated",
            aggregate_type="candidate",
            aggregate_id=cand.id,
            payload={
                "candidate_id": cand.id,
                "booking_id": booking.id,
                "status": cand.status,
                "booking_status": target_status,
            },
        )
    elif target_status == "no_show":
        # Release quota on no_show so station capacity is not wasted
        _lock_stations_ordered(db, [booking.station_id])
        db.execute(
            update(Station)
            .where(Station.id == booking.station_id)
            .values(open_quota=Station.open_quota + 1, updated_at=utcnow())
        )
        emit_event(
            db,
            event_type="candidate.updated",
            aggregate_type="booking",
            aggregate_id=booking.id,
            payload={
                "booking_id": booking.id,
                "candidate_id": booking.candidate_id,
                "booking_status": "no_show",
            },
        )

    db.commit()
    db.refresh(booking)
    return booking
