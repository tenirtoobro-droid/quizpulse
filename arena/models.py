import secrets
from django.conf import settings
from django.db import models


def _generate_pin():
    return f"{secrets.randbelow(900000) + 100000}"


class Room(models.Model):
    PHASE_WAITING = "waiting"
    PHASE_QUESTION = "question"
    PHASE_RESULTS = "results"
    PHASE_FINISHED = "finished"
    PHASE_CHOICES = [
        (PHASE_WAITING, "Ожидание"),
        (PHASE_QUESTION, "Вопрос"),
        (PHASE_RESULTS, "Результаты раунда"),
        (PHASE_FINISHED, "Завершена"),
    ]

    pin = models.CharField("PIN комнаты", max_length=8, unique=True, default=_generate_pin)
    host = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="hosted_rooms",
        verbose_name="Ведущий",
        null=True,
        blank=True,
    )
    host_session_key = models.CharField("Ключ сессии ведущего-гостя", max_length=40, blank=True, default="", db_index=True)
    quiz = models.ForeignKey(
        "quizzes.Quiz",
        on_delete=models.CASCADE,
        related_name="arena_rooms",
        verbose_name="Квиз",
    )
    is_active = models.BooleanField("Активна", default=True)
    is_started = models.BooleanField("Запущена", default=False)
    phase = models.CharField("Этап", max_length=16, choices=PHASE_CHOICES, default=PHASE_WAITING)
    current_question_index = models.PositiveIntegerField("Индекс вопроса", default=0)
    question_started_at = models.DateTimeField("Начало вопроса", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Игровая комната"
        verbose_name_plural = "Игровые комнаты"

    def __str__(self):
        return f"PIN {self.pin} — {self.quiz.title}"


# 20 round avatars: nomadic heroes and gear. ``glyph`` is drawn inside a circular badge;
# an empty glyph means the picture is a custom SVG (see .qp-avatar--<key> in style.css).
AVATARS = [
    ("rider", "🏇", "Всадник"),
    ("kalpak", "", "Батыр в ак-калпаке"),
    ("eagle", "🦅", "Беркут"),
    ("irbis", "🐆", "Ирбис"),
    ("yurt", "", "Боз үй (юрта)"),
    ("archer", "🏹", "Лучник"),
    ("swordsman", "⚔️", "Мечник"),
    ("guardian", "🛡️", "Страж со щитом"),
    ("knight", "🤺", "Рыцарь"),
    ("tulpar", "🐎", "Тулпар"),
    ("wolf", "🐺", "Көк бөрү"),
    ("dragon", "🐉", "Дракон"),
    ("prince", "🤴", "Ханзада"),
    ("princess", "👸", "Ханыша"),
    ("sage", "🧙", "Аксакал-мудрец"),
    ("cyber", "🤖", "Кибер-герой"),
    ("scout", "🥷", "Разведчик"),
    ("mountain", "🏔️", "Хан-Тенгри"),
    ("caravan", "🐫", "Караванщик"),
    ("yak", "🦬", "Топоз"),
]
AVATAR_GLYPHS = {key: glyph for key, glyph, _ in AVATARS}
AVATAR_LABELS = {key: label for key, _, label in AVATARS}
DEFAULT_AVATAR = "rider"


class Player(models.Model):
    AVATAR_CHOICES = [(key, label) for key, _, label in AVATARS]

    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="players")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    nickname = models.CharField("Никнейм", max_length=60)
    avatar = models.CharField("Аватар", max_length=24, choices=AVATAR_CHOICES, default=DEFAULT_AVATAR)
    score = models.IntegerField("Очки", default=0)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-score", "joined_at"]
        verbose_name = "Игрок"
        verbose_name_plural = "Игроки"

    def __str__(self):
        return f"{self.nickname} ({self.score})"

    @property
    def avatar_glyph(self):
        return AVATAR_GLYPHS.get(self.avatar, "")

    @property
    def avatar_label(self):
        return AVATAR_LABELS.get(self.avatar, self.avatar)

    def avatar_payload(self):
        return {"avatar": self.avatar, "avatar_glyph": self.avatar_glyph, "avatar_label": self.avatar_label}


class PlayerAnswer(models.Model):
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey("quizzes.Question", on_delete=models.CASCADE, related_name="arena_answers")
    choice = models.ForeignKey(
        "quizzes.Choice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="arena_answers",
    )
    is_correct = models.BooleanField("Правильный", default=False)
    score = models.PositiveIntegerField("Баллы", default=0)
    elapsed_seconds = models.PositiveIntegerField("Время ответа (сек)", default=0)
    answered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["player", "question"], name="unique_player_question_answer"),
        ]
        ordering = ["answered_at"]
        verbose_name = "Ответ игрока"
        verbose_name_plural = "Ответы игроков"
