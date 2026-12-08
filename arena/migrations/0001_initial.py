import arena.models
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("quizzes", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="Room",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("pin", models.CharField(default=arena.models._generate_pin, max_length=8, unique=True, verbose_name="PIN комнаты")),
                ("host_session_key", models.CharField(blank=True, db_index=True, default="", max_length=40, verbose_name="Ключ сессии ведущего-гостя")),
                ("is_active", models.BooleanField(default=True, verbose_name="Активна")),
                ("is_started", models.BooleanField(default=False, verbose_name="Запущена")),
                (
                    "phase",
                    models.CharField(
                        choices=[
                            ("waiting", "Ожидание"),
                            ("question", "Вопрос"),
                            ("results", "Результаты раунда"),
                            ("finished", "Завершена"),
                        ],
                        default="waiting",
                        max_length=16,
                        verbose_name="Этап",
                    ),
                ),
                ("current_question_index", models.PositiveIntegerField(default=0, verbose_name="Индекс вопроса")),
                ("question_started_at", models.DateTimeField(blank=True, null=True, verbose_name="Начало вопроса")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "host",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="hosted_rooms",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Ведущий",
                    ),
                ),
                (
                    "quiz",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="arena_rooms",
                        to="quizzes.quiz",
                        verbose_name="Квиз",
                    ),
                ),
            ],
            options={
                "verbose_name": "Игровая комната",
                "verbose_name_plural": "Игровые комнаты",
                "ordering": ["-created_at"],
            },
        ),
        migrations.CreateModel(
            name="Player",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("nickname", models.CharField(max_length=60, verbose_name="Никнейм")),
                (
                    "avatar",
                    models.CharField(
                        choices=[
                            ("🚀", "Ракета"),
                            ("🐼", "Панда"),
                            ("🦊", "Лиса"),
                            ("🐸", "Лягушка"),
                            ("🐯", "Тигр"),
                            ("🐙", "Осьминог"),
                            ("🦄", "Единорог"),
                            ("🐧", "Пингвин"),
                        ],
                        default="🚀",
                        max_length=8,
                        verbose_name="Аватар",
                    ),
                ),
                ("score", models.IntegerField(default=0, verbose_name="Очки")),
                ("joined_at", models.DateTimeField(auto_now_add=True)),
                (
                    "room",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="players",
                        to="arena.room",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "Игрок",
                "verbose_name_plural": "Игроки",
                "ordering": ["-score", "joined_at"],
            },
        ),
        migrations.CreateModel(
            name="PlayerAnswer",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("is_correct", models.BooleanField(default=False, verbose_name="Правильный")),
                ("score", models.PositiveIntegerField(default=0, verbose_name="Баллы")),
                ("elapsed_seconds", models.PositiveIntegerField(default=0, verbose_name="Время ответа (сек)")),
                ("answered_at", models.DateTimeField(auto_now_add=True)),
                (
                    "choice",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="arena_answers",
                        to="quizzes.choice",
                    ),
                ),
                (
                    "player",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="answers",
                        to="arena.player",
                    ),
                ),
                (
                    "question",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="arena_answers",
                        to="quizzes.question",
                    ),
                ),
            ],
            options={
                "verbose_name": "Ответ игрока",
                "verbose_name_plural": "Ответы игроков",
                "ordering": ["answered_at"],
            },
        ),
        migrations.AddConstraint(
            model_name="playeranswer",
            constraint=models.UniqueConstraint(fields=("player", "question"), name="unique_player_question_answer"),
        ),
    ]
