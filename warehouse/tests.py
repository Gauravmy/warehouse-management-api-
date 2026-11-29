import os
import threading
from datetime import timedelta
from unittest import mock

from django.core.management import call_command
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.models import Role, User
from warehouse.models import Location, OccupancySnapshot, Pallet, PalletStatus, Shuttle, StockMovement
from warehouse.services import seven_day_history

VALID = {"pallet_number": "PAL-1001", "barcode": "4006381333931", "product_name": "Widgets", "quantity": 10, "location": "B3"}


class Base(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", password="x-Admin-pass-1", role=Role.ADMIN)
        self.auditor = User.objects.create_user("auditor", password="x-Audit-pass-1", role=Role.AUDITOR)
        self.tech = User.objects.create_user("tech", password="x-Tech-pass-1", role=Role.TECHNICIAN)

    def as_(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def load(self, user=None, **overrides):
        return self.as_(user or self.tech).post("/api/pallets/load/", {**VALID, **overrides}, format="json")


class GridTests(Base):
    def test_grid_has_25_cells_with_a1_transfer_point(self):
        res = self.as_(self.auditor).get("/api/warehouse/")
        self.assertEqual(res.status_code, 200)
        locs = res.data["locations"]
        self.assertEqual(len(locs), 25)
        a1 = next(l for l in locs if l["code"] == "A1")
        self.assertEqual(a1["state"], "TRANSFER")
        self.assertEqual(sum(1 for l in locs if l["state"] == "FREE"), 24)
        self.assertEqual(res.data["summary"]["capacity"], 24)

    def test_unauthenticated_is_401_with_error_shape(self):
        res = APIClient().get("/api/warehouse/")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.data["error"]["code"], "not_authenticated")

    def test_health_is_public(self):
        res = APIClient().get("/api/health/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "ok")


class LoadTests(Base):
    def test_load_success_records_movement_and_snapshot(self):
        res = self.load()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["location"], "B3")
        p = Pallet.objects.get(pallet_number="PAL-1001")
        self.assertEqual(p.status, PalletStatus.STORED)
        mv = StockMovement.objects.get(pallet=p)
        self.assertEqual((mv.movement_type, mv.from_location, mv.to_location), ("LOAD", "A1", "B3"))
        self.assertEqual(OccupancySnapshot.objects.get(date=timezone.now().date()).occupied, 1)
        self.assertEqual(Shuttle.objects.first().current_location, "B3")

    def test_duplicate_pallet_number_rejected_case_insensitive(self):
        self.assertEqual(self.load().status_code, 201)
        res = self.load(pallet_number="pal-1001", location="C3")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.data["error"]["code"], "duplicate_pallet")

    def test_occupied_location_rejected(self):
        self.load()
        res = self.load(pallet_number="PAL-2")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.data["error"]["code"], "location_occupied")

    def test_transfer_point_rejected(self):
        res = self.load(location="A1")
        self.assertEqual(res.status_code, 400)
        self.assertIn("location", res.data["error"]["fields"])

    def test_invalid_inputs_rejected(self):
        cases = [
            {"quantity": 0}, {"quantity": -5}, {"quantity": 2.5}, {"quantity": "abc"}, {"quantity": 100001},
            {"barcode": "12 34"}, {"barcode": "abc"}, {"barcode": "!!!!!!!"},
            {"pallet_number": ""}, {"pallet_number": "has space"}, {"product_name": "   "},
            {"location": "F1"}, {"location": "B6"}, {"location": ""},
        ]
        for case in cases:
            with self.subTest(case=case):
                res = self.load(**case)
                self.assertEqual(res.status_code, 400, res.data)
                self.assertEqual(res.data["error"]["code"], "validation_error")
        self.assertEqual(Pallet.objects.count(), 0)

    def test_missing_fields_rejected(self):
        res = self.as_(self.tech).post("/api/pallets/load/", {}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertEqual(set(res.data["error"]["fields"]), {"pallet_number", "barcode", "product_name", "quantity", "location"})

    def test_pallet_number_reusable_after_unload(self):
        self.load()
        self.as_(self.tech).post("/api/locations/B3/unload/", {}, format="json")
        self.assertEqual(self.load(location="C1").status_code, 201)

    def test_auditor_cannot_load(self):
        res = self.load(user=self.auditor)
        self.assertEqual(res.status_code, 403)
        self.assertEqual(Pallet.objects.count(), 0)

    def test_admin_can_load(self):
        self.assertEqual(self.load(user=self.admin).status_code, 201)


class UnloadTests(Base):
    def test_unload_frees_location_and_records_movement(self):
        self.load()
        res = self.as_(self.tech).post("/api/locations/B3/unload/", {"pallet_number": "PAL-1001"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        p = Pallet.objects.get()
        self.assertEqual(p.status, PalletStatus.UNLOADED)
        self.assertIsNone(p.location)
        self.assertEqual(p.last_location_code, "B3")
        types = list(StockMovement.objects.order_by("id").values_list("movement_type", "from_location", "to_location"))
        self.assertEqual(types, [("LOAD", "A1", "B3"), ("UNLOAD", "B3", "A1")])
        grid = self.as_(self.auditor).get("/api/warehouse/").data
        self.assertEqual(next(l for l in grid["locations"] if l["code"] == "B3")["state"], "FREE")
        self.assertEqual(grid["summary"]["occupied"], 0)

    def test_unload_empty_location_conflict(self):
        res = self.as_(self.tech).post("/api/locations/C3/unload/", {}, format="json")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.data["error"]["code"], "location_empty")

    def test_unload_mismatched_pallet_conflict(self):
        self.load()
        res = self.as_(self.tech).post("/api/locations/B3/unload/", {"pallet_number": "OTHER"}, format="json")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(Pallet.objects.get().status, PalletStatus.STORED)

    def test_auditor_cannot_unload(self):
        self.load()
        res = self.as_(self.auditor).post("/api/locations/B3/unload/", {}, format="json")
        self.assertEqual(res.status_code, 403)


class RoleAccessTests(Base):
    def test_auditor_dashboard_access(self):
        self.assertEqual(self.as_(self.auditor).get("/api/auditor/dashboard/").status_code, 200)
        self.assertEqual(self.as_(self.admin).get("/api/auditor/dashboard/").status_code, 200)
        self.assertEqual(self.as_(self.tech).get("/api/auditor/dashboard/").status_code, 403)

    def test_shuttle_access(self):
        # Every role can view the shuttle; only admins can change it.
        for user in (self.tech, self.admin, self.auditor):
            self.assertEqual(self.as_(user).get("/api/shuttles/").status_code, 200)
        sid = Shuttle.objects.first().id
        self.assertEqual(self.as_(self.auditor).get(f"/api/shuttles/{sid}/").status_code, 200)
        self.assertIsNotNone(self.as_(self.auditor).get("/api/dashboard/").data["shuttle"])
        for user in (self.tech, self.auditor):
            self.assertEqual(self.as_(user).patch(f"/api/shuttles/{sid}/", {"battery_percent": 50}, format="json").status_code, 403)
        res = self.as_(self.admin).patch(f"/api/shuttles/{sid}/", {"battery_percent": 50, "status": "CHARGING"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(Shuttle.objects.get(id=sid).battery_percent, 50)
        res = self.as_(self.admin).patch(f"/api/shuttles/{sid}/", {"battery_percent": 101}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_user_admin_only(self):
        for user in (self.auditor, self.tech):
            self.assertEqual(self.as_(user).get("/api/users/").status_code, 403)
        self.assertEqual(self.as_(self.admin).get("/api/users/").status_code, 200)


class HistoryTests(Base):
    def test_auditor_dashboard_history_has_7_days_and_live_today(self):
        call_command("seed_demo", "--skip-users", stdout=open(os.devnull, "w"))
        data = self.as_(self.auditor).get("/api/auditor/dashboard/").data
        hist = data["history"]
        self.assertEqual(len(hist), 7)
        self.assertEqual(hist[-1]["source"], "live")
        self.assertEqual(hist[-1]["occupied"], data["summary"]["occupied"])
        self.assertTrue(all(h["source"] == "synthetic" for h in hist[:-1]))
        for h in hist:
            self.assertEqual(h["occupied"] + h["free"], 24)

    def test_carry_forward_for_gaps(self):
        today = timezone.now().date()
        OccupancySnapshot.objects.create(date=today - timedelta(days=10), occupied=5)
        hist = seven_day_history(today)
        self.assertEqual(hist[0]["source"], "carried_forward")
        self.assertEqual(hist[0]["occupied"], 5)


class SeedTests(APITestCase):
    env = {
        "EVAL_ADMIN_USERNAME": "eadmin", "EVAL_ADMIN_PASSWORD": "Admin-pass-123",
        "EVAL_AUDITOR_USERNAME": "eaud", "EVAL_AUDITOR_PASSWORD": "Audit-pass-123",
        "EVAL_TECHNICIAN_USERNAME": "etech", "EVAL_TECHNICIAN_PASSWORD": "Tech-pass-123",
    }

    def test_seed_is_idempotent_and_preserves_unrelated_data(self):
        with mock.patch.dict(os.environ, self.env):
            call_command("seed_demo", stdout=open(os.devnull, "w"))
            other = User.objects.create_user("someone", password="Other-pass-123", role=Role.TECHNICIAN)
            counts = (User.objects.count(), Pallet.objects.count(), StockMovement.objects.count(),
                      OccupancySnapshot.objects.count(), Location.objects.count(), Shuttle.objects.count())
            call_command("seed_demo", stdout=open(os.devnull, "w"))
            counts2 = (User.objects.count(), Pallet.objects.count(), StockMovement.objects.count(),
                       OccupancySnapshot.objects.count(), Location.objects.count(), Shuttle.objects.count())
        self.assertEqual(counts, counts2)
        self.assertTrue(User.objects.filter(pk=other.pk).exists())
        self.assertEqual(User.objects.get(username="eaud").role, Role.AUDITOR)
        for username, pw in (("eadmin", "Admin-pass-123"), ("eaud", "Audit-pass-123"), ("etech", "Tech-pass-123")):
            res = APIClient().post("/api/auth/login/", {"username": username, "password": pw}, format="json")
            self.assertEqual(res.status_code, 200, username)

    def test_seed_updates_password_and_role(self):
        with mock.patch.dict(os.environ, self.env):
            call_command("seed_demo", stdout=open(os.devnull, "w"))
        u = User.objects.get(username="etech")
        u.role = Role.AUDITOR
        u.is_active = False
        u.save()
        with mock.patch.dict(os.environ, {**self.env, "EVAL_TECHNICIAN_PASSWORD": "Changed-pass-456"}):
            call_command("seed_demo", stdout=open(os.devnull, "w"))
        u.refresh_from_db()
        self.assertEqual(u.role, Role.TECHNICIAN)
        self.assertTrue(u.is_active)
        self.assertTrue(u.check_password("Changed-pass-456"))

    def test_seed_does_not_recreate_unloaded_sample_pallet(self):
        with mock.patch.dict(os.environ, self.env):
            call_command("seed_demo", stdout=open(os.devnull, "w"))
            p = Pallet.objects.get(pallet_number="SEED-0001")
            p.status, p.location = PalletStatus.UNLOADED, None
            p.save()
            call_command("seed_demo", stdout=open(os.devnull, "w"))
        self.assertEqual(Pallet.objects.filter(pallet_number="SEED-0001").count(), 1)
        self.assertEqual(Pallet.objects.get(pallet_number="SEED-0001").status, PalletStatus.UNLOADED)

    def test_seed_rejects_passwords_violating_policy(self):
        from django.core.management.base import CommandError
        for bad in ("short-pw-1", "has a space in it", "x" * 129):
            with self.subTest(bad=bad), mock.patch.dict(os.environ, {**self.env, "EVAL_AUDITOR_PASSWORD": bad}):
                with self.assertRaises(CommandError):
                    call_command("seed_demo", stdout=open(os.devnull, "w"))
        with mock.patch.dict(os.environ, {**self.env, "EVAL_AUDITOR_PASSWORD": self.env["EVAL_ADMIN_PASSWORD"]}):
            with self.assertRaisesMessage(CommandError, "EVAL_ADMIN_PASSWORD = EVAL_AUDITOR_PASSWORD"):
                call_command("seed_demo", stdout=open(os.devnull, "w"))
        self.assertFalse(User.objects.exists())

    def test_seed_strips_surrounding_whitespace_from_env(self):
        padded = {**self.env, "EVAL_ADMIN_PASSWORD": "  Admin-pass-123" + chr(10), "EVAL_ADMIN_USERNAME": " eadmin "}
        with mock.patch.dict(os.environ, padded):
            call_command("seed_demo", stdout=open(os.devnull, "w"))
        self.assertTrue(User.objects.get(username="eadmin").check_password("Admin-pass-123"))

    def test_seed_fails_clearly_without_env(self):
        from django.core.management.base import CommandError
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(CommandError):
                call_command("seed_demo", stdout=open(os.devnull, "w"))


class ConcurrencyTests(TransactionTestCase):
    """Two technicians load into the same location at the same moment: exactly one wins."""

    def test_simultaneous_loads_same_location(self):
        # TransactionTestCase flushes rows created by data migrations, so rebuild the grid.
        for row in range(1, 6):
            for col in "ABCDE":
                Location.objects.get_or_create(code=f"{col}{row}", defaults={"column": col, "row": row, "is_transfer_point": f"{col}{row}" == "A1"})
        users = [User.objects.create_user(f"t{i}", password="x-Tech-pass-1", role=Role.TECHNICIAN) for i in range(2)]
        results = []
        barrier = threading.Barrier(2)

        def worker(i):
            client = APIClient()
            client.force_authenticate(users[i])
            barrier.wait()
            res = client.post("/api/pallets/load/", {**VALID, "pallet_number": f"RACE-{i}", "location": "D4"}, format="json")
            results.append(res.status_code)
            connection.close()

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(results), [201, 409])
        self.assertEqual(Pallet.objects.filter(location__code="D4").count(), 1)
