from datetime import date, datetime, time, timedelta

from django import forms
from django.db.models import Q
from django.utils import timezone
from .models_mssql import CareerPosition, Employee, Employment, Field, WorkSchedule


class DayFirstDateField(forms.DateField):
    widget = forms.DateInput(attrs={'placeholder': 'дд/мм/гггг', 'maxlength': 10})
    default_error_messages = {'invalid': 'Введите дату в формате дд/мм/гггг.'}


class EmployeeAssignmentForm(forms.Form):
    employment = forms.ModelChoiceField(
        label='Сотрудник',
        queryset=Employment.objects.none(),
        empty_label='Выберите сотрудника',
        widget=forms.Select(attrs={'size': 5}),
    )
    def __init__(self, *args, field, existing_employment_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        available = Q(assumption_dt__lte=today, expiration_dt__gte=today)
        if existing_employment_id is not None:
            available |= Q(pk=existing_employment_id)
        employee_field = self.fields['employment']
        employee_field.queryset = (
            Employment.objects.using('mssql')
            .filter(available, field=field)
            .select_related('employee', 'position')
            .order_by('employee__employee_name', 'position__position_name', '-assumption_dt')
        )
        employee_field.label_from_instance = lambda job: (
            f'{job.employee.employee_name} — {job.position.position_name} '
            f'({job.assumption_dt:%d/%m/%Y}–{job.expiration_dt:%d/%m/%Y})'
        )
        for form_field in self.fields.values():
            form_field.widget.attrs['class'] = 'hire-form-input'


class AssignShiftForm(EmployeeAssignmentForm):
    shift_date = DayFirstDateField(label='Дата смены')
    start_time = forms.TimeField(label='Начало', widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time'}))
    end_time = forms.TimeField(label='Окончание', widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time'}))

    def clean(self):
        data = super().clean()
        shift_date = data.get('shift_date')
        start_time = data.get('start_time')
        end_time = data.get('end_time')
        if shift_date is None or start_time is None or end_time is None:
            return data
        if end_time == start_time:
            self.add_error('end_time', 'Время окончания должно отличаться от времени начала.')
            return data
        if end_time < start_time and shift_date == date.max:
            self.add_error('shift_date', 'Ночная смена должна заканчиваться в допустимую дату.')
            return data

        end_date = shift_date + timedelta(days=1) if end_time < start_time else shift_date
        data['shift_start'] = timezone.make_aware(datetime.combine(shift_date, start_time))
        data['shift_end'] = timezone.make_aware(datetime.combine(end_date, end_time))
        return data


class AssignAbsenceForm(EmployeeAssignmentForm):
    absence_type = forms.CharField(label='Причина отсутствия', max_length=50)
    start_date = DayFirstDateField(label='Первый день отсутствия')
    end_date = DayFirstDateField(label='Последний день отсутствия')
    is_paid = forms.BooleanField(label='Оплачиваемое отсутствие', required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['is_paid'].widget.attrs.pop('class', None)

    def clean(self):
        data = super().clean()
        start = data.get('start_date')
        end = data.get('end_date')
        if start is None or end is None:
            return data
        if end < start or end == date.max:
            self.add_error('end_date', 'Укажите последний день отсутствия не раньше первого.')
            return data
        data['absence_start'] = timezone.make_aware(datetime.combine(start, time.min))
        data['absence_end'] = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min))
        return data


class DismissEmployeeForm(forms.Form):
    dismissal_date = DayFirstDateField(label='Дата увольнения')

    def __init__(self, *args, employment, **kwargs):
        super().__init__(*args, **kwargs)
        self.employment = employment
        self.fields['dismissal_date'].widget.attrs['class'] = 'hire-form-input'

    def clean_dismissal_date(self):
        date = self.cleaned_data['dismissal_date']
        if date <= self.employment.assumption_dt:
            raise forms.ValidationError('Дата увольнения должна быть позже даты начала работы.')
        if date > self.employment.expiration_dt:
            raise forms.ValidationError('Дата увольнения не может быть позже текущей даты окончания работы.')
        return date


class EmploymentForm(forms.Form):
    position = forms.ModelChoiceField(label='Должность', queryset=CareerPosition.objects.none(), empty_label='Выберите должность')
    field = forms.ModelChoiceField(label='Месторождение', queryset=Field.objects.none(), empty_label='Выберите месторождение')
    schedule = forms.ModelChoiceField(label='График работы', queryset=WorkSchedule.objects.none(), empty_label='Выберите график')
    assumption_dt = DayFirstDateField(label='Дата начала работы')
    expiration_dt = DayFirstDateField(label='Дата окончания работы')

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

    def clean(self):
        data = super().clean()
        start, end = data.get('assumption_dt'), data.get('expiration_dt')
        if start and end and end <= start:
            self.add_error('expiration_dt', 'Дата окончания должна быть позже даты начала.')
        return data


class EmployeeForm(forms.Form):
    employee_name = forms.CharField(label='ФИО', max_length=100)
    birth_dt = DayFirstDateField(label='Дата рождения')
    gender = forms.ChoiceField(label='Пол', choices=[('', 'Выберите пол'), ('M', 'М'), ('F', 'Ж')])
    phone = forms.CharField(label='Телефон', max_length=20, widget=forms.TextInput(attrs={'type': 'tel'}))
    email = forms.EmailField(label='Электронная почта', max_length=100, required=False)

    def __init__(self, *args, employee=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.employee = employee
        self.duplicate_employees = {}
        for field in self.fields.values():
            field.widget.attrs['class'] = 'hire-form-input'

    def clean_birth_dt(self):
        value = self.cleaned_data['birth_dt']
        if value >= timezone.localdate():
            raise forms.ValidationError('Дата рождения должна быть раньше сегодняшнего дня.')
        return value

    def clean(self):
        data = super().clean()
        self.check_duplicate_contacts(data)
        return data

    def check_duplicate_contacts(self, data):
        employees = Employee.objects.using('mssql')
        if self.employee is not None:
            employees = employees.exclude(pk=self.employee.pk)
        for field, lookup, message in (
            ('phone', 'phone', 'Этот номер телефона уже указан у сотрудника.'),
            ('email', 'email__iexact', 'Эта почта уже указана у сотрудника.'),
        ):
            value = data.get(field)
            if value:
                employee = employees.filter(**{lookup: value}).first()
                if employee:
                    self.duplicate_employees[employee.pk] = employee
                    self.add_error(field, message)


class HireEmployeeForm(EmployeeForm, EmploymentForm):
    field_order = list(EmployeeForm.base_fields)


class TransferEmployeeForm(EmploymentForm):
    def __init__(self, *args, current_employment, **kwargs):
        super().__init__(*args, **kwargs)
        self.current_employment = current_employment

    def clean(self):
        data = super().clean()
        current = self.current_employment
        position = data.get('position')
        field = data.get('field')
        start, end = data.get('assumption_dt'), data.get('expiration_dt')
        if not (position and field and start):
            return data

        if start <= current.expiration_dt and (
            current.position_id == position.pk and current.field_id == field.pk
        ):
            self.add_error('assumption_dt', 'На той же должности и месторождении новая работа должна начаться после окончания текущей.')
        elif start <= current.expiration_dt and (start - current.assumption_dt).days < 2:
            self.add_error('assumption_dt', 'Дата слишком ранняя: у текущей работы дата окончания должна быть позже даты начала.')
        elif end and Employment.objects.using('mssql').filter(
            employee_id=current.employee_id,
            position=position,
            field=field,
            assumption_dt__lte=end,
            expiration_dt__gte=start,
        ).exclude(pk=current.pk).exists():
            self.add_error('assumption_dt', 'На этой должности и месторождении уже есть трудоустройство на пересекающийся период.')
        return data
