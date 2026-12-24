from datetime import date, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Prefetch, Q
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from app.formats.en.formats import DATE_INPUT_FORMAT, TIME_INPUT_FORMAT

from .forms import RequirementForm, StaffingPlanForm
from .models_mssql import (
    Absence, CareerPosition, Employee, EmployeesRequirement,
    Employment, Field, ScheduleEmployment, StaffingPlan, WorkSchedule, WorkShift,
)
from .shift_calendar import field_calendar


def _calendar_url(field_id, day):
    return reverse("admin_main", kwargs={"field_id": field_id}, query={"day": day.isoformat()})


def _lock_assignment_employee(employee_id, previous_assignment):
    ids = {employee_id}
    if previous_assignment is not None:
        ids.add(previous_assignment.employee_id)

    employees = list(
        Employee.objects.using("mssql").select_for_update().filter(pk__in=ids).order_by("pk")
    )
    return next((employee for employee in employees if employee.pk == employee_id), None)


def _available_employments(field, existing_employment_ids=()):
    today = timezone.localdate()
    jobs = Employment.objects.using("mssql").filter(field=field)
    available = jobs.covering(today)
    if existing_employment_ids:
        available = available | jobs.filter(pk__in=existing_employment_ids)
    return list(
        available.select_related("employee", "position")
        .order_by("employee__employee_name", "position__position_name", "-assumption_dt")
    )


def _read_date(values, name, errors):
    try:
        return datetime.strptime(values[name].strip(), DATE_INPUT_FORMAT).date()
    except ValueError:
        errors[name] = "Введите дату в формате дд.мм.гггг."


def _assignment_time(values, name, errors):
    try:
        return datetime.strptime(values[name].strip(), TIME_INPUT_FORMAT).time()
    except ValueError:
        errors[name] = "Укажите время в 24-часовом формате, например 17:30."


def _selected_employment(jobs, value, errors):
    employment = next((job for job in jobs if str(job.pk) == value), None)
    if employment is None:
        errors["employment"] = "Выберите сотрудника из списка."
    return employment


def _employee_values(employee=None):
    return {
        "employee_name": employee.employee_name if employee else "",
        "birth_dt": employee.birth_dt.strftime(DATE_INPUT_FORMAT) if employee else "",
        "gender": employee.gender if employee else "",
        "phone": employee.phone if employee else "",
        "email": (employee.email or "") if employee else "",
    }


def _read_employee(values, errors):
    data = {name: values[name].strip() for name in _employee_values()}
    if not data["employee_name"] or len(data["employee_name"]) > 100:
        errors["employee_name"] = "Введите ФИО длиной до 100 символов."
    data["birth_dt"] = _read_date(values, "birth_dt", errors)
    if data["birth_dt"] is not None and data["birth_dt"] >= timezone.localdate():
        errors["birth_dt"] = "Дата рождения должна быть раньше сегодняшнего дня."
    if data["gender"] not in ("M", "F"):
        errors["gender"] = "Выберите пол."
    if not data["phone"] or len(data["phone"]) > 20:
        errors["phone"] = "Введите телефон длиной до 20 символов."
    if data["email"]:
        try:
            validate_email(data["email"])
        except ValidationError:
            errors["email"] = "Введите корректную электронную почту."
        if len(data["email"]) > 100:
            errors["email"] = "Электронная почта должна быть не длиннее 100 символов."
    else:
        data["email"] = None
    return data


def _duplicate_contacts(data, errors, employee_id=None):
    employees = Employee.objects.using("mssql")
    if employee_id is not None:
        employees = employees.exclude(pk=employee_id)
    duplicates = {}
    for name, lookup, message in (
        ("phone", "phone", "Этот номер телефона уже указан у сотрудника."),
        ("email", "email__iexact", "Эта почта уже указана у сотрудника."),
    ):
        if data[name] and name not in errors:
            employee = employees.filter(**{lookup: data[name]}).first()
            if employee is not None:
                errors[name] = message
                duplicates[employee.pk] = employee
    return list(duplicates.values())


def _employment_options():
    return {
        "position": list(CareerPosition.objects.using("mssql").all()),
        "field": list(Field.objects.using("mssql").all()),
        "schedule": list(WorkSchedule.objects.using("mssql").order_by("schedule_type")),
    }


def _employment_values(field_id=None, position_id=None, schedule_id=None):
    return {
        "field": str(field_id) if field_id is not None else "",
        "position": str(position_id) if position_id is not None else "",
        "schedule": str(schedule_id) if schedule_id is not None else "",
        "assumption_dt": "",
        "expiration_dt": "",
        "indefinite": False,
    }


