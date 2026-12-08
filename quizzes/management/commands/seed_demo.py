import os

from django.conf import settings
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
    {
        "title": 'Тайны психотипов MBTI',
        "description": 'Буквы E/I, S/N, T/F, J/P и знаменитые 16 типов личности: насколько хорошо вы знаете MBTI?',
        "category": 'general',
        "tags": ['mbti', 'психология', 'типы личности'],
        "plays_count": 42,
        "questions": [
            {
                "text": 'Что означает первая буква E/I в типологии MBTI?',
                "time_limit": 20,
                "points": 1000,
                "choices": [('Экстраверсия / Интроверсия (источник энергии)', True), ('Эмоциональность / Интеллект', False), ('Эмпатия / Импульсивность', False), ('Энергия / Идея', False)],
            },
            {
                "text": 'Какой психотип в MBTI называют «Архитектор» (стратегический склад ума и склонность к планированию)?',
                "time_limit": 20,
                "points": 1000,
                "choices": [('INTJ', True), ('ENFP', False), ('ISFJ', False), ('ESTP', False)],
            },
            {
                "text": 'За что отвечает пара букв T / F (Thinking / Feeling) в модели MBTI?',
                "time_limit": 20,
                "points": 1000,
                "choices": [('За способ принятия решений: логика или ценности', True), ('За скорость реакции в стрессе', False), ('За отношение к порядку и дедлайнам', False), ('За уровень общительности', False)],
            },
            {
                "text": 'Какой тип (J — Judging) предпочитает чёткий план, структуру и завершённость задач?',
                "time_limit": 20,
                "points": 1000,
                "choices": [('Рационал / Планировщик (J)', True), ('Спонтанный исследователь (P)', False), ('Интуитивный наблюдатель (N)', False), ('Сенсорик (S)', False)],
            },
            {
                "text": 'Сколько всего комбинаций психотипов существует в классической системе MBTI?',
                "time_limit": 20,
                "points": 1000,
                "choices": [('16', True), ('8', False), ('12', False), ('24', False)],
            },
        ],
    },
    {
        "title": 'Хардкорный Linux: процессы, права и сеть',
        "description": 'SUID, сигналы, зомби-процессы, umask, inode, /proc, strace и systemd — для тех, кто живёт в терминале.',
        "category": 'cybersecurity',
        "tags": ['linux', 'bash', 'sysadmin', 'devops'],
        "plays_count": 37,
        "questions": [
            {
                "text": 'Что делает специальный бит доступа в команде `chmod 4755 script` (SUID)?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('Запускает файл с правами владельца файла', True), ('Запрещает удаление файла всем кроме root', False), ('Открывает запись в файл для любой группы', False), ('Включает шифрование файла при чтении', False)],
            },
            {
                "text": 'Какая разница между сигналами `SIGTERM (15)` и `SIGKILL (9)` при завершении процесса?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('SIGTERM можно перехватить для корректного завершения, а SIGKILL убивает процесс немедленно на уровне ядра', True), ('SIGKILL отправляется только дочерним процессам', False), ('SIGTERM перезагружает службу, а SIGKILL ставит на паузу', False), ('Между ними нет разницы в Linux', False)],
            },
            {
                "text": 'Что такое процесс-зомби (состояние Z в `ps` / `top`)?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('Завершившийся процесс, чей код возврата ещё не прочитал родительский процесс через wait()', True), ('Зависший процесс, бесконечно потребляющий 100% CPU', False), ('Скрытый фоновый демон без терминала', False), ('Процесс с утечкой памяти в swap', False)],
            },
            {
                "text": 'При значении `umask 027` какие права по умолчанию получит новый созданный обычный файл?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('640 (rw-r-----)', True), ('750 (rwxr-x---)', False), ('644 (rw-r--r--)', False), ('775 (rwxrwxr-x)', False)],
            },
            {
                "text": 'Почему в Linux нельзя создать жёсткую ссылку (hard link) на файл, находящийся на другом разделе диска?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('Hard link ссылается на номер inode, который уникален только в пределах одной файловой системы', True), ('Ядро запрещает это из-за ограничений SELinux', False), ('На разных разделах разные права root', False), ('Жёсткие ссылки работают только для каталогов', False)],
            },
            {
                "text": 'Какая команда показывает, какой именно процесс сейчас удерживает открытым файл или сетевой порт?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('lsof', True), ('df -h', False), ('lsblk', False), ('uname -a', False)],
            },
            {
                "text": 'Какая виртуальная файловая система в Linux предоставляет информацию о процессах и параметрах ядра прямо в оперативной памяти?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('/proc', True), ('/var', False), ('/opt', False), ('/etc', False)],
            },
            {
                "text": 'Что произойдёт, если на диске закончились свободные inode, хотя гигабайты свободного места ещё есть?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('Невозможно будет создать ни одного нового файла или каталога', True), ('Система автоматически удалит старые логи', False), ('Файлы перестанут читаться, но будут создаваться', False), ('Linux сам увеличит число inode без перезагрузки', False)],
            },
            {
                "text": 'Какой инструмент позволяет перехватывать и просматривать системные вызовы (syscalls), которые программа делает к ядру Linux?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('strace', True), ('journalctl', False), ('chmod', False), ('crontab', False)],
            },
            {
                "text": 'Какой командой в systemd можно включить автозапуск сервиса при старте системы и сразу запустить его сейчас?',
                "time_limit": 25,
                "points": 1000,
                "choices": [('systemctl enable --now <service>', True), ('systemctl reload <service>', False), ('systemctl mask <service>', False), ('systemctl daemon-reload <service>', False)],
            },
        ],
    },
    {
        "title": 'Страны и их столицы: мировой челлендж',
        "description": '15 столиц со всех континентов — от Бишкека до Рейкьявика. Успеете за 15 секунд?',
        "category": 'general',
        "tags": ['география', 'столицы', 'мир'],
        "plays_count": 54,
        "questions": [
            {
                "text": 'Столица Кыргызстана?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Бишкек', True), ('Ош', False), ('Каракол', False), ('Алматы', False)],
            },
            {
                "text": 'Столица Австралии?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Канберра', True), ('Сидней', False), ('Мельбурн', False), ('Брисбен', False)],
            },
            {
                "text": 'Столица Бразилии?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Бразилиа', True), ('Рио-де-Жанейро', False), ('Сан-Паулу', False), ('Салвадор', False)],
            },
            {
                "text": 'Столица Канады?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Оттава', True), ('Торонто', False), ('Ванкувер', False), ('Монреаль', False)],
            },
            {
                "text": 'Столица Турции?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Анкара', True), ('Стамбул', False), ('Измир', False), ('Анталья', False)],
            },
            {
                "text": 'Столица Швейцарии (де-факто)?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Берн', True), ('Цюрих', False), ('Женева', False), ('Базель', False)],
            },
            {
                "text": 'Столица Новой Зеландии?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Веллингтон', True), ('Окленд', False), ('Крайстчерч', False), ('Гамильтон', False)],
            },
            {
                "text": 'Столица Марокко?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Рабат', True), ('Касабланка', False), ('Марракеш', False), ('Фес', False)],
            },
            {
                "text": 'Столица Казахстана?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Астана', True), ('Алматы', False), ('Шымкент', False), ('Караганда', False)],
            },
            {
                "text": 'Столица Вьетнама?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Ханой', True), ('Хошимин', False), ('Дананг', False), ('Хюэ', False)],
            },
            {
                "text": 'Столица Нигерии?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Абуджа', True), ('Лагос', False), ('Кано', False), ('Ибадан', False)],
            },
            {
                "text": 'Столица Аргентины?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Буэнос-Айрес', True), ('Кордова', False), ('Росарио', False), ('Мендоса', False)],
            },
            {
                "text": 'Столица Южной Кореи?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Сеул', True), ('Пусан', False), ('Инчхон', False), ('Тэгу', False)],
            },
            {
                "text": 'Столица Мьянмы?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Нейпьидо', True), ('Янгон', False), ('Мандалай', False), ('Баган', False)],
            },
            {
                "text": 'Столица Исландии?',
                "time_limit": 15,
                "points": 1000,
                "choices": [('Рейкьявик', True), ('Акюрейри', False), ('Коупавогюр', False), ('Кеблавик', False)],
            },
        ],
    },
]


def _demo_password(default, env_name):
    """Known demo passwords only for local development and tests.

    On a production server (DEBUG off) a public, well-known password for the demo
    superuser would let anyone into the admin. There the password comes from an
    environment variable, and without one the account gets an unusable password.
    """
    if settings.DEBUG or getattr(settings, "TESTING", False):
        return default
    return os.environ.get(env_name) or None


def _set_demo_password(user, default, env_name):
    password = _demo_password(default, env_name)
    if password:
        user.set_password(password)
    else:
        user.set_unusable_password()
    user.save()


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
            _set_demo_password(admin_user, "admin1234", "DEMO_ADMIN_PASSWORD")

        student_user, s_created = User.objects.get_or_create(
            username="student",
            defaults={"email": "student@example.com"},
        )
        if s_created:
            _set_demo_password(student_user, "student1234", "DEMO_STUDENT_PASSWORD")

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
