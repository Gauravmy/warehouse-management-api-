from django.contrib.auth.models import AbstractUser
from django.db import models


class Role(models.TextChoices):
    """The three roles defined by the assignment.

    Roles are a fixed, code-level enumeration rather than a database table:
    every permission check in the API is written against these exact values,
    so letting administrators invent new roles at runtime would create roles
    that no code understands.
    """

    ADMIN = "ADMIN", "Admin"
    AUDITOR = "AUDITOR", "Auditor"
    TECHNICIAN = "TECHNICIAN", "Technician"


class User(AbstractUser):
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.TECHNICIAN)

    class Meta:
        ordering = ["username"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(role__in=[r.value for r in Role]),
                name="user_role_valid",
            )
        ]

    @property
    def is_admin_role(self) -> bool:
        return self.role == Role.ADMIN

    @property
    def can_operate_stock(self) -> bool:
        return self.role in (Role.ADMIN, Role.TECHNICIAN)

    @property
    def can_view_auditor_dashboard(self) -> bool:
        return self.role in (Role.ADMIN, Role.AUDITOR)

    @property
    def can_view_shuttle(self) -> bool:
        # Shuttle status is visible to every role (auditors read-only).
        return self.role in (Role.ADMIN, Role.AUDITOR, Role.TECHNICIAN)

    @property
    def can_manage_shuttle(self) -> bool:
        return self.role == Role.ADMIN

    def permissions_summary(self) -> dict:
        return {
            "view_warehouse": True,
            "inspect_pallets": True,
            "operate_stock": self.can_operate_stock,
            "view_shuttle": self.can_view_shuttle,
            "manage_shuttle": self.can_manage_shuttle,
            "view_auditor_dashboard": self.can_view_auditor_dashboard,
            "manage_users": self.is_admin_role,
        }
