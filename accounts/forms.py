from django import forms
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError

User = get_user_model()

INVALID_CREDENTIALS_MESSAGE = "Неверный логин или пароль. Проверьте данные и попробуйте снова."
INACTIVE_ACCOUNT_MESSAGE = "Этот аккаунт отключён."


class ErrorSummaryMixin:
    """Collects every validation message (without duplicates) for the top alert banner."""

    def error_summary(self):
        summary = []
        for message in self.non_field_errors():
            if message not in summary:
                summary.append(message)
        for field in self:
            for message in field.errors:
                if message not in summary:
                    summary.append(message)
        return summary


def filter_casefold_equal(queryset, field, value):
    """Case-insensitive equality that also works for Cyrillic on SQLite.

    SQLite's LIKE/UPPER only fold ASCII letters, so ``__iexact`` misses
    "Алиса" vs "алиса". Candidates are narrowed by length in SQL and compared
    with ``str.casefold()`` in Python.
    """
    from django.db.models.functions import Length

    value = value or ""
    matches = list(queryset.filter(**{f"{field}__iexact": value}))
    if matches or value.isascii():
        return matches
    target = value.casefold()
    candidates = queryset.annotate(_qp_len=Length(field)).filter(_qp_len=len(value))
    return [obj for obj in candidates if getattr(obj, field).casefold() == target]


def find_user_by_username(username):
    """Exact match first, then a case-insensitive one (logins are case-insensitive)."""
    username = (username or "").strip()
    if not username:
        return None
    exact = User.objects.filter(username=username).first()
    if exact is not None:
        return exact
    matches = filter_casefold_equal(User.objects.order_by("id"), "username", username)
    return matches[0] if matches else None


class RegisterForm(ErrorSummaryMixin, forms.Form):
    username = forms.CharField(
        label="Имя пользователя (логин)",
        min_length=3,
        max_length=150,
        error_messages={
            "required": "Введите имя пользователя.",
            "min_length": "Имя пользователя должно быть не короче 3 символов.",
            "max_length": "Имя пользователя слишком длинное (максимум 150 символов).",
        },
        widget=forms.TextInput(
            attrs={
                "placeholder": "Например: alex_pro",
                "class": "qp-input",
                "autocomplete": "username",
            }
        ),
    )
    email = forms.EmailField(
        label="Email (необязательно)",
        required=False,
        error_messages={
            "invalid": "Введите корректный email, например: name@mail.com.",
        },
        widget=forms.EmailInput(
            attrs={
                "placeholder": "you@example.com",
                "class": "qp-input",
                "autocomplete": "email",
            }
        ),
    )
    password1 = forms.CharField(
        label="Пароль",
        error_messages={"required": "Придумайте пароль."},
        widget=forms.PasswordInput(
            attrs={
                "placeholder": "Минимум 4 символа",
                "class": "qp-input",
                "autocomplete": "new-password",
            }
        ),
    )
    password2 = forms.CharField(
        label="Повторите пароль",
        error_messages={"required": "Повторите пароль для проверки."},
        widget=forms.PasswordInput(
            attrs={
                "placeholder": "Повторите пароль",
                "class": "qp-input",
                "autocomplete": "new-password",
            }
        ),
    )

    def clean_username(self):
        username = (self.cleaned_data.get("username") or "").strip()
        if not username:
            raise forms.ValidationError("Введите имя пользователя.")
        if any(ch.isspace() for ch in username):
            raise forms.ValidationError("Имя пользователя не должно содержать пробелы.")
        try:
            UnicodeUsernameValidator()(username)
        except ValidationError:
            raise forms.ValidationError(
                "Имя пользователя может содержать только буквы, цифры и символы @ . + - _"
            )
        if filter_casefold_equal(User.objects.all(), "username", username):
            raise forms.ValidationError("Пользователь с таким именем уже зарегистрирован.")
        return username

    def clean_email(self):
        return (self.cleaned_data.get("email") or "").strip().lower()

    def clean_password1(self):
        password1 = self.cleaned_data.get("password1") or ""
        try:
            validate_password(password1)
        except ValidationError as exc:
            raise forms.ValidationError(exc.messages)
        return password1

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get("password1")
        p2 = cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Пароли не совпадают.")
        return cleaned

    def save(self):
        return User.objects.create_user(
            username=self.cleaned_data["username"],
            email=self.cleaned_data.get("email", ""),
            password=self.cleaned_data["password1"],
        )


class LoginForm(ErrorSummaryMixin, forms.Form):
    username = forms.CharField(
        label="Имя пользователя",
        error_messages={"required": "Введите имя пользователя."},
        widget=forms.TextInput(
            attrs={
                "placeholder": "Ваш логин",
                "class": "qp-input",
                "autocomplete": "username",
            }
        ),
    )
    password = forms.CharField(
        label="Пароль",
        error_messages={"required": "Введите пароль."},
        widget=forms.PasswordInput(
            attrs={
                "placeholder": "Ваш пароль",
                "class": "qp-input",
                "autocomplete": "current-password",
            }
        ),
    )

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user_cache = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        username = (cleaned.get("username") or "").strip()
        password = cleaned.get("password") or ""
        if username and password:
            matched_user = find_user_by_username(username)
            actual_username = matched_user.username if matched_user else username
            self.user_cache = authenticate(self.request, username=actual_username, password=password)
            if self.user_cache is None:
                if matched_user is not None and not matched_user.is_active and matched_user.check_password(password):
                    self.add_error("username", INACTIVE_ACCOUNT_MESSAGE)
                else:
                    # Shown in the top banner and under the password field.
                    self.add_error(None, INVALID_CREDENTIALS_MESSAGE)
                    self.add_error("password", INVALID_CREDENTIALS_MESSAGE)
        return cleaned

    def get_user(self):
        return self.user_cache