def _read_employment(values, options, errors):
    data = {}
    for name, message in (
        ("position", "Выберите должность."),
        ("field", "Выберите месторождение."),
        ("schedule", "Выберите график работы."),
    ):
        selected = next((option for option in options[name] if str(option.pk) == values[name]), None)
        if selected is None:
            errors[name] = message
        data[name] = selected
    start = _read_date(values, "assumption_dt", errors)
    end = None if values["indefinite"] else _read_date(values, "expiration_dt", errors)
    if start is not None and end is not None and end <= start:
        errors["expiration_dt"] = "Дата окончания должна быть позже даты начала."
    data["assumption_dt"] = start
    data["expiration_dt"] = end
    return data


def _create_employment(employee, data):
    employment = Employment.objects.using("mssql").create(
        employee=employee, field=data["field"], position=data["position"],
        assumption_dt=data["assumption_dt"], expiration_dt=data["expiration_dt"],
        contract_type=data["contract_type"],
    )
    ScheduleEmployment.objects.using("mssql").create(
        employment=employment, schedule=data["schedule"],
        start_dt=data["assumption_dt"], end_dt=data["expiration_dt"],
    )


def index(request):
    return render(request, "admin_user/index.html", {
        "fields": Field.objects.using("mssql").all(),
    })


def admin_main(request, field_id):
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id)
    calendar = field_calendar(
        field, request.GET.get("day", ""),
        search=request.GET.get("q", "").strip()[:100],
        kind=request.GET.get("kind", ""),
        position_id=request.GET.get("position", ""),
    )
    context = {"field": field}
    context.update(calendar)
    return render(request, "admin_user/main.html", context)


@require_http_methods(["GET", "POST"])
def admin_requirements(request, field_id):
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id)
    requirements = EmployeesRequirement.objects.using("mssql").filter(field=field)
    form = RequirementForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        requirements.create(field=field, **form.cleaned_data)
        return redirect("admin_requirements", field_id=field_id)

    show_all = request.GET.get("scope") == "all"
    assigned = WorkShift.objects.using("mssql").filter(requirement_id=OuterRef("pk"))
    requirements = requirements.select_related("position").annotate(assigned=Exists(assigned))
    if not show_all:
        requirements = requirements.filter(assigned=False)
    return render(request, "admin_user/requirements.html", {
        "field": field,
        "form": form,
        "show_all": show_all,
        "requirements": requirements.order_by("-start_dt", "-pk"),
    })


@require_http_methods(["GET", "POST"])
def admin_staffing_plan(request):
    plans = StaffingPlan.objects.using("mssql")
    form = StaffingPlanForm(
        request.POST if request.method == "POST" else None,
        initial={"field": request.GET.get("field_id"), "position": request.GET.get("position_id")},
    )
    if request.method == "POST" and form.is_valid():
        plans.update_or_create(
            field=form.cleaned_data["field"], position=form.cleaned_data["position"],
            defaults={"target_count": form.cleaned_data["target_count"]},
        )
        return redirect("admin_staffing_plan")

    counts = Employment.objects.using("mssql").covering(timezone.localdate()).values(
        "field_id", "position_id",
    ).annotate(total=Count("employee_id", distinct=True))
    headcounts = {(row["field_id"], row["position_id"]): row["total"] for row in counts}
    plans = list(plans.select_related("field", "position").order_by("field__field_name", "position__position_name"))
    for plan in plans:
        plan.current_count = headcounts.get((plan.field_id, plan.position_id), 0)
        plan.vacancies = max(0, plan.target_count - plan.current_count)
    return render(request, "admin_user/staffing_plan.html", {"form": form, "plans": plans})


