from django.contrib.auth import authenticate
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from warehouse.permissions import IsAdminRole

from .models import Role, User
from .serializers import (
    LoginSerializer,
    SetPasswordSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def login(request):
    serializer = LoginSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    user = authenticate(
        request,
        username=serializer.validated_data["username"],
        password=serializer.validated_data["password"],
    )
    if user is None or not user.is_active:
        raise AuthenticationFailed("Invalid username or password.")
    token, _ = Token.objects.get_or_create(user=user)
    user.last_login = timezone.now()
    user.save(update_fields=["last_login"])
    return Response({"token": token.key, "user": UserSerializer(user).data})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def logout(request):
    Token.objects.filter(user=request.user).delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response(UserSerializer(request.user).data)


def _active_admin_count(exclude_pk=None) -> int:
    qs = User.objects.filter(role=Role.ADMIN, is_active=True)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    return qs.count()


@api_view(["GET", "POST"])
@permission_classes([IsAdminRole])
def user_list(request):
    if request.method == "GET":
        return Response(UserSerializer(User.objects.all(), many=True).data)
    serializer = UserCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    user = serializer.save()
    return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([IsAdminRole])
def user_detail(request, pk):
    user = get_object_or_404(User, pk=pk)
    if request.method == "GET":
        return Response(UserSerializer(user).data)

    if request.method == "DELETE":
        # "Delete" deactivates: users are referenced by the stock audit trail.
        changes = {"is_active": False}
    else:
        serializer = UserUpdateSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        changes = serializer.validated_data

    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        losing_admin = user.role == Role.ADMIN and user.is_active and (
            changes.get("is_active") is False or changes.get("role", Role.ADMIN) != Role.ADMIN
        )
        if losing_admin and user.pk == request.user.pk:
            raise ValidationError({"non_field_errors": ["You cannot deactivate or demote your own account."]})
        if losing_admin and _active_admin_count(exclude_pk=user.pk) == 0:
            raise ValidationError({"non_field_errors": ["At least one active administrator is required."]})
        for field, value in changes.items():
            setattr(user, field, value)
        user.save()
        if changes.get("is_active") is False:
            Token.objects.filter(user=user).delete()
    return Response(UserSerializer(user).data)


@api_view(["POST"])
@permission_classes([IsAdminRole])
def user_set_password(request, pk):
    user = get_object_or_404(User, pk=pk)
    serializer = SetPasswordSerializer(data=request.data, context={"user": user})
    serializer.is_valid(raise_exception=True)
    user.set_password(serializer.validated_data["password"])
    user.save(update_fields=["password"])
    # Force re-login everywhere with the new password.
    Token.objects.filter(user=user).delete()
    return Response({"detail": f"Password updated for {user.username}."})
