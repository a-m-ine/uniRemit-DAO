from rest_framework.permissions import BasePermission

from remit.models import Remittance, StakeholderUser

Role = StakeholderUser.Role


def visible_remittances(user):
    rows = Remittance.objects.all()
    if not user.is_authenticated:
        return rows.none()
    if user.role == Role.ADMIN:
        return rows
    if user.role == Role.AUDITOR:
        return rows.filter(governorate=user.governorate).exclude(
            status__in=[Remittance.Status.PLANNING, Remittance.Status.BLOCKED],
        )
    if user.role == Role.INVESTOR:
        return rows.filter(owner=user)
    return rows.none()


class Investor(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == Role.INVESTOR


class RegionalAuditor(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == Role.AUDITOR


class Operator(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role in {Role.ADMIN, Role.SERVICE}
