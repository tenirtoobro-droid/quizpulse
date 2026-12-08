from django.contrib import admin
from .models import Attempt, Choice, Question, Quiz, Tag


class ChoiceInline(admin.TabularInline):
    model = Choice
    extra = 4
    max_num = 4


class QuestionInline(admin.StackedInline):
    model = Question
    extra = 1


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ("name", "slug")
    search_fields = ("name",)


@admin.register(Quiz)
class QuizAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "category", "visibility", "plays_count", "created_at")
    list_filter = ("visibility", "category", "created_at")
    search_fields = ("title", "description", "author__username")
    inlines = [QuestionInline]


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("text", "quiz", "order", "time_limit", "points")
    list_filter = ("quiz",)
    inlines = [ChoiceInline]


@admin.register(Attempt)
class AttemptAdmin(admin.ModelAdmin):
    list_display = ("nickname", "quiz", "score", "correct_count", "total_questions", "completed_at")
    list_filter = ("quiz", "completed_at")
    search_fields = ("nickname", "quiz__title")
