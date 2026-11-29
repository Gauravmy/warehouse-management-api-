"""Warehouse business logic.

Every state-changing operation runs inside a single database transaction and
re-reads the affected rows under a lock (``select_for_update`` on PostgreSQL;
SQLite serialises writers via ``transaction_mode=IMMEDIATE``). The database
also enforces the core invariants with constraints, so even a race that slips
past the application checks ends in a clean 409 instead of corrupt stock.
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from .errors import ConflictError
from .models import (
    STORAGE_CAPACITY,
    TRANSFER_POINT_CODE,
    Location,
    MovementType,
    OccupancySnapshot,
    Pallet,
    PalletStatus,
    Shuttle,
    StockMovement,
)


def occupancy_summary() -> dict:
    occupied = Pallet.objects.filter(status=PalletStatus.STORED).count()
    free = STORAGE_CAPACITY - occupied
    return {
        "capacity": STORAGE_CAPACITY,
        "occupied": occupied,
        "free": free,
        "occupancy_percent": round(occupied * 100 / STORAGE_CAPACITY, 1),
        "free_percent": round(free * 100 / STORAGE_CAPACITY, 1),
    }


def record_snapshot(today: date | None = None) -> OccupancySnapshot:
    """Upsert today's (real, non-synthetic) occupancy snapshot."""
    today = today or timezone.now().date()
    occupied = Pallet.objects.filter(status=PalletStatus.STORED).count()
    snapshot, _ = OccupancySnapshot.objects.update_or_create(
        date=today,
        defaults={"occupied": occupied, "capacity": STORAGE_CAPACITY, "is_synthetic": False},
    )
    return snapshot


def _touch_shuttle(task: str, location_code: str) -> None:
    shuttle = Shuttle.objects.select_for_update().order_by("id").first()
    if shuttle is None:
        return
    shuttle.current_location = location_code
    shuttle.last_task = task[:120]
    shuttle.total_moves += 1
    shuttle.save(update_fields=["current_location", "last_task", "total_moves", "updated_at"])


def load_pallet(*, user, pallet_number: str, barcode: str, product_name: str, quantity: int, location_code: str) -> Pallet:
    """Palletise at A1 and immediately transfer to a free storage location."""
    try:
        with transaction.atomic():
            location = Location.objects.select_for_update().filter(code=location_code).first()
            if location is None:
                raise ConflictError(
                    f"Location {location_code} does not exist.", code="invalid_location",
                    fields={"location": [f"Location {location_code} does not exist."]},
                )
            if location.is_transfer_point:
                raise ConflictError(
                    "A1 is the transfer point and cannot store pallets.", code="invalid_location",
                    fields={"location": ["A1 is the transfer point and cannot store pallets."]},
                )
            if Pallet.objects.filter(location=location).exists():
                raise ConflictError(
                    f"Location {location.code} is already occupied.", code="location_occupied",
                    fields={"location": [f"Location {location.code} is already occupied."]},
                )
            if Pallet.objects.filter(status=PalletStatus.STORED, pallet_number__iexact=pallet_number).exists():
                raise ConflictError(
                    f"Pallet {pallet_number} is already in the warehouse.", code="duplicate_pallet",
                    fields={"pallet_number": [f"Pallet {pallet_number} is already in the warehouse."]},
                )

            pallet = Pallet.objects.create(
                pallet_number=pallet_number,
                barcode=barcode,
                product_name=product_name,
                quantity=quantity,
                location=location,
                status=PalletStatus.STORED,
                loaded_by=user,
                last_location_code=location.code,
            )
            StockMovement.objects.create(
                pallet=pallet,
                movement_type=MovementType.LOAD,
                from_location=TRANSFER_POINT_CODE,
                to_location=location.code,
                pallet_number=pallet.pallet_number,
                product_name=pallet.product_name,
                quantity=pallet.quantity,
                performed_by=user,
                performed_by_username=getattr(user, "username", "") or "",
            )
            _touch_shuttle(f"Loaded {pallet.pallet_number} A1 → {location.code}", location.code)
            record_snapshot()
            return pallet
    except IntegrityError as exc:
        # A concurrent request won the race between our check and our insert.
        raise ConflictError(
            "This location or pallet number was just taken by another operation. Refresh and try again.",
            code="concurrent_conflict",
        ) from exc


