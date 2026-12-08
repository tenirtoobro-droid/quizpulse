from django.urls import path
from . import views

app_name = "quizzes"

urlpatterns = [
    path("", views.discover, name="discover"),
    path("my/", views.my_quizzes, name="my_quizzes"),
    path("create/", views.quiz_create, name="quiz_create"),
    path("<int:pk>/preview/", views.quiz_preview, name="quiz_preview"),
    path("<int:pk>/flashcards/", views.quiz_flashcards, name="quiz_flashcards"),
    path("<int:pk>/edit/", views.quiz_edit, name="quiz_edit"),
    path("<int:pk>/delete/", views.quiz_delete, name="quiz_delete"),
    path("<int:pk>/publish/", views.quiz_toggle_publish, name="quiz_toggle_publish"),
    path("<int:pk>/clone/", views.quiz_clone, name="quiz_clone"),
    path("<int:pk>/play/", views.quiz_play, name="quiz_play"),
]
