from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from quizzes.models import Choice, Question, Quiz, Tag

DEMO_QUIZZES = [
    {
        "title": "Основы Python и веб-разработки на Django",
        "description": "Проверка знаний по структурам данных Python, HTTP-методам, ORM и маршрутизации в Django.",
        "category": "programming",
        "tags": ["python", "django", "backend", "web"],
        "plays_count": 48,
        "questions": [
            {
                "text": "Какой HTTP-метод используется в Django по умолчанию для отправки формы изменения данных в БД?",
                "time_limit": 20,
                "points": 1000,
                "choices": [("POST", True), ("GET", False), ("HEAD", False), ("OPTIONS", False)],
            },
            {
                "text": "Какой метод QuerySet возвращает ровно один объект или выбрасывает исключение DoesNotExist?",
                "time_limit": 20,
                "points": 1000,
                "choices": [("filter()", False), ("get()", True), ("first()", False), ("values()", False)],
            },
            {
                "text": "Какой файл отвечает за преобразование URL-адресов в вызовы функций-представлений (views)?",
                "time_limit": 15,
                "points": 1000,
                "choices": [("models.py", False), ("admin.py", False), ("urls.py", True), ("wsgi.py", False)],
            },
        ],
    },
    {
        "title": "Практическая кибербезопасность и сети",
        "description": "Базовые протоколы, порты, защита веб-приложений (OWASP) и модель OSI.",
        "category": "cybersecurity",
        "tags": ["security", "osi", "http", "linux"],
        "plays_count": 35,
        "questions": [
            {
                "text": "На каком порту по умолчанию работает защищённый протокол HTTPS?",
                "time_limit": 15,
                "points": 1000,
                "choices": [("80", False), ("22", False), ("443", True), ("3306", False)],
            },
            {
                "text": "Как называется уязвимость, позволяющая внедрить произвольный SQL-код через пользовательский ввод?",
                "time_limit": 20,
                "points": 1000,
                "choices": [("XSS", False), ("SQL Injection", True), ("DDoS", False), ("ARP Spoofing", False)],
            },
            {
                "text": "На каком уровне модели OSI работает протокол IP?",
                "time_limit": 20,
                "points": 1000,
                "choices": [("Физическом (1)", False), ("Канальном (2)", False), ("Сетевом (3)", True), ("Прикладном (7)", False)],
            },
        ],
    },
    {
        "title": "Реляционные базы данных и SQL",
        "description": "Ключи, нормализация, транзакции ACID и основные операторы выборки.",
        "category": "databases",
        "tags": ["sql", "sqlite", "acid"],
        "plays_count": 29,
        "questions": [
            {
                "text": "Какое свойство транзакции ACID гарантирует, что транзакция выполнится целиком или не выполнится вообще?",
                "time_limit": 20,
                "points": 1000,
                "choices": [("Атомарность (Atomicity)", True), ("Изолированность (Isolation)", False), ("Долговечность (Durability)", False), ("Индексация (Indexing)", False)],
            },
            {
                "text": "Какой оператор SQL используется для фильтрации строк уже после группировки GROUP BY?",
                "time_limit": 20,
                "points": 1000,
                "choices": [("WHERE", False), ("HAVING", True), ("ORDER BY", False), ("DISTINCT", False)],
            },
        ],
    },
    {
        "title": "Алгоритмы и логика программирования",
        "description": "Оценка сложности Big-O, структуры данных и классические алгоритмы поиска.",
        "category": "science",
        "tags": ["алгоритмы", "big-o", "логика"],
        "plays_count": 21,
        "questions": [
            {
                "text": "Какова временная сложность бинарного поиска в отсортированном массиве из N элементов?",
                "time_limit": 20,
                "points": 1000,
                "choices": [("O(N)", False), ("O(log N)", True), ("O(N^2)", False), ("O(1)", False)],
            },
            {
                "text": "Какая структура данных работает по принципу LIFO (последним пришёл — первым вышел)?",
                "time_limit": 15,
                "points": 1000,
                "choices": [("Очередь (Queue)", False), ("Стек (Stack)", True), ("Хэш-таблица", False), ("Граф", False)],
            },
        ],
    },
]


class Command(BaseCommand):
    help = "Заполняет базу демонстрационными пользователями и готовыми квизами (идемпотентно)"

    @transaction.atomic
    def handle(self, *args, **options):
        User = get_user_model()
        admin_user, created = User.objects.get_or_create(
            username="admin",
            defaults={"email": "admin@example.com", "is_staff": True, "is_superuser": True},
        )
        if created:
            admin_user.set_password("admin1234")
            admin_user.save()

        student_user, s_created = User.objects.get_or_create(
            username="student",
            defaults={"email": "student@example.com"},
        )
        if s_created:
            student_user.set_password("student1234")
            student_user.save()

        created_count = 0
        for idx, item in enumerate(DEMO_QUIZZES):
            author = admin_user if idx % 2 == 0 else student_user
            quiz, q_created = Quiz.objects.get_or_create(
                title=item["title"],
                defaults={
                    "description": item["description"],
                    "category": item["category"],
                    "visibility": Quiz.VISIBILITY_PUBLIC,
                    "author": author,
                    "plays_count": item["plays_count"],
                },
            )
            if not q_created:
                continue
            created_count += 1
            for tag_name in item["tags"]:
                tag, _ = Tag.objects.get_or_create(name=tag_name)
                quiz.tags.add(tag)
            for q_idx, q_data in enumerate(item["questions"]):
                question = Question.objects.create(
                    quiz=quiz,
                    text=q_data["text"],
                    time_limit=q_data["time_limit"],
                    points=q_data["points"],
                    order=q_idx,
                )
                for c_idx, (c_text, is_correct) in enumerate(q_data["choices"]):
                    Choice.objects.create(
                        question=question,
                        text=c_text,
                        is_correct=is_correct,
                        color_index=c_idx % 4,
                    )

        self.stdout.write(self.style.SUCCESS(f"Демо-данные готовы (добавлено квизов: {created_count})."))
