from django.contrib import admin

from .models import Location, OccupancySnapshot, Pallet, Shuttle, StockMovement


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = ("code", "column", "row", "is_transfer_point")


@admin.register(Pallet)
class PalletAdmin(admin.ModelAdmin):
    list_display = ("pallet_number", "product_name", "quantity", "status", "location", "loaded_at")
    list_filter = ("status",)
    search_fields = ("pallet_number", "barcode", "product_name")


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ("created_at", "movement_type", "pallet_number", "from_location", "to_location", "performed_by_username")
    list_filter = ("movement_type",)


@admin.register(Shuttle)
class ShuttleAdmin(admin.ModelAdmin):
    list_display = ("identifier", "status", "battery_percent", "current_location", "updated_at")


@admin.register(OccupancySnapshot)
class OccupancySnapshotAdmin(admin.ModelAdmin):
    list_display = ("date", "occupied", "capacity", "is_synthetic")
