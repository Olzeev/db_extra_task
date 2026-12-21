from datetime import datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .forms import (
    AssignAbsenceForm, AssignShiftForm, DismissEmployeeForm, EmployeeForm,
    EmploymentForm, HireEmployeeForm, TransferEmployeeForm,
)
from .models_mssql import (
    Absence, CareerPosition, Employee, EmployeesRequirement,
    Employment, Field, ScheduleEmployment, WorkShift,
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


def index(request):
    return render(request, "admin_user/index.html", {
        "fields": Field.objects.using("mssql").all(),
    })


def admin_main(request, field_id):
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id)
    return render(request, "admin_user/main.html", {
        "field": field,
        **field_calendar(
            field, request.GET.get("day", ""),
            search=request.GET.get("q", "").strip()[:100],
            kind=request.GET.get("kind", ""),
            position_id=request.GET.get("position", ""),
        ),
    })


@require_http_methods(["GET", "POST"])
def admin_assign_shift(request, field_id, shift_id=None):
    fields = Field.objects.using("mssql")
    field = get_object_or_404(fields, pk=field_id)
    shifts = WorkShift.objects.using("mssql")
    shift = None
    existing_employment_id = None
    initial = {"shift_date": timezone.localdate()}
    if shift_id is not None:
        shift = get_object_or_404(
            shifts.select_related("employee", "requirement"),
            pk=shift_id, requirement__field=field,
        )
        start = timezone.localtime(shift.shift_start_dt)
        end = timezone.localtime(shift.shift_end_dt)
        existing_employment_id = (
            Employment.objects.using("mssql").filter(
                employee_id=shift.employee_id, field=field, position_id=shift.requirement.position_id,
                assumption_dt__lte=start.date(), expiration_dt__gte=(end - timedelta(microseconds=1)).date(),
            ).order_by("-assumption_dt", "-pk").values_list("pk", flat=True).first()
        )
        initial = {
            "employment": existing_employment_id,
            "shift_date": shift.shift_dt,
            "start_time": start.time(),
            "end_time": end.time(),
        }
    form = AssignShiftForm(
        request.POST if request.method == "POST" else None,
        field=field,
        existing_employment_id=existing_employment_id,
        initial=initial,
    )
    if form.is_valid():
        data = form.cleaned_data
        employment = data["employment"]
        start, end = data["shift_start"], data["shift_end"]
        last_day = (end - timedelta(microseconds=1)).date()
        with transaction.atomic(using="mssql"):
            employee = _lock_assignment_employee(employment.employee_id, shift)
            saved_shift = (
                get_object_or_404(shifts.select_for_update(), pk=shift.pk, requirement__field=field)
                if shift is not None else None
            )
            if saved_shift is not None and (
                saved_shift.employee_id != shift.employee_id
                or saved_shift.requirement_id != shift.requirement_id
                or saved_shift.shift_start_dt != shift.shift_start_dt
                or saved_shift.shift_end_dt != shift.shift_end_dt
            ):
                form.add_error(None, "Смена уже изменена. Откройте её карточку и попробуйте ещё раз.")
            elif employee is None or not Employment.objects.using("mssql").filter(
                pk=employment.pk, assumption_dt__lte=data["shift_date"], expiration_dt__gte=last_day,
            ).exists():
                form.add_error("employment", "Трудоустройство на этом месторождении должно действовать в течение всей смены.")
            elif shifts.exclude(pk=shift_id).filter(
                employee=employee, shift_start_dt__lt=end, shift_end_dt__gt=start,
            ).exists():
                form.add_error("employment", "У сотрудника уже есть смена, которая пересекается с этим временем.")
            elif Absence.objects.using("mssql").filter(
                employee=employee, start_dt__lt=end, end_dt__gt=start,
            ).exists():
                form.add_error("employment", "Сотрудник отсутствует в это время.")
            else:
                get_object_or_404(fields.select_for_update(), pk=field_id)
                requirements = EmployeesRequirement.objects.using("mssql")
                matching_requirements = requirements.filter(
                    field=field, position=employment.position, start_dt__lte=start, end_dt__gte=end,
                )
                requirement = None
                if saved_shift is not None:
                    requirement = matching_requirements.filter(pk=saved_shift.requirement_id).first()
                if requirement is None:
                    requirement = matching_requirements.order_by("pk").first()
                if requirement is None:
                    requirement = requirements.create(
                        field=field, position=employment.position, start_dt=start, end_dt=end,
                    )
                if saved_shift is not None:
                    saved_shift.employee = employee
                    saved_shift.requirement = requirement
                    saved_shift.shift_start_dt = start
                    saved_shift.shift_end_dt = end
                    saved_shift.shift_dt = data["shift_date"]
                    saved_shift.save(using="mssql", update_fields=[
                        "employee", "requirement", "shift_start_dt", "shift_end_dt", "shift_dt",
                    ])
                    return redirect("admin_shift_card", field_id=field_id, shift_id=saved_shift.pk)
                shifts.create(
                    employee=employee, requirement=requirement, shift_start_dt=start, shift_end_dt=end,
                    shift_dt=data["shift_date"], is_overtime=False, status="ЗАПЛАНИРОВАННО",
                )
                return redirect(_calendar_url(field_id, data["shift_date"]))

    return render(request, "admin_user/assign_shift.html", {"field": field, "form": form, "shift": shift})


