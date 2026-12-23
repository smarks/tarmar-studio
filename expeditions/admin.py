from django.contrib import admin

from .models import Expedition, ExpeditionEvent


class ExpeditionEventInline(admin.TabularInline):
    model = ExpeditionEvent
    extra = 0
    fields = ("sequence", "kind", "message", "created_by", "created_at")
    readonly_fields = fields
    can_delete = False


@admin.register(Expedition)
class ExpeditionAdmin(admin.ModelAdmin):
    list_display = ("name", "party", "created_by", "created_at", "ended_at")
    inlines = [ExpeditionEventInline]