@require_http_methods(["GET", "POST"])
def admin_assign_shift(request, field_id, shift_id=None, requirement_id=None):
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id)
    shifts = WorkShift.objects.using("mssql")
    field_shifts = shifts.for_field(field_id)
    requirements = EmployeesRequirement.objects.using("mssql").filter(field=field)
    shift = None
    requirement = None
    if shift_id is not None:
        shift = get_object_or_404(
            field_shifts.select_related("employee", "requirement__position"), pk=shift_id,
        )
        requirement = shift.requirement
    elif requirement_id is not None:
        requirement = get_object_or_404(requirements.select_related("position"), pk=requirement_id)

    today = timezone.localdate()
    values = {
        "employment": "", "shift_date": today.strftime(DATE_INPUT_FORMAT),
        "start_time": "", "end_time": "",
    }
    if shift is not None or requirement is not None:
        start = timezone.localtime(shift.shift_start_dt if shift else requirement.start_dt)
        end = timezone.localtime(shift.shift_end_dt if shift else requirement.end_dt)
        values.update(
            shift_date=start.strftime(DATE_INPUT_FORMAT),
            start_time=start.strftime(TIME_INPUT_FORMAT),
            end_time=end.strftime(TIME_INPUT_FORMAT),
        )

    jobs = Employment.objects.using("mssql").filter(field=field)
    if requirement is not None:
        first_day = timezone.localdate(requirement.start_dt)
        last_day = timezone.localdate(requirement.end_dt - timedelta(microseconds=1))
        jobs = jobs.overlapping(first_day, last_day).filter(position_id=requirement.position_id)
    else:
        jobs = jobs.overlapping(min(today, shift.shift_dt) if shift else today, None)
    jobs = list(jobs.select_related("employee", "position").order_by("employee__employee_name", "pk"))
    if shift is not None:
        position_id = requirement.position_id if requirement is not None else shift.position_id
        matches = [
            job for job in jobs if job.employee_id == shift.employee_id
            and job.position_id == position_id
            and job.is_active_on(start.date()) and job.is_active_on((end - timedelta(microseconds=1)).date())
        ]
        if len(matches) == 1:
            values["employment"] = str(matches[0].pk)

    errors = {}
    if request.method == "POST":
        values = {name: request.POST.get(name, "") for name in values}
        employment = _selected_employment(jobs, values["employment"], errors)
        shift_date = _read_date(values, "shift_date", errors)
        start_time = _assignment_time(values, "start_time", errors)
        end_time = _assignment_time(values, "end_time", errors)
        if start_time is not None and end_time is not None:
            if end_time == start_time:
                errors["end_time"] = "Время окончания должно отличаться от времени начала."
            elif end_time < start_time and shift_date == date.max:
                errors["shift_date"] = "Ночная смена должна заканчиваться в допустимую дату."

    if request.method == "POST" and not errors:
        end_date = shift_date + timedelta(days=1) if end_time < start_time else shift_date
        start = timezone.make_aware(datetime.combine(shift_date, start_time))
        end = timezone.make_aware(datetime.combine(end_date, end_time))
        last_day = (end - timedelta(microseconds=1)).date()
        with transaction.atomic(using="mssql"):
            employee = _lock_assignment_employee(employment.employee_id, shift)
            if requirement is not None:
                requirement = get_object_or_404(requirements.select_for_update(), pk=requirement.pk)
            position_id = requirement.position_id if requirement is not None else employment.position_id
            saved_shift = (
                get_object_or_404(field_shifts.select_for_update(), pk=shift.pk)
                if shift is not None else None
            )
            if saved_shift is not None and (
                saved_shift.employee_id != shift.employee_id
                or saved_shift.requirement_id != shift.requirement_id
                or saved_shift.position_id != shift.position_id
                or saved_shift.shift_start_dt != shift.shift_start_dt
                or saved_shift.shift_end_dt != shift.shift_end_dt
            ):
                errors["general"] = "Смена уже изменена. Откройте её карточку и попробуйте ещё раз."
            elif requirement is not None and saved_shift is None and shifts.filter(requirement=requirement).exists():
                errors["general"] = "По этой заявке уже назначен сотрудник."
            elif requirement is not None and (start < requirement.start_dt or end > requirement.end_dt):
                errors["general"] = "Начало и окончание смены должны быть в пределах заявки."
            elif employee is None or not Employment.objects.using("mssql").covering(
                shift_date, last_day,
            ).filter(pk=employment.pk, field=field, position_id=position_id).exists():
                errors["employment"] = "У сотрудника должно быть действующее трудоустройство на эту должность на всё время смены."
            elif shifts.exclude(pk=shift_id).filter(
                employee=employee, shift_start_dt__lt=end, shift_end_dt__gt=start,
            ).exists():
                errors["employment"] = "У сотрудника уже есть смена, которая пересекается с этим временем."
            elif Absence.objects.using("mssql").filter(
                employee=employee, start_dt__lt=end, end_dt__gt=start,
            ).exists():
                errors["employment"] = "Сотрудник отсутствует в это время."
            else:
                direct_position_id = position_id if requirement is None else None
                if saved_shift is not None:
                    saved_shift.employee = employee
                    saved_shift.position_id = direct_position_id
                    saved_shift.shift_start_dt = start
                    saved_shift.shift_end_dt = end
                    saved_shift.shift_dt = shift_date
                    saved_shift.save(using="mssql", update_fields=[
                        "employee", "position", "shift_start_dt", "shift_end_dt", "shift_dt",
                    ])
                    return redirect("admin_shift_card", field_id=field_id, shift_id=saved_shift.pk)
                shifts.create(
                    employee=employee, requirement=requirement,
                    field=field if requirement is None else None, position_id=direct_position_id,
                    shift_start_dt=start, shift_end_dt=end,
                    shift_dt=shift_date, is_overtime=False, status="ЗАПЛАНИРОВАННО",
                )
                return redirect(_calendar_url(field_id, shift_date))

    return render(request, "admin_user/assign_shift.html", {
        "field": field, "jobs": jobs, "values": values, "errors": errors, "shift": shift,
        "requirement": requirement,
        "assigned": requirement is not None and shift is None and shifts.filter(requirement=requirement).exists(),
    })


