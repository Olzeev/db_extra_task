from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render, redirect
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.contrib.auth.decorators import user_passes_test
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from .forms import AssignAbsenceForm, AssignShiftForm, DismissEmployeeForm, HireEmployeeForm, TransferEmployeeForm
from .models_mssql import Absence, CareerPosition, Employee, EmployeesRequirement, Employment, Field, ScheduleEmployment, WorkSchedule, WorkShift
from .shift_calendar import field_calendar
from django.utils import timezone

@login_required
def index(request):
    if request.user.groups.filter(name="admin").exists():
        
        return render(request, "admin_user/index.html", context={
            "fields": Field.objects.using("mssql").all(), 
        })
@login_required
def admin_main(request, field_id):
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id)
    return render(request, "admin_user/main.html", {
        "field": field,
        **field_calendar(field, request.GET.get("day", "")),
    })


@login_required
@require_http_methods(["GET", "POST"])
def admin_assign_shift(request, field_id):
    fields = Field.objects.using("mssql")
    field = get_object_or_404(fields, pk=field_id)
    form = AssignShiftForm(
        request.POST if request.method == "POST" else None,
        field=field,
        initial={"shift_date": timezone.localdate()},
    )
    if form.is_valid():
        data = form.cleaned_data
        employment = data["employment"]
        start, end = data["shift_start"], data["shift_end"]
        last_day = (end - timedelta(microseconds=1)).date()
        with transaction.atomic(using="mssql"):
            employee = get_object_or_404(
                Employee.objects.using("mssql").select_for_update(),
                pk=employment.employee_id,
            )
            if not Employment.objects.using("mssql").filter(
                pk=employment.pk, assumption_dt__lte=data["shift_date"], expiration_dt__gte=last_day,
            ).exists():
                form.add_error("employment", "Трудоустройство на этом месторождении должно действовать в течение всей смены.")
            elif WorkShift.objects.using("mssql").filter(
                employee=employee, shift_start_dt__lt=end, shift_end_dt__gt=start,
            ).exists():
                form.add_error("employment", "У сотрудника уже есть смена, которая пересекается с этим временем.")
            elif Absence.objects.using("mssql").filter(
                employee=employee, start_dt__lt=end, end_dt__gt=start,
            ).exists():
                form.add_error("employment", "Сотрудник отсутствует в это время.")
            else:
                # Serialize requirement lookup and creation for this field.
                get_object_or_404(fields.select_for_update(), pk=field_id)
                requirements = EmployeesRequirement.objects.using("mssql")
                requirement = requirements.filter(
                    field=field, position=employment.position, start_dt__lte=start, end_dt__gte=end,
                ).order_by("pk").first()
                if requirement is None:
                    requirement = requirements.create(
                        field=field, position=employment.position, start_dt=start, end_dt=end,
                    )
                WorkShift.objects.using("mssql").create(
                    employee=employee, requirement=requirement, shift_start_dt=start, shift_end_dt=end,
                    shift_dt=data["shift_date"], is_overtime=False, status="ЗАПЛАНИРОВАННО",
                )
                return redirect(reverse(
                    "admin_main", kwargs={"field_id": field_id}, query={"day": data["shift_date"].isoformat()},
                ))

    return render(request, "admin_user/assign_shift.html", {"field": field, "form": form})


@login_required
@require_http_methods(["GET", "POST"])
def admin_assign_absence(request, field_id):
    field = get_object_or_404(Field.objects.using("mssql"), pk=field_id)
    today = timezone.localdate()
    form = AssignAbsenceForm(
        request.POST if request.method == "POST" else None,
        field=field,
        initial={"start_date": today, "end_date": today},
    )
    if form.is_valid():
        data = form.cleaned_data
        employment = data["employment"]
        start, end = data["absence_start"], data["absence_end"]
        with transaction.atomic(using="mssql"):
            employee = get_object_or_404(
                Employee.objects.using("mssql").select_for_update(),
                pk=employment.employee_id,
            )
            if not Employment.objects.using("mssql").filter(
                pk=employment.pk, assumption_dt__lte=data["start_date"], expiration_dt__gte=data["end_date"],
            ).exists():
                form.add_error("employment", "Трудоустройство на этом месторождении должно действовать весь период отсутствия.")
            elif Absence.objects.using("mssql").filter(
                employee=employee, start_dt__lt=end, end_dt__gt=start,
            ).exists():
                form.add_error("start_date", "На этот период у сотрудника уже есть отсутствие.")
            else:
                Absence.objects.using("mssql").create(
                    employee=employee, absence_type=data["absence_type"], start_dt=start, end_dt=end,
                    is_paid=data["is_paid"], status="ЗАПЛАНИРОВАННО",
                )
                return redirect(reverse(
                    "admin_main", kwargs={"field_id": field_id}, query={"day": data["start_date"].isoformat()},
                ))

    return render(request, "admin_user/assign_absence.html", {"field": field, "form": form})


