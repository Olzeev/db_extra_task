from django import forms
from django.utils import timezone
from .models_mssql import CareerPosition, Employee, Field, WorkSchedule


class HireEmployeeForm(forms.Form):
    employee_name = forms.CharField(label='ФИО', max_length=100)
    birth_dt = forms.DateField(label='Дата рождения', widget=forms.DateInput(attrs={'type': 'date'}))
    gender = forms.ChoiceField(label='Пол', choices=[('', 'Выберите пол'), ('M', 'М'), ('F', 'Ж')])
    phone = forms.CharField(label='Телефон', max_length=20, widget=forms.TextInput(attrs={'type': 'tel'}))
    email = forms.EmailField(label='Электронная почта', max_length=100, required=False)
    position = forms.ModelChoiceField(label='Должность', queryset=CareerPosition.objects.none(), empty_label='Выберите должность')
    field = forms.ModelChoiceField(label='Месторождение', queryset=Field.objects.none(), empty_label='Выберите месторождение')
    schedule = forms.ModelChoiceField(label='График работы', queryset=WorkSchedule.objects.none(), empty_label='Выберите график')
    assumption_dt = forms.DateField(label='Дата начала работы', widget=forms.DateInput(attrs={'type': 'date'}))
    expiration_dt = forms.DateField(label='Дата окончания работы', widget=forms.DateInput(attrs={'type': 'date'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['position'].queryset = CareerPosition.objects.using('mssql').all()
        self.fields['position'].label_from_instance = lambda obj: obj.position_name
        self.fields['field'].queryset = Field.objects.using('mssql').all()
        self.fields['field'].label_from_instance = lambda obj: obj.field_name
        schedule_field = self.fields['schedule']
        schedule_field.queryset = WorkSchedule.objects.using('mssql').order_by('schedule_type')
        schedule_field.label_from_instance = lambda schedule: (
            f'{schedule.schedule_type} ({schedule.work_day_start_time:%H:%M}–'
            f'{schedule.work_day_end_time:%H:%M})'
        )
        for field in self.fields.values():
            field.widget.attrs['class'] = 'hire-form-input'

    def clean_birth_dt(self):
        value = self.cleaned_data['birth_dt']
        if value >= timezone.localdate():
            raise forms.ValidationError('Дата рождения должна быть раньше сегодняшнего дня.')
        return value

    def clean_phone(self):
        value = self.cleaned_data['phone']
        if Employee.objects.using('mssql').filter(phone=value).exists():
            raise forms.ValidationError('Этот телефон уже используется.')
        return value

    def clean_email(self):
        value = self.cleaned_data['email']
        if value and Employee.objects.using('mssql').filter(email=value).exists():
            raise forms.ValidationError('Этот email уже используется.')
        return value

    def clean(self):
        data = super().clean()
        start, end = data.get('assumption_dt'), data.get('expiration_dt')
        if start and end and end <= start:
            self.add_error('expiration_dt', 'Дата окончания должна быть позже даты начала.')
        return data
