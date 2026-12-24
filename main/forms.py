from django import forms

from app.formats.en.formats import DATETIME_INPUT_FORMAT

from .models_mssql import CareerPosition, Field


DATETIME_INPUT = forms.DateTimeInput(
    format=DATETIME_INPUT_FORMAT,
    attrs={
        "placeholder": "дд.мм.гггг чч:мм",
        "maxlength": 16,
        "pattern": r"[0-9]{2}\.[0-9]{2}\.[0-9]{4} ([01][0-9]|2[0-3]):[0-5][0-9]",
    },
)
DATETIME_INPUT_ERROR = "Введите дату и время в формате дд.мм.гггг чч:мм, например 24.12.2026 17:30."


class PositionField(forms.ModelChoiceField):
    def label_from_instance(self, position):
        return position.position_name


class FieldChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, field):
        return field.field_name


class RequirementForm(forms.Form):
    position = PositionField(
        label="Должность",
        queryset=CareerPosition.objects.using("mssql").order_by("position_name"),
        empty_label="Выберите должность",
    )
    start_dt = forms.DateTimeField(
        label="Начало", widget=DATETIME_INPUT, input_formats=[DATETIME_INPUT_FORMAT],
        error_messages={"invalid": DATETIME_INPUT_ERROR},
    )
    end_dt = forms.DateTimeField(
        label="Окончание", widget=DATETIME_INPUT, input_formats=[DATETIME_INPUT_FORMAT],
        error_messages={"invalid": DATETIME_INPUT_ERROR},
    )

    def clean(self):
        data = super().clean()
        start = data.get("start_dt")
        end = data.get("end_dt")
        if start is not None and end is not None and end <= start:
            self.add_error("end_dt", "Окончание должно быть позже начала.")
        return data


class StaffingPlanForm(forms.Form):
    field = FieldChoiceField(
        label="Месторождение",
        queryset=Field.objects.using("mssql").order_by("field_name"),
        empty_label="Выберите месторождение",
    )
    position = PositionField(
        label="Должность",
        queryset=CareerPosition.objects.using("mssql").order_by("position_name"),
        empty_label="Выберите должность",
    )
    target_count = forms.IntegerField(label="Нужно по плану", min_value=0, max_value=2147483647)
