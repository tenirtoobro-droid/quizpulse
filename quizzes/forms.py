from django import forms
from .models import Quiz


class QuizForm(forms.ModelForm):
    tags_input = forms.CharField(
        label="Теги (через запятую)",
        required=False,
        widget=forms.TextInput(
            attrs={
                "placeholder": "например: python, история, игры",
                "class": "qp-input",
            }
        ),
    )

    class Meta:
        model = Quiz
        fields = ["title", "description", "cover_image_url", "category", "visibility"]
        error_messages = {
            "title": {
                "required": "Введите название квиза.",
                "max_length": "Название слишком длинное (максимум 160 символов).",
            },
            "cover_image_url": {
                "invalid": "Укажите корректную ссылку, начинающуюся с http:// или https://.",
            },
        }
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "placeholder": "Например: Знатоки IT и Python",
                    "class": "qp-input qp-input-lg",
                }
            ),
            "description": forms.Textarea(
                attrs={
                    "rows": 2,
                    "placeholder": "О чём этот квиз?",
                    "class": "qp-textarea",
                }
            ),
            "cover_image_url": forms.URLInput(
                attrs={
                    "placeholder": "https://example.com/cover.jpg (необязательно)",
                    "class": "qp-input",
                }
            ),
            "category": forms.Select(attrs={"class": "qp-select"}),
            "visibility": forms.Select(attrs={"class": "qp-select"}),
        }
