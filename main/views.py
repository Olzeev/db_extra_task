from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render, redirect
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.contrib.auth.decorators import user_passes_test
from .forms import HireEmployeeForm
from .models_mssql import Absence, CareerPosition, Employee, EmployeesRequirement, Employment, Field, ScheduleEmployment, WorkSchedule, WorkShift
from django.utils import timezone

@login_required
def index(request):
    if request.user.groups.filter(name="admin").exists():
        
        return render(request, "admin_user/index.html", context={
            "fields": Field.objects.using("mssql").all(), 
        })
@login_required
def admin_main(request, field_id):
    return render(request, "admin_user/main.html", context={
        "field": Field.objects.using("mssql").get(pk=field_id),
        "shifts": WorkShift.objects.using("mssql").all()
    })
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
    return render(request, "admin_user/employee_card.html", {
        "employee": employee,
        "employments": employments,
    })

@login_required
def admin_position_card(request, position_id):
    return render(request, "admin_user/position_card.html", {
        "position": CareerPosition.objects.using("mssql").get(position_id=position_id)
    })