@require_http_methods(["GET"])
def admin_shift_card(request, field_id, shift_id):
    shift = get_object_or_404(
        WorkShift.objects.using("mssql").for_field(field_id).select_related(
            "employee", "field", "position", "requirement__field", "requirement__position",
        ),
        pk=shift_id,
    )
    field = shift.requirement.field if shift.requirement_id is not None else shift.field
    return render(request, "admin_user/shift_card.html", {"field": field, "shift": shift})


@require_POST
def admin_delete_shift(request, field_id, shift_id):
    if request.POST.get("confirm") != "yes":
        return HttpResponseBadRequest("Подтверждение удаления не получено.")
    shift = get_object_or_404(
        WorkShift.objects.using("mssql").for_field(field_id), pk=shift_id,
    )
    shift.delete(using="mssql")
    return redirect(_calendar_url(field_id, shift.shift_dt))


def _get_field_absence(field, absence_id):
    absence = get_object_or_404(
        Absence.objects.using("mssql").select_related("employee"), pk=absence_id,
    )
    first_day = timezone.localdate(absence.start_dt)
    last_day = timezone.localdate(absence.end_dt - timedelta(microseconds=1))
    employments = Employment.objects.using("mssql").filter(
        employee_id=absence.employee_id, field=field,
    ).overlapping(first_day, last_day)
    employment = employments.covering(first_day, last_day).order_by("-assumption_dt", "-pk").first()
    if employment is None:
        employment = employments.order_by("assumption_dt", "pk").first()
    if employment is None:
        raise Http404("Отсутствие не относится к этому месторождению.")
    return absence, employment, first_day, last_day


@require_http_methods(["GET", "POST"])
def admin_assign_absence(request, field_id, absence_id=None):
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id)
    today = timezone.localdate()
    absences = Absence.objects.using("mssql")
    absence = None
    existing_employment_id = None
    values = {
        "employment": "", "absence_type": "", "start_date": today.strftime(DATE_INPUT_FORMAT),
        "end_date": today.strftime(DATE_INPUT_FORMAT), "is_paid": False,
    }
    if absence_id is not None:
        absence, previous_job, first_day, last_day = _get_field_absence(field, absence_id)
        existing_employment_id = previous_job.pk
        values = {
            "employment": str(existing_employment_id),
            "absence_type": absence.absence_type,
            "start_date": first_day.strftime(DATE_INPUT_FORMAT),
            "end_date": last_day.strftime(DATE_INPUT_FORMAT),
            "is_paid": absence.is_paid,
        }
    jobs = _available_employments(field, [existing_employment_id] if absence is not None else [])
    errors = {}
    if request.method == "POST":
        values = {name: request.POST.get(name, "") for name in values}
        values["is_paid"] = values["is_paid"] in ("1", "on", "true")
        employment = _selected_employment(jobs, values["employment"], errors)
        absence_type = values["absence_type"].strip()
        if not absence_type or len(absence_type) > 50:
            errors["absence_type"] = "Укажите причину отсутствия длиной до 50 символов."
        start_date = _read_date(values, "start_date", errors)
        end_date = _read_date(values, "end_date", errors)
        if start_date is not None and end_date is not None and (end_date < start_date or end_date == date.max):
            errors["end_date"] = "Укажите последний день отсутствия не раньше первого."

    if request.method == "POST" and not errors:
        start = timezone.make_aware(datetime.combine(start_date, time.min))
        end = timezone.make_aware(datetime.combine(end_date + timedelta(days=1), time.min))
        if absence is not None:
            if start_date == first_day:
                start = absence.start_dt
            if end_date == last_day:
                end = absence.end_dt
        with transaction.atomic(using="mssql"):
            employee = _lock_assignment_employee(employment.employee_id, absence)
            saved_absence = (
                get_object_or_404(absences.select_for_update(), pk=absence_id)
                if absence is not None else None
            )
            unchanged_assignment = absence is not None and (
                employment.pk == existing_employment_id and start == absence.start_dt and end == absence.end_dt
            )
            if saved_absence is not None and (
                saved_absence.employee_id != absence.employee_id
                or saved_absence.start_dt != absence.start_dt
                or saved_absence.end_dt != absence.end_dt
            ):
                errors["general"] = "Отсутствие уже изменено. Откройте его карточку и попробуйте ещё раз."
            elif employee is None or (not unchanged_assignment and not Employment.objects.using("mssql").covering(
                start_date, end_date,
            ).filter(pk=employment.pk).exists()):
                errors["employment"] = "Трудоустройство на этом месторождении должно действовать весь период отсутствия."
            elif not unchanged_assignment and absences.exclude(pk=absence_id).filter(
                employee=employee, start_dt__lt=end, end_dt__gt=start,
            ).exists():
                errors["start_date"] = "На этот период у сотрудника уже есть отсутствие."
            elif not unchanged_assignment and WorkShift.objects.using("mssql").filter(
                employee=employee, shift_start_dt__lt=end, shift_end_dt__gt=start,
            ).exists():
                errors["start_date"] = "На этот период у сотрудника уже есть смена."
            else:
                if saved_absence is not None:
                    saved_absence.employee = employee
                    saved_absence.absence_type = absence_type
                    saved_absence.start_dt = start
                    saved_absence.end_dt = end
                    saved_absence.is_paid = values["is_paid"]
                    saved_absence.save(using="mssql", update_fields=[
                        "employee", "absence_type", "start_dt", "end_dt", "is_paid",
                    ])
                    return redirect("admin_absence_card", field_id=field_id, absence_id=absence_id)
                absences.create(
                    employee=employee, absence_type=absence_type, start_dt=start, end_dt=end,
                    is_paid=values["is_paid"], status="ЗАПЛАНИРОВАННО",
                )
                return redirect(_calendar_url(field_id, start_date))

    return render(request, "admin_user/assign_absence.html", {
        "field": field, "jobs": jobs, "values": values, "errors": errors, "absence": absence,
    })


