from django import forms

from .models_mssql import CareerPosition, Field


class PositionField(forms.ModelChoiceField):
    def label_from_instance(self, position):
        return position.position_name


class FieldChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, field):
        return field.field_name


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