@require_http_methods(["GET"])
def admin_shift_card(request, field_id, shift_id):
    shift = get_object_or_404(
        WorkShift.objects.using("mssql").select_related("employee", "requirement__field", "requirement__position"),
        pk=shift_id, requirement__field_id=field_id,
    )
    return render(request, "admin_user/shift_card.html", {"field": shift.requirement.field, "shift": shift})


@require_POST
def admin_delete_shift(request, field_id, shift_id):
    if request.POST.get("confirm") != "yes":
        return HttpResponseBadRequest("Подтверждение удаления не получено.")
    shift = get_object_or_404(
        WorkShift.objects.using("mssql"),
        pk=shift_id, requirement__field_id=field_id,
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
        assumption_dt__lte=last_day, expiration_dt__gte=first_day,
    )
    employment = employments.filter(
        assumption_dt__lte=first_day, expiration_dt__gte=last_day,
    ).order_by("-assumption_dt", "-pk").first()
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
    initial = {"start_date": today, "end_date": today}
    if absence_id is not None:
        absence, previous_job, first_day, last_day = _get_field_absence(field, absence_id)
        existing_employment_id = previous_job.pk
        initial = {
            "employment": existing_employment_id,
            "absence_type": absence.absence_type,
            "start_date": first_day,
            "end_date": last_day,
            "is_paid": absence.is_paid,
        }
    form = AssignAbsenceForm(
        request.POST if request.method == "POST" else None,
        field=field,
        existing_employment_id=existing_employment_id,
        initial=initial,
    )
    if form.is_valid():
        data = form.cleaned_data
        employment = data["employment"]
        start, end = data["absence_start"], data["absence_end"]
        if absence is not None:
            if data["start_date"] == first_day:
                start = absence.start_dt
            if data["end_date"] == last_day:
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
                form.add_error(None, "Отсутствие уже изменено. Откройте его карточку и попробуйте ещё раз.")
            elif employee is None or (not unchanged_assignment and not Employment.objects.using("mssql").filter(
                pk=employment.pk, assumption_dt__lte=data["start_date"], expiration_dt__gte=data["end_date"],
            ).exists()):
                form.add_error("employment", "Трудоустройство на этом месторождении должно действовать весь период отсутствия.")
            elif not unchanged_assignment and absences.exclude(pk=absence_id).filter(
                employee=employee, start_dt__lt=end, end_dt__gt=start,
            ).exists():
                form.add_error("start_date", "На этот период у сотрудника уже есть отсутствие.")
            elif not unchanged_assignment and WorkShift.objects.using("mssql").filter(
                employee=employee, shift_start_dt__lt=end, shift_end_dt__gt=start,
            ).exists():
                form.add_error("start_date", "На этот период у сотрудника уже есть смена.")
            else:
                if saved_absence is not None:
                    saved_absence.employee = employee
                    saved_absence.absence_type = data["absence_type"]
                    saved_absence.start_dt = start
                    saved_absence.end_dt = end
                    saved_absence.is_paid = data["is_paid"]
                    saved_absence.save(using="mssql", update_fields=[
                        "employee", "absence_type", "start_dt", "end_dt", "is_paid",
                    ])
                    return redirect("admin_absence_card", field_id=field_id, absence_id=absence_id)
                absences.create(
                    employee=employee, absence_type=data["absence_type"], start_dt=start, end_dt=end,
                    is_paid=data["is_paid"], status="ЗАПЛАНИРОВАННО",
                )
                return redirect(_calendar_url(field_id, data["start_date"]))

    return render(request, "admin_user/assign_absence.html", {"field": field, "form": form, "absence": absence})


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
        employments = employments.filter(assumption_dt__lte=today, expiration_dt__gte=today)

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
            if job.assumption_dt <= today <= job.expiration_dt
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
    field_id = request.GET.get('field_id', '')
    field = Field.objects.using('mssql').filter(pk=int(field_id)).first() if field_id.isdecimal() else None
    employee = None
    card_url = None
    post_data = request.POST if request.method == 'POST' else None
    today = timezone.localdate()
    employee_queryset = Employee.objects.using('mssql')
    if employee_id is not None:
        employee = get_object_or_404(employee_queryset, pk=employee_id)
        employments = Employment.objects.using('mssql').filter(employee=employee)
        card_url = reverse('admin-employee-card', kwargs={'employee_id': employee.pk})
        if employments.filter(assumption_dt__lte=today, expiration_dt__gte=today).exists():
            return redirect(card_url)

        previous = (
            employments.filter(expiration_dt__lt=today).select_related('field')
            .order_by('-expiration_dt', '-pk').first()
        )
        schedule_id = None
        if previous:
            field = field or previous.field
            schedule_id = previous.scheduleemployment_set.using('mssql').values_list(
                'schedule_id', flat=True,
            ).first()
        form = EmploymentForm(post_data, initial={'field': field, 'schedule': schedule_id})
    else:
        form = HireEmployeeForm(post_data, initial={'field': field})

    if form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic(using='mssql'):
                if employee is not None:
                    hire_employee = get_object_or_404(employee_queryset.select_for_update(), pk=employee.pk)
                    if employments.filter(
                        Q(assumption_dt__lte=today, expiration_dt__gte=today)
                        | Q(assumption_dt__lte=data['expiration_dt'], expiration_dt__gte=data['assumption_dt'])
                    ).exists():
                        form.add_error(None, 'У сотрудника уже есть действующее или пересекающееся трудоустройство.')
                else:
                    hire_employee = employee_queryset.create(
                        employee_name=data['employee_name'], birth_dt=data['birth_dt'],
                        gender=data['gender'], phone=data['phone'], email=data['email'] or None,
                    )

                if not form.errors:
                    employment = Employment.objects.using('mssql').create(
                        employee=hire_employee, field=data['field'], position=data['position'],
                        assumption_dt=data['assumption_dt'], expiration_dt=data['expiration_dt'],
                    )
                    ScheduleEmployment.objects.using('mssql').create(
                        employment=employment, schedule=data['schedule'],
                        start_dt=data['assumption_dt'], end_dt=data['expiration_dt'],
                    )
        except IntegrityError:
            if employee is None:
                form.check_duplicate_contacts(data)
            if not form.errors:
                form.add_error(None, 'Не удалось сохранить трудоустройство. Проверьте данные.')
        else:
            if not form.errors:
                if card_url:
                    return redirect(card_url)
                return redirect('admin_employees_list', field_id=data['field'].pk)
    return render(request, 'admin_user/hire_employee.html', {
        'field': field,
        'form': form,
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
    form = EmployeeForm(
        request.POST if request.method == "POST" else None,
        employee=employee,
        initial={field_name: getattr(employee, field_name) for field_name in EmployeeForm.base_fields},
    )
    if form.is_valid():
        data = {**form.cleaned_data, "email": form.cleaned_data["email"] or None}
        try:
            with transaction.atomic(using="mssql"):
                current = get_object_or_404(employees.select_for_update(), pk=employee.pk)
                for name, value in data.items():
                    setattr(current, name, value)
                current.save(using="mssql", update_fields=list(data))
        except IntegrityError:
            form.check_duplicate_contacts(data)
            if not form.errors:
                form.add_error(None, "Не удалось сохранить данные сотрудника.")
        else:
            return redirect(card_url)

    return render(request, "admin_user/hire_employee.html", {
        "field": field, "form": form, "edit_employee": employee, "card_url": card_url,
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
        employment.is_current = employment.assumption_dt <= today <= employment.expiration_dt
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
        "can_hire": not active,
    })

def admin_position_card(request, position_id):
    return render(request, "admin_user/position_card.html", {
        "position": CareerPosition.objects.using("mssql").get(position_id=position_id)
    })


def _finish_employment(employment, last_day, schedules):
    if last_day == employment.expiration_dt:
        return

    next_day = last_day + timedelta(days=1)
    cutoff = max(timezone.now(), timezone.make_aware(datetime.combine(next_day, time.min)))
    old_end = timezone.make_aware(datetime.combine(employment.expiration_dt, time.max))
    if cutoff <= old_end:
        WorkShift.objects.using("mssql").filter(
            employee_id=employment.employee_id,
            requirement__field_id=employment.field_id,
            requirement__position_id=employment.position_id,
            shift_dt__gte=employment.assumption_dt,
            shift_start_dt__lte=old_end,
            shift_end_dt__gt=cutoff,
        ).delete()
        Absence.objects.using("mssql").filter(
            employee_id=employment.employee_id, start_dt__lte=old_end, end_dt__gt=cutoff,
        ).delete()

    employment.expiration_dt = last_day
    employment.save(using="mssql", update_fields=["expiration_dt"])
    schedules.update(end_dt=last_day)


def admin_employee_transfer(request, employee_id):
    employees = Employee.objects.using("mssql")
    employee = get_object_or_404(employees, pk=employee_id)
    today = timezone.localdate()
    current_employments = (
        Employment.objects.using("mssql")
        .filter(employee=employee, assumption_dt__lte=today, expiration_dt__gte=today)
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

    if request.method == "POST":
        with transaction.atomic(using="mssql"):
            get_object_or_404(employees.select_for_update(), pk=employee_id)
            current = current_employments.filter(pk=current.pk).first()
            if current is None:
                return redirect(card_url, employee_id=employee_id)
            form = TransferEmployeeForm(request.POST, current_employment=current)
            if form.is_valid():
                data = form.cleaned_data
                new_start = data["assumption_dt"]
                previous_end = new_start - timedelta(days=1) if new_start <= current.expiration_dt else None
                if previous_end is not None:
                    schedules = current.scheduleemployment_set.using("mssql").filter(end_dt__gt=previous_end)
                    if schedules.filter(start_dt__gte=previous_end).exists():
                        form.add_error("assumption_dt", "Дата слишком ранняя: у текущего графика дата окончания должна быть позже даты начала.")

                if not form.errors:
                    confirm_transfer = previous_end is not None and request.POST.get("confirm") != "yes"
                    if not confirm_transfer:
                        original_end = current.expiration_dt
                        try:
                            with transaction.atomic(using="mssql"):
                                if previous_end is not None:
                                    _finish_employment(current, previous_end, schedules)
                                employment = Employment.objects.using("mssql").create(
                                    employee=employee, position=data["position"], field=data["field"],
                                    assumption_dt=new_start, expiration_dt=data["expiration_dt"],
                                )
                                ScheduleEmployment.objects.using("mssql").create(
                                    employment=employment, schedule=data["schedule"],
                                    start_dt=new_start, end_dt=data["expiration_dt"],
                                )
                        except IntegrityError:
                            current.expiration_dt = original_end
                            form.add_error(None, "Не удалось перевести сотрудника. Данные не изменены.")
                        else:
                            return redirect(card_url, employee_id=employee_id)
    else:
        assignment = current.scheduleemployment_set.using("mssql").first()
        form = TransferEmployeeForm(current_employment=current, initial={
            "position": current.position_id,
            "field": current.field_id,
            "schedule": assignment.schedule_id if assignment else None,
        })

    return render(request, "admin_user/employee_transfer.html", {
        "employee": employee,
        "field": current.field,
        "current_employment": current,
        "form": form,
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
        Employment.objects.using("mssql").select_related("position", "field"),
        pk=employment_id,
        employee=employee,
        assumption_dt__lte=today,
        expiration_dt__gte=today,
    )
    card_url = reverse(
        "admin-employee-card",
        kwargs={"employee_id": employee.pk},
        query={"field_id": employment.field_id},
    )
    form = DismissEmployeeForm(
        request.POST if request.method == "POST" else None,
        employment=employment,
        initial={"dismissal_date": today},
    )
    if form.is_valid():
        dismissal_date = form.cleaned_data["dismissal_date"]
        schedules = employment.scheduleemployment_set.using("mssql").filter(end_dt__gt=dismissal_date)
        if request.POST.get("confirm") != "yes":
            form.add_error(None, "Подтвердите увольнение в окне браузера.")
        elif schedules.filter(start_dt__gte=dismissal_date).exists():
            form.add_error("dismissal_date", "Дата увольнения должна быть позже даты начала графика работы.")
        else:
            original_end = employment.expiration_dt
            try:
                with transaction.atomic(using="mssql"):
                    _finish_employment(employment, dismissal_date, schedules)
            except IntegrityError:
                employment.expiration_dt = original_end
                form.add_error(None, "Не удалось уволить сотрудника. Данные не изменены.")
            else:
                return redirect(card_url)

    return render(request, "admin_user/employee_dismiss.html", {
        "employee": employee,
        "employment": employment,
        "field": employment.field,
        "card_url": card_url,
        "form": form,
    })
