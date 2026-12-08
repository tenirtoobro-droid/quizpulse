from django.contrib import admin
from .models import Player, PlayerAnswer, Room


class PlayerInline(admin.TabularInline):
    model = Player
    extra = 0


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("pin", "quiz", "host", "phase", "is_active", "created_at")
    list_filter = ("phase", "is_active", "created_at")
    search_fields = ("pin", "quiz__title", "host__username")
    inlines = [PlayerInline]


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ("nickname", "avatar", "room", "score", "joined_at")
    list_filter = ("room",)


@admin.register(PlayerAnswer)
class PlayerAnswerAdmin(admin.ModelAdmin):
    list_display = ("player", "question", "choice", "is_correct", "score", "elapsed_seconds", "answered_at")
    list_filter = ("is_correct", "question__quiz")
