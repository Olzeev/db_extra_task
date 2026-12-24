from django import forms

from .models_mssql import CareerPosition


class PositionField(forms.ModelChoiceField):
    def label_from_instance(self, position):
        return position.position_name


class RequirementForm(forms.Form):
    position = PositionField(
        label="Должность",
        queryset=CareerPosition.objects.using("mssql").order_by("position_name"),
        empty_label="Выберите должность",
    )
    start_dt = forms.DateTimeField(label="Начало", widget=forms.DateTimeInput(attrs={"type": "datetime-local"}))
    end_dt = forms.DateTimeField(label="Окончание", widget=forms.DateTimeInput(attrs={"type": "datetime-local"}))

    def clean(self):
        data = super().clean()
        start = data.get("start_dt")
        end = data.get("end_dt")
        if start is not None and end is not None and end <= start:
            self.add_error("end_dt", "Окончание должно быть позже начала.")
        return data
