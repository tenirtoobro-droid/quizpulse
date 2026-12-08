from django.contrib import messages
from django.contrib.auth import login, logout
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from arena.models import Player, Room
from quizzes.models import Attempt, Quiz
from .forms import LoginForm, RegisterForm


def _claim_guest_data(request, user):
    """Transfer everything created as a guest (by session key) to the account.

    Must be called before login(), because login() rotates the session key.
    """
    if not user or not user.is_authenticated:
        return
    player_ids = [
        value
        for key, value in request.session.items()
        if key.startswith("arena_player_") and isinstance(value, int)
    ]
    if player_ids:
        Player.objects.filter(pk__in=player_ids, user__isnull=True).update(user=user)
    session_key = request.session.session_key
    if not session_key:
        return
    Quiz.objects.filter(author__isnull=True, owner_session_key=session_key).update(
        author=user,
        owner_session_key="",
    )
    Attempt.objects.filter(user__isnull=True, session_key=session_key).update(
        user=user,
        session_key="",
    )
    Room.objects.filter(host__isnull=True, host_session_key=session_key).update(
        host=user,
        host_session_key="",
    )


def register_view(request):
    if request.user.is_authenticated:
        return redirect("quizzes:my_quizzes")

    if request.method == "POST":
        form = RegisterForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                user = form.save()
                _claim_guest_data(request, user)
            login(request, user)
            messages.success(request, f"Добро пожаловать в QuizPulse, @{user.username}!")
            return redirect("quizzes:my_quizzes")
    else:
        form = RegisterForm()

    return render(request, "accounts/register.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect("quizzes:my_quizzes")

    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if request.method == "POST":
        form = LoginForm(request=request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            _claim_guest_data(request, user)
            login(request, user)
            messages.success(request, f"С возвращением, @{user.username}!")
            if next_url and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)
            return redirect("quizzes:my_quizzes")
    else:
        form = LoginForm(request=request)

    return render(request, "accounts/login.html", {"form": form, "next": next_url})


@require_POST
def logout_view(request):
    logout(request)
    messages.success(request, "Вы вышли из аккаунта.")
    return redirect("quizzes:discover")
