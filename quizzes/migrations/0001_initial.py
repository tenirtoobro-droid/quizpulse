from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import quizzes.models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Tag",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=40, unique=True, verbose_name="Название тега")),
                ("slug", models.SlugField(blank=True, max_length=50, unique=True, verbose_name="Slug")),
            ],
            options={
                "verbose_name": "Тег",
                "verbose_name_plural": "Теги",
                "ordering": ["name"],
            },
        ),
        migrations.CreateModel(
            name="Quiz",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=160, verbose_name="Название квиза")),
                ("description", models.TextField(blank=True, verbose_name="Описание")),
                ("cover_image_url", models.URLField(blank=True, max_length=500, verbose_name="Ссылка на обложку")),
                (
                    "category",
                    models.CharField(
                        choices=[
                            ("general", "Общее"),
                            ("programming", "Программирование и IT"),
                            ("cybersecurity", "Кибербезопасность"),
                            ("databases", "Базы данных и SQL"),
                            ("networks", "Компьютерные сети"),
                            ("languages", "Иностранные языки"),
                            ("science", "Математика и логика"),
                            ("games", "Игры и поп-культура"),
                        ],
                        default="general",
                        max_length=32,
                        verbose_name="Категория",
                    ),
                ),
                (
                    "visibility",
                    models.CharField(
                        choices=[
                            ("public", "Публичный (виден всем в каталоге)"),
                            ("private", "Приватный (только для автора)"),
                        ],
                        default="public",
                        max_length=16,
                        verbose_name="Публикация",
                    ),
                ),
                ("owner_session_key", models.CharField(blank=True, db_index=True, default="", max_length=40, verbose_name="Ключ сессии автора-гостя")),
                ("plays_count", models.PositiveIntegerField(default=0, verbose_name="Запусков")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Создан")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Обновлён")),
                (
                    "author",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="quizzes",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Автор",
                    ),
                ),
                ("tags", models.ManyToManyField(blank=True, related_name="quizzes", to="quizzes.tag", verbose_name="Теги")),
            ],
            options={
                "verbose_name": "Квиз",
                "verbose_name_plural": "Квизы",
                "ordering": ["-created_at"],
            },
        ),
        migrations.CreateModel(
            name="Question",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("text", models.CharField(max_length=400, verbose_name="Текст вопроса")),
                ("media_file", models.FileField(blank=True, upload_to="question_media/", validators=[quizzes.models.validate_question_media], verbose_name="Медиафайл")),
                ("time_limit", models.PositiveIntegerField(default=20, verbose_name="Время (сек)")),
                ("points", models.PositiveIntegerField(default=1000, verbose_name="Баллы")),
                ("order", models.PositiveIntegerField(default=0, verbose_name="Порядок")),
                (
                    "quiz",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="questions",
                        to="quizzes.quiz",
                        verbose_name="Квиз",
                    ),
                ),
            ],
            options={
                "verbose_name": "Вопрос",
                "verbose_name_plural": "Вопросы",
                "ordering": ["order", "id"],
            },
        ),
        migrations.CreateModel(
            name="Choice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("text", models.CharField(max_length=250, verbose_name="Текст варианта")),
                ("is_correct", models.BooleanField(default=False, verbose_name="Правильный")),
                ("color_index", models.PositiveSmallIntegerField(default=0, verbose_name="Цвет (0-3)")),
                (
                    "question",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="choices",
                        to="quizzes.question",
                        verbose_name="Вопрос",
                    ),
                ),
            ],
            options={
                "verbose_name": "Вариант ответа",
                "verbose_name_plural": "Варианты ответа",
                "ordering": ["color_index", "id"],
            },
        ),
        migrations.CreateModel(
            name="Attempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("session_key", models.CharField(blank=True, db_index=True, default="", max_length=40, verbose_name="Ключ сессии гостя")),
                ("nickname", models.CharField(default="Игрок", max_length=80, verbose_name="Никнейм")),
                ("score", models.IntegerField(default=0, verbose_name="Очки")),
                ("correct_count", models.PositiveIntegerField(default=0, verbose_name="Верных ответов")),
                ("total_questions", models.PositiveIntegerField(default=0, verbose_name="Всего вопросов")),
                ("completed_at", models.DateTimeField(auto_now_add=True, verbose_name="Дата")),
                (
                    "quiz",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="attempts",
                        to="quizzes.quiz",
                        verbose_name="Квиз",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="quiz_attempts",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Игрок",
                    ),
                ),
            ],
            options={
                "verbose_name": "Результат",
                "verbose_name_plural": "Результаты",
                "ordering": ["-score", "completed_at"],
            },
        ),
    ]
