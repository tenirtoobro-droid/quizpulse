import math
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify

QUESTION_MEDIA_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".mp4", ".webm", ".mov", ".ogv",
}
QUESTION_MEDIA_MAX_BYTES = 50 * 1024 * 1024


def _media_signature_matches(ext, head):
    """Check the file's first bytes, so a renamed .exe/.html can't pass as a picture."""
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".gif":
        return head[:6] in (b"GIF87a", b"GIF89a")
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".webm":
        return head.startswith(b"\x1a\x45\xdf\xa3")
    if ext == ".ogv":
        return head.startswith(b"OggS")
    if ext in (".mp4", ".mov"):
        # ISO base media / QuickTime: a box type right after the 4-byte box size.
        return head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot")
    return False


def validate_question_media(value):
    ext = Path(value.name).suffix.lower()
    if ext not in QUESTION_MEDIA_EXTENSIONS:
        raise ValidationError("Разрешены изображения PNG, JPG, WebP, GIF и видео MP4, WebM, MOV, OGV.")
    if value.size > QUESTION_MEDIA_MAX_BYTES:
        raise ValidationError("Размер медиафайла не должен превышать 50 МБ.")
    if getattr(value, "_committed", False):
        return  # already stored file (edit/clone): it was checked when uploaded
    try:
        position = value.tell()
        value.seek(0)
        head = value.read(16)
        value.seek(position)
    except (AttributeError, OSError, ValueError):
        head = b""
    if not _media_signature_matches(ext, head):
        raise ValidationError("Содержимое файла не похоже на изображение или видео указанного формата.")


class Tag(models.Model):
    name = models.CharField("Название тега", max_length=40, unique=True)
    slug = models.SlugField("Slug", max_length=50, unique=True, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Тег"
        verbose_name_plural = "Теги"

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or "tag"
            candidate = base
            idx = 1
            while Tag.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
                candidate = f"{base}-{idx}"
                idx += 1
            self.slug = candidate
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class QuizQuerySet(models.QuerySet):
    def public(self):
        return self.filter(visibility=Quiz.VISIBILITY_PUBLIC)


class Quiz(models.Model):
    VISIBILITY_PUBLIC = "public"
    VISIBILITY_PRIVATE = "private"
    VISIBILITY_CHOICES = [
        (VISIBILITY_PUBLIC, "Публичный (виден всем в каталоге)"),
        (VISIBILITY_PRIVATE, "Приватный (только для автора)"),
    ]

    CATEGORY_CHOICES = [
        ("general", "Общее"),
        ("programming", "Программирование и IT"),
        ("cybersecurity", "Кибербезопасность"),
        ("databases", "Базы данных и SQL"),
        ("networks", "Компьютерные сети"),
        ("languages", "Иностранные языки"),
        ("science", "Математика и логика"),
        ("games", "Игры и поп-культура"),
    ]

    title = models.CharField("Название квиза", max_length=160)
    description = models.TextField("Описание", blank=True)
    cover_image_url = models.URLField("Ссылка на обложку", max_length=500, blank=True)
    category = models.CharField("Категория", max_length=32, choices=CATEGORY_CHOICES, default="general")
    visibility = models.CharField("Публикация", max_length=16, choices=VISIBILITY_CHOICES, default=VISIBILITY_PUBLIC)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="quizzes",
        verbose_name="Автор",
        null=True,
        blank=True,
    )
    owner_session_key = models.CharField("Ключ сессии автора-гостя", max_length=40, blank=True, default="", db_index=True)
    tags = models.ManyToManyField(Tag, related_name="quizzes", blank=True, verbose_name="Теги")
    plays_count = models.PositiveIntegerField("Запусков", default=0)
    created_at = models.DateTimeField("Создан", auto_now_add=True)
    updated_at = models.DateTimeField("Обновлён", auto_now=True)

    objects = QuizQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Квиз"
        verbose_name_plural = "Квизы"

    def can_view(self, user, session_key=None):
        if self.visibility == self.VISIBILITY_PUBLIC:
            return True
        if user is not None and user.is_authenticated and (user.is_superuser or self.author_id == user.id):
            return True
        return bool(session_key and self.owner_session_key == session_key)

    def can_edit(self, user, session_key=None):
        if user is not None and user.is_authenticated and (user.is_superuser or self.author_id == user.id):
            return True
        return bool(session_key and self.owner_session_key == session_key)

    def can_play(self, user, session_key=None):
        return self.can_view(user, session_key)

    @property
    def is_public(self):
        return self.visibility == self.VISIBILITY_PUBLIC

    def __str__(self):
        return self.title