@require_http_methods(["GET"])
def admin_absence_card(request, field_id, absence_id):
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id)
    absence, employment, first_day, last_day = _get_field_absence(field, absence_id)
    calendar_url = _calendar_url(field_id, max(first_day, employment.assumption_dt))
    return render(request, "admin_user/absence_card.html", {
        "field": field, "absence": absence, "first_day": first_day, "last_day": last_day,
        "calendar_url": calendar_url,
    })


@require_POST
def admin_delete_absence(request, field_id, absence_id):
    if request.POST.get("confirm") != "yes":
        return HttpResponseBadRequest("Подтверждение удаления не получено.")
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id)
    absence, employment, first_day, _ = _get_field_absence(field, absence_id)
    absence.delete(using="mssql")
    return redirect(_calendar_url(field_id, max(first_day, employment.assumption_dt)))


def admin_employees_list(request, field_id=None):
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id) if field_id is not None else None
    today = timezone.localdate()
    default_scope = "active" if field else "all"
    scope = request.GET.get("scope", default_scope)
    if scope not in ("active", "all"):
        scope = default_scope
    search = request.GET.get("q", "").strip()[:100]
    employments = Employment.objects.using("mssql")
    if field:
        employments = employments.filter(field=field)
    if scope == "active":
        employments = employments.covering(today)

    employees = Employee.objects.using("mssql")
    if field or scope == "active":
        employees = employees.filter(pk__in=employments.values("employee_id"))
    employees = (
        employees.order_by("employee_name", "pk")
        .prefetch_related(
            Prefetch(
                "employment_set",
                queryset=employments.select_related("position", "field").order_by("position__position_name"),
                to_attr="field_employments",
            )
        )
    )
    for word in search.split():
        employees = employees.filter(employee_name__icontains=word)

    for employee in employees:
        current = [
            job for job in employee.field_employments
            if job.is_active_on(today)
        ]
        employee.is_current = bool(current)
        employee.position_names = list(dict.fromkeys(
            job.position.position_name for job in (current or employee.field_employments)
        ))
        employee.field_names = sorted({
            job.field.field_name for job in (current or employee.field_employments)
        })

    return render(request, 'admin_user/employees_list.html', context={
        "field": field,
        "employees": employees,
        "scope": scope,
        "search": search,
    })

