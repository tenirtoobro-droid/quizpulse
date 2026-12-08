from django.urls import path
from . import views

app_name = "arena"

urlpatterns = [
    path("join/", views.join_room, name="join_room"),
    path("host/<int:quiz_id>/", views.host_quiz, name="host_quiz"),
    path("room/<str:pin>/start/", views.start_room, name="start_room"),
    path("room/<str:pin>/answer/", views.submit_answer, name="submit_answer"),
    path("room/<str:pin>/avatar/", views.update_avatar, name="update_avatar"),
    path("room/<str:pin>/advance/", views.advance_round, name="advance_round"),
    path("room/<str:pin>/status/", views.room_status, name="room_status"),
    path("room/<str:pin>/", views.room_detail, name="room_detail"),
]