class Question(models.Model):
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="questions", verbose_name="Квиз")
    text = models.CharField("Текст вопроса", max_length=400)
    media_file = models.FileField(
        "Медиафайл",
        upload_to="question_media/",
        blank=True,
        validators=[validate_question_media],
    )
    time_limit = models.PositiveIntegerField("Время (сек)", default=20)
    points = models.PositiveIntegerField("Баллы", default=1000)
    order = models.PositiveIntegerField("Порядок", default=0)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "Вопрос"
        verbose_name_plural = "Вопросы"

    @property
    def media_is_video(self):
        return Path(self.media_file.name).suffix.lower() in {".mp4", ".webm", ".mov", ".ogv"}

    def __str__(self):
        return f"{self.order + 1}. {self.text}"


class Choice(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="choices", verbose_name="Вопрос")
    text = models.CharField("Текст варианта", max_length=250)
    is_correct = models.BooleanField("Правильный", default=False)
    color_index = models.PositiveSmallIntegerField("Цвет (0-3)", default=0)

    class Meta:
        ordering = ["color_index", "id"]
        verbose_name = "Вариант ответа"
        verbose_name_plural = "Варианты ответа"

    def __str__(self):
        return self.text


class Attempt(models.Model):
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="attempts", verbose_name="Квиз")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="quiz_attempts",
        verbose_name="Игрок",
    )
    session_key = models.CharField("Ключ сессии гостя", max_length=40, blank=True, default="", db_index=True)
    nickname = models.CharField("Никнейм", max_length=80, default="Игрок")
    score = models.IntegerField("Очки", default=0)
    correct_count = models.PositiveIntegerField("Верных ответов", default=0)
    total_questions = models.PositiveIntegerField("Всего вопросов", default=0)
    completed_at = models.DateTimeField("Дата", auto_now_add=True)

    class Meta:
        ordering = ["-score", "completed_at"]
        verbose_name = "Результат"
        verbose_name_plural = "Результаты"

    @property
    def accuracy_percent(self):
        if not self.total_questions:
            return 0
        return round((self.correct_count / self.total_questions) * 100)

    # Dartboard geometry (SVG units, centre at 0,0): hits land inside HIT_RADIUS,
    # misses sit on the outer ring at MISS_RADIUS.
    TARGET_HIT_RADIUS = 50
    TARGET_MISS_RADIUS = 86

    @property
    def target_marks(self):
        """Marker dots for the accuracy dartboard: one per answered question.

        Hits are spread over the inner rings on a golden-angle spiral (so they never
        stack), misses are spaced evenly around the outer ring. Coordinates are
        pre-formatted strings so the locale never turns "1.5" into "1,5" in the SVG.
        """
        total = self.total_questions or 0
        hits = min(self.correct_count or 0, total)
        misses = max(0, total - hits)
        dot = "5" if total <= 20 else "3.5"
        marks = []
        golden = math.pi * (3 - math.sqrt(5))
        for i in range(hits):
            radius = self.TARGET_HIT_RADIUS * math.sqrt((i + 0.5) / hits)
            angle = i * golden - math.pi / 2
            marks.append(self._mark(radius, angle, dot, True))
        for i in range(misses):
            angle = (2 * math.pi * i / misses) - math.pi / 4
            marks.append(self._mark(self.TARGET_MISS_RADIUS, angle, dot, False))
        return marks

    @staticmethod
    def _mark(radius, angle, dot, hit):
        return {"x": f"{radius * math.cos(angle):.1f}", "y": f"{radius * math.sin(angle):.1f}", "r": dot, "hit": hit}

    def __str__(self):
        return f"{self.nickname} — {self.quiz.title} ({self.score})"