@require_http_methods(["GET", "POST"])
def admin_hire_employee(request, employee_id=None):
    options = _employment_options()
    field_id = request.GET.get("field_id")
    field = next((option for option in options["field"] if str(option.pk) == field_id), None)
    position_id = request.GET.get("position_id")
    position = next((option for option in options["position"] if str(option.pk) == position_id), None)
    contract_type = Employment.ContractType.MAIN
    employee = None
    card_url = None
    schedule_id = None
    today = timezone.localdate()
    employee_queryset = Employee.objects.using('mssql')
    if employee_id is not None:
        employee = get_object_or_404(employee_queryset, pk=employee_id)
        employments = Employment.objects.using('mssql').filter(employee=employee)
        card_url = reverse('admin-employee-card', kwargs={'employee_id': employee.pk})
        if request.GET.get("contract_type") == Employment.ContractType.INTERNAL:
            contract_type = Employment.ContractType.INTERNAL

        previous = (
            employments.filter(expiration_dt__lt=today).select_related('field')
            .order_by('-expiration_dt', '-pk').first()
        )
        if previous:
            field = field or previous.field
            schedule_id = previous.scheduleemployment_set.using('mssql').values_list(
                'schedule_id', flat=True,
            ).first()

    values = _employment_values(field.pk if field else None, position.pk if position else None, schedule_id)
    values["contract_type"] = contract_type
    if employee is None:
        values.update(_employee_values())
    errors = {}
    duplicates = []
    if request.method == "POST":
        values = {name: request.POST.get(name, "") for name in values}
        values["indefinite"] = values["indefinite"] == "1"
        data = _read_employment(values, options, errors)
        contract_type = values["contract_type"]
        data["contract_type"] = contract_type
        if contract_type not in Employment.ContractType.values:
            errors["contract_type"] = "Выберите вид трудового договора."
        elif contract_type == Employment.ContractType.INTERNAL and employee is None:
            errors["contract_type"] = "Внутреннее совместительство оформляется из карточки сотрудника с основным договором."
        if employee is None:
            personal = _read_employee(values, errors)
            duplicates = _duplicate_contacts(personal, errors)

    if request.method == "POST" and not errors:
        try:
            with transaction.atomic(using='mssql'):
                if employee is not None:
                    hire_employee = get_object_or_404(employee_queryset.select_for_update(), pk=employee.pk)
                    main_jobs = employments.filter(contract_type=Employment.ContractType.MAIN)
                    start, end = data["assumption_dt"], data["expiration_dt"]
                    if contract_type == Employment.ContractType.INTERNAL and not main_jobs.covering(start).exists():
                        errors["contract_type"] = "На дату начала работы у сотрудника должен действовать основной договор."
                    elif contract_type == Employment.ContractType.MAIN and main_jobs.overlapping(start, end).exists():
                        errors["contract_type"] = "На этот период у сотрудника уже есть основной договор."
                else:
                    hire_employee = employee_queryset.create(**personal)

                if not errors:
                    _create_employment(hire_employee, data)
        except IntegrityError:
            if employee is None:
                duplicates = _duplicate_contacts(personal, errors)
            if not errors:
                errors["general"] = "Не удалось сохранить трудоустройство. Проверьте данные."
        else:
            if not errors:
                if card_url:
                    return redirect(card_url)
                return redirect('admin_employees_list', field_id=data['field'].pk)
    return render(request, 'admin_user/hire_employee.html', {
        'field': field,
        'options': options,
        'contract_types': Employment.ContractType.choices,
        'values': values,
        'errors': errors,
        'duplicates': duplicates,
        'rehire_employee': employee,
        'card_url': card_url,
    })


@require_http_methods(["GET", "POST"])
def admin_edit_employee(request, employee_id):
    employees = Employee.objects.using("mssql")
    employee = get_object_or_404(employees, pk=employee_id)
    field_id = request.GET.get("field_id", "")
    field = None
    if len(field_id) <= 10 and field_id.isascii() and field_id.isdecimal():
        field = Field.objects.using("mssql").filter(pk=field_id).first()
    card_url = reverse(
        "admin-employee-card", kwargs={"employee_id": employee.pk},
        query={"field_id": field.pk} if field else None,
    )
    values = _employee_values(employee)
    errors = {}
    duplicates = []
    if request.method == "POST":
        values = {name: request.POST.get(name, "") for name in values}
        data = _read_employee(values, errors)
        duplicates = _duplicate_contacts(data, errors, employee.pk)

    if request.method == "POST" and not errors:
        try:
            with transaction.atomic(using="mssql"):
                current = get_object_or_404(employees.select_for_update(), pk=employee.pk)
                for name, value in data.items():
                    setattr(current, name, value)
                current.save(using="mssql", update_fields=list(data))
        except IntegrityError:
            duplicates = _duplicate_contacts(data, errors, employee.pk)
            if not errors:
                errors["general"] = "Не удалось сохранить данные сотрудника."
        else:
            return redirect(card_url)

    return render(request, "admin_user/hire_employee.html", {
        "field": field, "values": values, "errors": errors, "duplicates": duplicates,
        "edit_employee": employee, "card_url": card_url,
    })


