from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

COLUMNS = ["A", "B", "C", "D", "E"]
ROWS = [1, 2, 3, 4, 5]
TRANSFER_POINT_CODE = "A1"
STORAGE_CAPACITY = len(COLUMNS) * len(ROWS) - 1  # 24 storage locations


class Location(models.Model):
    """One cell of the 5x5 grid. A1 is the transfer point, the rest are storage."""

    code = models.CharField(max_length=2, unique=True)
    column = models.CharField(max_length=1)
    row = models.PositiveSmallIntegerField()
    is_transfer_point = models.BooleanField(default=False)

    class Meta:
        ordering = ["row", "column"]
        constraints = [
            models.UniqueConstraint(fields=["column", "row"], name="location_unique_cell"),
            models.CheckConstraint(condition=Q(column__in=COLUMNS), name="location_column_valid"),
            models.CheckConstraint(condition=Q(row__gte=1, row__lte=5), name="location_row_valid"),
        ]

    def __str__(self) -> str:
        return self.code


class PalletStatus(models.TextChoices):
    STORED = "STORED", "Stored"
    UNLOADED = "UNLOADED", "Unloaded"


class Pallet(models.Model):
    """A pallet that has been loaded into the warehouse.

    While STORED the pallet occupies exactly one storage location. Unloading
    sets status=UNLOADED and clears `location`, so the record is kept for
    traceability but no longer counts as stock.
    """

    pallet_number = models.CharField(max_length=32)
    barcode = models.CharField(max_length=32)
    product_name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(100000)]
    )
    location = models.OneToOneField(
        Location,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pallet",
    )
    status = models.CharField(max_length=10, choices=PalletStatus.choices, default=PalletStatus.STORED)
    loaded_at = models.DateTimeField(auto_now_add=True)
    loaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    unloaded_at = models.DateTimeField(null=True, blank=True)
    unloaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    last_location_code = models.CharField(max_length=2, blank=True, default="")

    class Meta:
        ordering = ["-loaded_at"]
        constraints = [
            # A pallet number may only be in stock once at any time
            # (case-insensitive, so "pal-1" and "PAL-1" are the same pallet).
            models.UniqueConstraint(
                Lower("pallet_number"),
                condition=Q(status="STORED"),
                name="pallet_number_unique_while_stored",
            ),
            # Stored pallets must have a location; unloaded pallets must not.
            models.CheckConstraint(
                condition=(Q(status="STORED", location__isnull=False) | Q(status="UNLOADED", location__isnull=True)),
                name="pallet_location_matches_status",
            ),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="pallet_quantity_positive"),
        ]
        indexes = [models.Index(fields=["status"])]

    def __str__(self) -> str:
        return self.pallet_number


class MovementType(models.TextChoices):
    LOAD = "LOAD", "Load"
    UNLOAD = "UNLOAD", "Unload"


class StockMovement(models.Model):
    """Immutable audit trail of every load and unload."""

    pallet = models.ForeignKey(Pallet, on_delete=models.PROTECT, related_name="movements")
    movement_type = models.CharField(max_length=8, choices=MovementType.choices)
    from_location = models.CharField(max_length=2)
    to_location = models.CharField(max_length=2)
    pallet_number = models.CharField(max_length=32)
    product_name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField()
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    performed_by_username = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    note = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        ordering = ["-created_at", "-id"]


class ShuttleStatus(models.TextChoices):
    IDLE = "IDLE", "Idle"
    MOVING = "MOVING", "Moving"
    CHARGING = "CHARGING", "Charging"
    MAINTENANCE = "MAINTENANCE", "Maintenance"
    ERROR = "ERROR", "Error"


class Shuttle(models.Model):
    identifier = models.CharField(max_length=32, unique=True)
    status = models.CharField(max_length=12, choices=ShuttleStatus.choices, default=ShuttleStatus.IDLE)
    battery_percent = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    current_location = models.CharField(max_length=2, default=TRANSFER_POINT_CODE)
    last_task = models.CharField(max_length=120, blank=True, default="")
    total_moves = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["identifier"]
        constraints = [
            models.CheckConstraint(
                condition=Q(battery_percent__gte=0, battery_percent__lte=100),
                name="shuttle_battery_range",
            )
        ]

    def __str__(self) -> str:
        return self.identifier


class OccupancySnapshot(models.Model):
    """One row per calendar day (UTC) describing storage occupancy.

    `is_synthetic=True` rows are reproducible demo data produced by
    `seed_demo` for days before the system was in use. Rows written by real
    stock operations have `is_synthetic=False` and record the occupancy after
    the latest operation of that day.
    """

    date = models.DateField(unique=True)
    occupied = models.PositiveSmallIntegerField()
    capacity = models.PositiveSmallIntegerField(default=STORAGE_CAPACITY)
    is_synthetic = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["date"]
        constraints = [
            models.CheckConstraint(condition=Q(occupied__lte=models.F("capacity")), name="snapshot_occupied_le_capacity"),
        ]

    @property
    def free(self) -> int:
        return self.capacity - self.occupied
