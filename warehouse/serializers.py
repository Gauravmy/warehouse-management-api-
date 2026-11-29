import re

from rest_framework import serializers

from .models import COLUMNS, ROWS, Location, Pallet, Shuttle, ShuttleStatus, StockMovement

PALLET_NUMBER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
BARCODE_RE = re.compile(r"^[A-Za-z0-9-]{6,32}$")
LOCATION_RE = re.compile(r"^[A-Ea-e][1-5]$")
MAX_QUANTITY = 100000


class PalletSerializer(serializers.ModelSerializer):
    location = serializers.CharField(source="location.code", default=None, read_only=True)
    loaded_by = serializers.CharField(source="loaded_by.username", default=None, read_only=True)
    unloaded_by = serializers.CharField(source="unloaded_by.username", default=None, read_only=True)

    class Meta:
        model = Pallet
        fields = [
            "id", "pallet_number", "barcode", "product_name", "quantity", "status",
            "location", "last_location_code", "loaded_at", "loaded_by", "unloaded_at", "unloaded_by",
        ]
        read_only_fields = fields


class LoadPalletSerializer(serializers.Serializer):
    """Input validation for loading. Business-state checks (occupied location,
    duplicate stock) happen inside the transaction in services.load_pallet."""

    pallet_number = serializers.CharField(max_length=32, trim_whitespace=True)
    barcode = serializers.CharField(max_length=32, trim_whitespace=True)
    product_name = serializers.CharField(max_length=120, trim_whitespace=True)
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QUANTITY)
    location = serializers.CharField(max_length=2, trim_whitespace=True)

    default_error_messages = {}

    def to_internal_value(self, data):
        # Reject non-integer quantities such as 2.5 or "3.0" explicitly; DRF
        # would otherwise accept "3.0".
        quantity = data.get("quantity") if hasattr(data, "get") else None
        if isinstance(quantity, float) or (isinstance(quantity, str) and not re.fullmatch(r"\s*-?\d+\s*", quantity)):
            if quantity not in (None, ""):
                raise serializers.ValidationError({"quantity": ["Quantity must be a whole number."]})
        if isinstance(quantity, bool):
            raise serializers.ValidationError({"quantity": ["Quantity must be a whole number."]})
        return super().to_internal_value(data)

    def validate_pallet_number(self, value):
        if not PALLET_NUMBER_RE.fullmatch(value):
            raise serializers.ValidationError(
                "Use 1-32 letters, digits, '.', '_' or '-', starting with a letter or digit."
            )
        return value

    def validate_barcode(self, value):
        if not BARCODE_RE.fullmatch(value):
            raise serializers.ValidationError("Barcode must be 6-32 characters: letters, digits or '-'. No spaces.")
        return value

    def validate_product_name(self, value):
        if not value.strip():
            raise serializers.ValidationError("Product name is required.")
        return value

    def validate_location(self, value):
        value = value.upper()
        if not LOCATION_RE.fullmatch(value):
            raise serializers.ValidationError(
                f"Location must be a column {COLUMNS[0]}-{COLUMNS[-1]} and row {ROWS[0]}-{ROWS[-1]}, e.g. B3."
            )
        if value == "A1":
            raise serializers.ValidationError("A1 is the transfer point and cannot store pallets.")
        return value


class UnloadPalletSerializer(serializers.Serializer):
    pallet_number = serializers.CharField(max_length=32, required=False, allow_blank=True)


class LocationSerializer(serializers.ModelSerializer):
    state = serializers.SerializerMethodField()
    pallet = serializers.SerializerMethodField()

    class Meta:
        model = Location
        fields = ["code", "column", "row", "is_transfer_point", "state", "pallet"]

    def _pallet(self, obj):
        try:
            return obj.pallet
        except Pallet.DoesNotExist:
            return None

    def get_state(self, obj):
        if obj.is_transfer_point:
            return "TRANSFER"
        return "OCCUPIED" if self._pallet(obj) else "FREE"

    def get_pallet(self, obj):
        pallet = self._pallet(obj)
        return PalletSerializer(pallet).data if pallet else None


class StockMovementSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockMovement
        fields = [
            "id", "movement_type", "pallet_number", "product_name", "quantity",
            "from_location", "to_location", "performed_by_username", "created_at", "note",
        ]


class ShuttleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shuttle
        fields = [
            "id", "identifier", "status", "battery_percent", "current_location",
            "last_task", "total_moves", "updated_at",
        ]
        read_only_fields = ["id", "identifier", "current_location", "last_task", "total_moves", "updated_at"]

    def validate_status(self, value):
        if value not in ShuttleStatus.values:
            raise serializers.ValidationError("Unknown shuttle status.")
        return value