def unload_pallet(*, user, location_code: str, expected_pallet_number: str | None = None) -> Pallet:
    """Retrieve the pallet from storage back to A1 and remove it from stock."""
    with transaction.atomic():
        location = Location.objects.select_for_update().filter(code=location_code).first()
        if location is None:
            raise ConflictError(f"Location {location_code} does not exist.", code="invalid_location")
        if location.is_transfer_point:
            raise ConflictError("A1 is the transfer point; there is nothing stored there.", code="invalid_location")
        pallet = Pallet.objects.select_for_update().filter(location=location, status=PalletStatus.STORED).first()
        if pallet is None:
            raise ConflictError(f"Location {location.code} is already free.", code="location_empty")
        if expected_pallet_number and pallet.pallet_number.lower() != expected_pallet_number.lower():
            raise ConflictError(
                f"Location {location.code} now holds {pallet.pallet_number}, not {expected_pallet_number}. Refresh and try again.",
                code="pallet_mismatch",
            )

        pallet.status = PalletStatus.UNLOADED
        pallet.location = None
        pallet.unloaded_at = timezone.now()
        pallet.unloaded_by = user
        pallet.save(update_fields=["status", "location", "unloaded_at", "unloaded_by"])
        StockMovement.objects.create(
            pallet=pallet,
            movement_type=MovementType.UNLOAD,
            from_location=location.code,
            to_location=TRANSFER_POINT_CODE,
            pallet_number=pallet.pallet_number,
            product_name=pallet.product_name,
            quantity=pallet.quantity,
            performed_by=user,
            performed_by_username=getattr(user, "username", "") or "",
        )
        _touch_shuttle(f"Unloaded {pallet.pallet_number} {location.code} → A1", TRANSFER_POINT_CODE)
        record_snapshot()
        return pallet


def seven_day_history(today: date | None = None) -> list[dict]:
    """Occupancy for the 7 days ending today (UTC), oldest first.

    * today      -> computed live from current stock (source="live")
    * past days  -> stored snapshot (source="recorded" or "synthetic")
    * gaps       -> last known value carried forward (source="carried_forward"),
                    because occupancy only changes when a stock operation runs.
    """
    today = today or timezone.now().date()
    start = today - timedelta(days=6)
    snapshots = {s.date: s for s in OccupancySnapshot.objects.filter(date__gte=start, date__lt=today)}
    previous = OccupancySnapshot.objects.filter(date__lt=start).order_by("-date").first()
    last_known = previous.occupied if previous else None

    result = []
    for offset in range(7):
        day = start + timedelta(days=offset)
        if day == today:
            occupied = occupancy_summary()["occupied"]
            source = "live"
        elif day in snapshots:
            occupied = snapshots[day].occupied
            source = "synthetic" if snapshots[day].is_synthetic else "recorded"
        elif last_known is not None:
            occupied = last_known
            source = "carried_forward"
        else:
            occupied = None
            source = "no_data"
        if occupied is not None:
            last_known = occupied
        free = None if occupied is None else STORAGE_CAPACITY - occupied
        result.append(
            {
                "date": day.isoformat(),
                "capacity": STORAGE_CAPACITY,
                "occupied": occupied,
                "free": free,
                "occupancy_percent": None if occupied is None else round(occupied * 100 / STORAGE_CAPACITY, 1),
                "free_percent": None if free is None else round(free * 100 / STORAGE_CAPACITY, 1),
                "source": source,
            }
        )
    return result
