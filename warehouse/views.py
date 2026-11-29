from django.db import connection
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from . import services
from .models import Location, Pallet, PalletStatus, Shuttle, StockMovement
from .permissions import CanOperateStock, CanViewAuditorDashboard, CanViewShuttle, IsAdminRole
from .serializers import (
    LoadPalletSerializer,
    LocationSerializer,
    PalletSerializer,
    ShuttleSerializer,
    StockMovementSerializer,
    UnloadPalletSerializer,
)


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        db_ok = True
    except Exception:  # pragma: no cover - only hit when the DB is down
        db_ok = False
    body = {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "unavailable",
        "database_engine": connection.vendor,
        "time": timezone.now().isoformat(),
    }
    return Response(body, status=status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def warehouse_state(request):
    """Full grid plus summary. Polled by the UI every few seconds."""
    locations = Location.objects.select_related("pallet", "pallet__loaded_by", "pallet__unloaded_by").all()
    return Response(
        {
            "columns": ["A", "B", "C", "D", "E"],
            "rows": [1, 2, 3, 4, 5],
            "locations": LocationSerializer(locations, many=True).data,
            "summary": services.occupancy_summary(),
            "server_time": timezone.now().isoformat(),
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def location_detail(request, code):
    location = get_object_or_404(Location.objects.select_related("pallet"), code=code.upper())
    return Response(LocationSerializer(location).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def pallet_list(request):
    qs = Pallet.objects.select_related("location", "loaded_by", "unloaded_by")
    wanted = request.query_params.get("status", "STORED").upper()
    if wanted != "ALL":
        qs = qs.filter(status=wanted)
    return Response(PalletSerializer(qs, many=True).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def pallet_detail(request, pk):
    pallet = get_object_or_404(Pallet.objects.select_related("location", "loaded_by", "unloaded_by"), pk=pk)
    data = PalletSerializer(pallet).data
    data["movements"] = StockMovementSerializer(pallet.movements.all(), many=True).data
    return Response(data)


@api_view(["POST"])
@permission_classes([CanOperateStock])
def load_pallet(request):
    serializer = LoadPalletSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    pallet = services.load_pallet(
        user=request.user,
        pallet_number=data["pallet_number"],
        barcode=data["barcode"],
        product_name=data["product_name"],
        quantity=data["quantity"],
        location_code=data["location"],
    )
    return Response(PalletSerializer(pallet).data, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([CanOperateStock])
def unload_location(request, code):
    serializer = UnloadPalletSerializer(data=request.data or {})
    serializer.is_valid(raise_exception=True)
    pallet = services.unload_pallet(
        user=request.user,
        location_code=code.upper(),
        expected_pallet_number=serializer.validated_data.get("pallet_number") or None,
    )
    return Response(PalletSerializer(pallet).data, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def movement_list(request):
    try:
        limit = max(1, min(int(request.query_params.get("limit", 20)), 200))
    except ValueError:
        limit = 20
    qs = StockMovement.objects.all()[:limit]
    return Response(StockMovementSerializer(qs, many=True).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def dashboard(request):
    """Current-state overview available to every role."""
    recent = StockMovement.objects.all()[:8]
    shuttle = Shuttle.objects.order_by("id").first() if request.user.can_view_shuttle else None
    return Response(
        {
            "summary": services.occupancy_summary(),
            "recent_movements": StockMovementSerializer(recent, many=True).data,
            "shuttle": ShuttleSerializer(shuttle).data if shuttle else None,
            "server_time": timezone.now().isoformat(),
        }
    )


@api_view(["GET"])
@permission_classes([CanViewAuditorDashboard])
def auditor_dashboard(request):
    pallets = Pallet.objects.filter(status=PalletStatus.STORED).select_related("location", "loaded_by")
    return Response(
        {
            "summary": services.occupancy_summary(),
            "pallets": PalletSerializer(pallets.order_by("location__row", "location__column"), many=True).data,
            "history": services.seven_day_history(),
            "history_definition": (
                "One point per UTC day for the 7 days ending today. Today is computed live from "
                "current stock. Earlier days use the stored end-of-day snapshot: 'recorded' rows are "
                "written by real load/unload operations, 'synthetic' rows are reproducible demo data "
                "created by seed_demo for days before the system was in use, and 'carried_forward' "
                "repeats the last known value for days without operations."
            ),
            "server_time": timezone.now().isoformat(),
        }
    )


@api_view(["GET"])
@permission_classes([CanViewShuttle])
def shuttle_list(request):
    return Response(ShuttleSerializer(Shuttle.objects.all(), many=True).data)


@api_view(["GET", "PATCH"])
def shuttle_detail(request, pk):
    if request.method == "GET":
        if not CanViewShuttle().has_permission(request, None):
            return Response(
                {"error": {"code": "permission_denied", "message": CanViewShuttle.message, "fields": {}},
                 "detail": CanViewShuttle.message},
                status=status.HTTP_403_FORBIDDEN,
            )
    elif not IsAdminRole().has_permission(request, None):
        msg = "Only administrators can change shuttle settings."
        return Response(
            {"error": {"code": "permission_denied", "message": msg, "fields": {}}, "detail": msg},
            status=status.HTTP_403_FORBIDDEN,
        )
    shuttle = get_object_or_404(Shuttle, pk=pk)
    if request.method == "PATCH":
        serializer = ShuttleSerializer(shuttle, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
    return Response(ShuttleSerializer(shuttle).data)
