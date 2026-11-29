from rest_framework.permissions import BasePermission


class _RolePermission(BasePermission):
    attribute = ""
    message = "Your role does not allow this action."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and getattr(user, self.attribute))


class IsAdminRole(_RolePermission):
    attribute = "is_admin_role"
    message = "Only administrators can manage users."


class CanOperateStock(_RolePermission):
    attribute = "can_operate_stock"
    message = "Only administrators and technicians can load or unload pallets."


class CanViewAuditorDashboard(_RolePermission):
    attribute = "can_view_auditor_dashboard"
    message = "Only administrators and auditors can view the auditor dashboard."


class CanViewShuttle(_RolePermission):
    attribute = "can_view_shuttle"
    message = "Only administrators and technicians can view the shuttle."