@login_required
def admin_employees_list(request, field_id):
    today = timezone.localdate()
    current_employments = Employment.objects.using("mssql").filter(
        field_id=field_id,
        assumption_dt__lte=today,
        expiration_dt__gte=today,
    )
    employees = (
        Employee.objects
        .using("mssql")
        .filter(pk__in=current_employments.values("employee_id"))
        .prefetch_related(
            Prefetch(
                "employment_set",
                queryset=current_employments.select_related("position").order_by("position__position_name"),
                to_attr="current_employments",
            )
        )
    )
    for employee in employees:
        employee.current_position_names = list(dict.fromkeys(
            employment.position.position_name for employment in employee.current_employments
        ))

    return render(request, 'admin_user/employees_list.html', context={
        "field": Field.objects.using("mssql").get(pk=field_id), 
        "employees": employees
    })

@login_required
def admin_hire_employee(request):
    field_id = request.GET.get('field_id', '')
    field = Field.objects.using('mssql').filter(pk=int(field_id)).first() if field_id.isdecimal() else None
    form = HireEmployeeForm(request.POST if request.method == 'POST' else None, initial={'field': field})
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic(using='mssql'):
                employee = Employee.objects.using('mssql').create(
                    employee_name=data['employee_name'], birth_dt=data['birth_dt'],
                    gender=data['gender'], phone=data['phone'], email=data['email'] or None,
                )
                employment = Employment.objects.using('mssql').create(
                    employee=employee, field=data['field'], position=data['position'],
                    assumption_dt=data['assumption_dt'], expiration_dt=data['expiration_dt'],
                )
                ScheduleEmployment.objects.using('mssql').create(
                    employment=employment, schedule=data['schedule'],
                    start_dt=data['assumption_dt'], end_dt=data['expiration_dt'],
                )
        except IntegrityError:
            form.add_error(None, 'Не удалось сохранить данные: проверьте уникальность телефона и email и ограничения базы.')
        else:
            return redirect('admin_employees_list', field_id=data['field'].pk)
    return render(request, 'admin_user/hire_employee.html', {'field': field, 'form': form})


@login_required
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
    })

@login_required
def admin_position_card(request, position_id):
    return render(request, "admin_user/position_card.html", {
        "position": CareerPosition.objects.using("mssql").get(position_id=position_id)
    })

@login_required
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
                    confirm_transfer = new_start < current.expiration_dt and request.POST.get("confirm") != "yes"
                    if not confirm_transfer:
                        if previous_end is not None:
                            current.expiration_dt = previous_end
                            current.save(using="mssql", update_fields=["expiration_dt"])
                            schedules.update(end_dt=previous_end)

                        employment = Employment.objects.using("mssql").create(
                            employee=employee, position=data["position"], field=data["field"],
                            assumption_dt=new_start, expiration_dt=data["expiration_dt"],
                        )
                        ScheduleEmployment.objects.using("mssql").create(
                            employment=employment, schedule=data["schedule"],
                            start_dt=new_start, end_dt=data["expiration_dt"],
                        )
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


@login_required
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
        if schedules.filter(start_dt__gte=dismissal_date).exists():
            form.add_error("dismissal_date", "Дата увольнения должна быть позже даты начала графика работы.")
        else:
            employment.expiration_dt = dismissal_date
            employment.save(using="mssql", update_fields=["expiration_dt"])
            schedules.update(end_dt=dismissal_date)
            return redirect(card_url)

    return render(request, "admin_user/employee_dismiss.html", {
        "employee": employee,
        "employment": employment,
        "field": employment.field,
        "card_url": card_url,
        "form": form,
    })