def admin_employee_card(request, employee_id):
    employee = get_object_or_404(Employee.objects.using("mssql"), pk=employee_id)
    employments = (
        Employment.objects.using("mssql")
        .filter(employee_id=employee.pk)
        .select_related("position", "field")
        .prefetch_related("scheduleemployment_set__schedule")
        .order_by("assumption_dt")
    )
    today = timezone.localdate()
    active = []
    for employment in employments:
        employment.is_current = employment.is_active_on(today)
        if employment.is_current:
            active.append(employment)
    field_id = request.GET.get("field_id")
    field = next((job.field for job in employments if str(job.field_id) == field_id), None)
    if field is None and active:
        field = active[0].field
    return render(request, "admin_user/employee_card.html", {
        "employee": employee,
        "field": field,
        "employments": employments,
        "single_current_employment": active[0] if len(active) == 1 else None,
        "can_hire": not any(job.contract_type == Employment.ContractType.MAIN for job in active),
        "can_hire_internal": any(
            job.contract_type == Employment.ContractType.MAIN
            and (job.expiration_dt is None or job.expiration_dt >= today)
            for job in employments
        ),
    })

def admin_position_card(request, position_id):
    return render(request, "admin_user/position_card.html", {
        "position": CareerPosition.objects.using("mssql").get(position_id=position_id)
    })


def _finish_employment(employment, last_day, schedules):
    old_end = employment.expiration_dt
    if last_day == old_end:
        return

    if last_day < date.max:
        next_day = last_day + timedelta(days=1)
        cutoff = max(timezone.now(), timezone.make_aware(datetime.combine(next_day, time.min)))
        shifts = WorkShift.objects.using("mssql").filter(employee_id=employment.employee_id, shift_end_dt__gt=cutoff)
        absences = Absence.objects.using("mssql").filter(employee_id=employment.employee_id, end_dt__gt=cutoff)
        if old_end is not None:
            old_end_dt = timezone.make_aware(datetime.combine(old_end, time.max))
            shifts = shifts.filter(shift_start_dt__lte=old_end_dt)
            absences = absences.filter(start_dt__lte=old_end_dt)

        other_jobs = list(
            Employment.objects.using("mssql").filter(employee_id=employment.employee_id).exclude(pk=employment.pk)
        )
        same_role = [
            job for job in other_jobs
            if job.field_id == employment.field_id and job.position_id == employment.position_id
        ]
        shifts = shifts.for_field(employment.field_id).for_position(employment.position_id).filter(
            shift_dt__gte=employment.assumption_dt,
        )
        shift_ids = []
        for shift in shifts:
            end = timezone.localdate(shift.shift_end_dt - timedelta(microseconds=1))
            if not any(job.is_active_on(shift.shift_dt) and job.is_active_on(end) for job in same_role):
                shift_ids.append(shift.pk)
        shifts.filter(pk__in=shift_ids).delete()

        # Отсутствие относится к сотруднику и может действовать по другому договору.
        absence_ids = []
        for absence in absences:
            start = timezone.localdate(absence.start_dt)
            end = timezone.localdate(absence.end_dt - timedelta(microseconds=1))
            if not any(job.overlaps(start, end) for job in other_jobs):
                absence_ids.append(absence.pk)
        absences.filter(pk__in=absence_ids).delete()

    employment.expiration_dt = last_day
    employment.save(using="mssql", update_fields=["expiration_dt"])
    schedules.update(end_dt=last_day)


