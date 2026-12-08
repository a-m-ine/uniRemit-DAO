from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from remit.models import FXRoute, RegionalProject, StakeholderUser


@admin.register(StakeholderUser)
class StakeholderAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ("TuniRemit", {"fields": ("role", "governorate", "preferred_dialect", "wallet_address", "identity_verified_at")}),
    )


admin.site.register([FXRoute, RegionalProject])
