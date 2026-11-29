"""Idempotent demo seed.

Creates or updates:
  * the three demo accounts from EVAL_* environment variables,
  * the 25 grid locations (A1 = transfer point),
  * one shuttle (only created if missing; existing values are left alone),
  * a fixed set of sample pallets (only if that pallet number has never
    existed and its target location is free),
  * reproducible synthetic occupancy history for the six days before today
    (only for days that have no snapshot yet; real snapshots are never
    overwritten).

Running it repeatedly never duplicates records and never deletes anything.
"""
import os
import random
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import Role, User
from accounts.validators import password_policy_errors
from warehouse.models import (
    COLUMNS,
    ROWS,
    STORAGE_CAPACITY,
    TRANSFER_POINT_CODE,
    Location,
    MovementType,
    OccupancySnapshot,
    Pallet,
    PalletStatus,
    Shuttle,
    ShuttleStatus,
    StockMovement,
)
from warehouse.services import record_snapshot

ACCOUNTS = [
    ("EVAL_ADMIN_USERNAME", "EVAL_ADMIN_PASSWORD", Role.ADMIN, "admin"),
    ("EVAL_AUDITOR_USERNAME", "EVAL_AUDITOR_PASSWORD", Role.AUDITOR, "auditor"),
    ("EVAL_TECHNICIAN_USERNAME", "EVAL_TECHNICIAN_PASSWORD", Role.TECHNICIAN, "technician"),
]

SAMPLE_PALLETS = [
    # pallet_number, barcode, product, qty, location
    ("SEED-0001", "4006381333931", "Steel Bolts M8", 1200, "B2"),
    ("SEED-0002", "5012345678900", "Packaging Film Rolls", 48, "C4"),
    ("SEED-0003", "7612345000017", "Hydraulic Oil 20L", 32, "D1"),
    ("SEED-0004", "9780201379624", "Safety Gloves (L)", 500, "E5"),
    ("SEED-0005", "8712345678906", "Cardboard Boxes 40x30", 300, "A3"),
    ("SEED-0006", "0012345678905", "Copper Wire Spools", 24, "C2"),
]


def synthetic_occupied(day) -> int:
    """Deterministic pseudo-random occupancy for a given date (same date -> same value)."""
    rng = random.Random(f"wms-synthetic-{day.isoformat()}")
    return rng.randint(6, 19)


class Command(BaseCommand):
    help = "Create or update demo users and reproducible sample data (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--skip-users", action="store_true", help="Do not touch user accounts.")

    @transaction.atomic
    def handle(self, *args, **options):
        if not options["skip_users"]:
            self._seed_users()
        self._seed_locations()
        self._seed_shuttle()
        self._seed_pallets()
        self._seed_history()
        self.stdout.write(self.style.SUCCESS("seed_demo complete."))

    def _seed_users(self):
        # Surrounding whitespace (e.g. a newline pasted into a hosting dashboard)
        # is not part of the password; whitespace inside it is still rejected.
        env = {var: os.environ.get(var, "").strip() for user_var, pw_var, _, _ in ACCOUNTS for var in (user_var, pw_var)}
        missing = [pw for _, pw, _, _ in ACCOUNTS if not env[pw]]
        if missing:
            raise CommandError(
                "Missing required environment variables: " + ", ".join(missing)
                + ". Set EVAL_*_USERNAME / EVAL_*_PASSWORD (see .env.example)."
            )
        invalid = [f"{pw} ({len(env[pw])} chars): {'; '.join(password_policy_errors(env[pw]))}"
                   for _, pw, _, _ in ACCOUNTS if password_policy_errors(env[pw])]
        if invalid:
            raise CommandError("Demo passwords do not meet the policy (12-128 chars, no whitespace): " + " | ".join(invalid))
        pw_vars = [pw for _, pw, _, _ in ACCOUNTS]
        same = [f"{a} = {b}" for i, a in enumerate(pw_vars) for b in pw_vars[i + 1:] if env[a] == env[b]]
        if same:
            raise CommandError("Use a different password for each demo account. Identical values: " + ", ".join(same))
        for user_var, pw_var, role, default_username in ACCOUNTS:
            username = env[user_var] or default_username
            user = User.objects.filter(username__iexact=username).first()
            created = user is None
            if created:
                user = User(username=username)
            user.role = role
            user.is_active = True
            user.is_staff = role == Role.ADMIN
            user.is_superuser = role == Role.ADMIN
            user.set_password(env[pw_var])
            user.save()
            self.stdout.write(f"  {'created' if created else 'updated'} {role.label.lower()} account '{username}'")

    def _seed_locations(self):
        created = 0
        for row in ROWS:
            for column in COLUMNS:
                code = f"{column}{row}"
                _, was_created = Location.objects.get_or_create(
                    code=code,
                    defaults={"column": column, "row": row, "is_transfer_point": code == TRANSFER_POINT_CODE},
                )
                created += int(was_created)
        self.stdout.write(f"  locations: {created} created, {Location.objects.count()} total")

    def _seed_shuttle(self):
        _, created = Shuttle.objects.get_or_create(
            identifier="SHUTTLE-01",
            defaults={"status": ShuttleStatus.IDLE, "battery_percent": 87, "current_location": TRANSFER_POINT_CODE},
        )
        self.stdout.write(f"  shuttle SHUTTLE-01: {'created' if created else 'kept existing values'}")

    def _seed_pallets(self):
        admin = User.objects.filter(role=Role.ADMIN, is_active=True).order_by("id").first()
        created = 0
        for number, barcode, product, qty, code in SAMPLE_PALLETS:
            if Pallet.objects.filter(pallet_number__iexact=number).exists():
                continue  # seeded before (possibly unloaded since) - never recreate
            location = Location.objects.get(code=code)
            if Pallet.objects.filter(location=location).exists():
                continue  # location in use by real stock - leave it alone
            pallet = Pallet.objects.create(
                pallet_number=number, barcode=barcode, product_name=product, quantity=qty,
                location=location, status=PalletStatus.STORED, loaded_by=admin, last_location_code=code,
            )
            StockMovement.objects.create(
                pallet=pallet, movement_type=MovementType.LOAD, from_location=TRANSFER_POINT_CODE,
                to_location=code, pallet_number=number, product_name=product, quantity=qty,
                performed_by=admin, performed_by_username="seed_demo", note="Sample data from seed_demo",
            )
            created += 1
        self.stdout.write(f"  sample pallets: {created} created")

    def _seed_history(self):
        today = timezone.now().date()
        created = 0
        for offset in range(6, 0, -1):
            day = today - timedelta(days=offset)
            _, was_created = OccupancySnapshot.objects.get_or_create(
                date=day,
                defaults={"occupied": synthetic_occupied(day), "capacity": STORAGE_CAPACITY, "is_synthetic": True},
            )
            created += int(was_created)
        record_snapshot(today)
        self.stdout.write(f"  synthetic history days: {created} created (existing days untouched)")