@require_http_methods(["GET", "POST"])
def admin_employee_transfer(request, employee_id):
    employees = Employee.objects.using("mssql")
    employee = get_object_or_404(employees, pk=employee_id)
    today = timezone.localdate()
    current_employments = (
        Employment.objects.using("mssql")
        .covering(today).filter(employee=employee)
        .select_related("position", "field")
        .order_by("assumption_dt", "pk")
    )
    card_url = "admin-employee-card"
    confirm_transfer = False
    active = list(current_employments)
    employment_id = request.GET.get("employment_id")
    if employment_id is None and len(active) == 1:
        current = active[0]
    else:
        current = next((job for job in active if str(job.pk) == employment_id), None)
    if current is None:
        return redirect(card_url, employee_id=employee_id)

    options = _employment_options()
    errors = {}
    data = {}
    if request.method == "POST":
        values = {name: request.POST.get(name, "") for name in _employment_values()}
        values["indefinite"] = values["indefinite"] == "1"
        data = _read_employment(values, options, errors)
        with transaction.atomic(using="mssql"):
            get_object_or_404(employees.select_for_update(), pk=employee_id)
            current = current_employments.filter(pk=current.pk).first()
            if current is None:
                return redirect(card_url, employee_id=employee_id)
            if not errors:
                data["contract_type"] = current.contract_type
                new_start = data["assumption_dt"]
                shortens_current = current.expiration_dt is None or new_start <= current.expiration_dt
                same_job = current.position_id == data["position"].pk and current.field_id == data["field"].pk
                other_jobs = Employment.objects.using("mssql").filter(
                    employee=employee, contract_type=current.contract_type,
                ).exclude(pk=current.pk).overlapping(new_start, data["expiration_dt"])
                if shortens_current and same_job:
                    errors["assumption_dt"] = "На той же должности и месторождении новая работа должна начаться после окончания текущей."
                elif shortens_current and (new_start - current.assumption_dt).days < 2:
                    errors["assumption_dt"] = "Дата слишком ранняя: у текущей работы дата окончания должна быть позже даты начала."
                elif current.contract_type == Employment.ContractType.MAIN and other_jobs.exists():
                    errors["assumption_dt"] = "На этот период у сотрудника уже есть основной договор."
                elif other_jobs.filter(position=data["position"], field=data["field"]).exists():
                    errors["assumption_dt"] = "На этой должности и месторождении уже есть трудоустройство на пересекающийся период."

                previous_end = new_start - timedelta(days=1) if shortens_current and not errors else None
                if previous_end is not None:
                    schedules = current.scheduleemployment_set.using("mssql").filter(
                        Q(end_dt__isnull=True) | Q(end_dt__gt=previous_end),
                    )
                    if schedules.filter(start_dt__gte=previous_end).exists():
                        errors["assumption_dt"] = "Дата слишком ранняя: у текущего графика дата окончания должна быть позже даты начала."

                if not errors:
                    confirm_transfer = previous_end is not None and request.POST.get("confirm") != "yes"
                    if not confirm_transfer:
                        original_end = current.expiration_dt
                        try:
                            with transaction.atomic(using="mssql"):
                                if previous_end is not None:
                                    _finish_employment(current, previous_end, schedules)
                                _create_employment(employee, data)
                        except IntegrityError:
                            current.expiration_dt = original_end
                            errors["general"] = "Не удалось перевести сотрудника. "
                        else:
                            return redirect(card_url, employee_id=employee_id)
    else:
        assignment = current.scheduleemployment_set.using("mssql").first()
        values = _employment_values(
            field_id=current.field_id,
            position_id=current.position_id,
            schedule_id=assignment.schedule_id if assignment else None,
        )
        values["indefinite"] = current.expiration_dt is None

    return render(request, "admin_user/employee_transfer.html", {
        "employee": employee,
        "field": current.field,
        "current_employment": current,
        "options": options,
        "values": values,
        "errors": errors,
        "transfer": data if confirm_transfer else None,
        "confirm_transfer": confirm_transfer,
    })


@require_http_methods(["GET", "POST"])
@transaction.atomic(using="mssql")
def admin_employee_dismiss(request, employee_id, employment_id):
    employees = Employee.objects.using("mssql")
    if request.method == "POST":
        employees = employees.select_for_update()
    employee = get_object_or_404(employees, pk=employee_id)
    today = timezone.localdate()
    employment = get_object_or_404(
        Employment.objects.using("mssql").covering(today).select_related("position", "field"),
        pk=employment_id,
        employee=employee,
    )
    card_url = reverse(
        "admin-employee-card",
        kwargs={"employee_id": employee.pk},
        query={"field_id": employment.field_id},
    )
    values = {"dismissal_date": today.strftime(DATE_INPUT_FORMAT)}
    errors = {}
    if request.method == "POST":
        values["dismissal_date"] = request.POST.get("dismissal_date", "")
        dismissal_date = _read_date(values, "dismissal_date", errors)
        if dismissal_date is not None:
            if dismissal_date <= employment.assumption_dt:
                errors["dismissal_date"] = "Дата увольнения должна быть позже даты начала работы."
            elif employment.expiration_dt is not None and dismissal_date > employment.expiration_dt:
                errors["dismissal_date"] = "Дата увольнения не может быть позже текущей даты окончания работы."

    if request.method == "POST" and not errors:
        schedules = employment.scheduleemployment_set.using("mssql").filter(
            Q(end_dt__isnull=True) | Q(end_dt__gt=dismissal_date),
        )
        if request.POST.get("confirm") != "yes":
            errors["general"] = "Подтвердите увольнение в окне браузера."
        elif schedules.filter(start_dt__gte=dismissal_date).exists():
            errors["dismissal_date"] = "Дата увольнения должна быть позже даты начала графика работы."
        else:
            original_end = employment.expiration_dt
            try:
                with transaction.atomic(using="mssql"):
                    _finish_employment(employment, dismissal_date, schedules)
            except IntegrityError:
                employment.expiration_dt = original_end
                errors["general"] = "Не удалось уволить сотрудника."
            else:
                return redirect(card_url)

    return render(request, "admin_user/employee_dismiss.html", {
        "employee": employee,
        "employment": employment,
        "field": employment.field,
        "card_url": card_url,
        "values": values,
        "errors": errors,
    })
