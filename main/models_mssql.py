# This is an auto-generated Django model module.
# You'll have to do the following manually to clean this up:
#   * Rearrange models' order
#   * Make sure each model has one field with primary_key=True
#   * Make sure each ForeignKey and OneToOneField has `on_delete` set to the desired behavior
#   * Remove `managed = False` lines if you wish to allow Django to create, modify, and delete the table
# Feel free to rename the models, but don't rename db_table values or field names.
from django.db import models


class Absence(models.Model):
    absence_id = models.AutoField(primary_key=True)
    employee = models.ForeignKey('Employee', models.DO_NOTHING)
    absence_type = models.CharField(max_length=50, db_collation='SQL_Latin1_General_CP1_CI_AS')
    start_dt = models.DateTimeField()
    end_dt = models.DateTimeField()
    is_paid = models.BooleanField()
    status = models.CharField(max_length=20, db_collation='SQL_Latin1_General_CP1_CI_AS')

    class Meta:
        managed = False
        db_table = 'absence'


class CareerPosition(models.Model):
    position_id = models.AutoField(primary_key=True)
    position_name = models.CharField(unique=True, max_length=100, db_collation='SQL_Latin1_General_CP1_CI_AS')
    qualification_requirements = models.TextField(db_collation='SQL_Latin1_General_CP1_CI_AS', blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'career_position'


class Employee(models.Model):
    employee_id = models.AutoField(primary_key=True)
    employee_name = models.CharField(max_length=100, db_collation='SQL_Latin1_General_CP1_CI_AS')
    birth_dt = models.DateField()
    gender = models.CharField(max_length=1, db_collation='SQL_Latin1_General_CP1_CI_AS')
    phone = models.CharField(unique=True, max_length=20, db_collation='SQL_Latin1_General_CP1_CI_AS')
    email = models.CharField(unique=True, max_length=100, db_collation='SQL_Latin1_General_CP1_CI_AS', blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'employee'


class EmployeesRequirement(models.Model):
    requirement_id = models.AutoField(primary_key=True)
    field = models.ForeignKey('Field', models.DO_NOTHING)
    position = models.ForeignKey(CareerPosition, models.DO_NOTHING)
    start_dt = models.DateTimeField()
    end_dt = models.DateTimeField()

    class Meta:
        managed = False
        db_table = 'employees_requirement'


class EmploymentQuerySet(models.QuerySet):
    def covering(self, start, end=None):
        return self.filter(
            models.Q(expiration_dt__isnull=True) | models.Q(expiration_dt__gte=end or start),
            assumption_dt__lte=start,
        )

    def overlapping(self, start, end):
        jobs = self.filter(models.Q(expiration_dt__isnull=True) | models.Q(expiration_dt__gte=start))
        return jobs.filter(assumption_dt__lte=end) if end is not None else jobs


class Employment(models.Model):
    class ContractType(models.TextChoices):
        MAIN = 'main', 'Основной договор'
        EXTERNAL = 'external', 'Внешнее совместительство'
        INTERNAL = 'internal', 'Внутреннее совместительство'

    employment_id = models.AutoField(primary_key=True)
    field = models.ForeignKey('Field', models.DO_NOTHING)
    employee = models.ForeignKey(Employee, models.DO_NOTHING)
    position = models.ForeignKey(CareerPosition, on_delete=models.CASCADE)
    assumption_dt = models.DateField()
    expiration_dt = models.DateField(null=True, blank=True)
    contract_type = models.CharField(max_length=8, choices=ContractType, default=ContractType.MAIN)

    objects = EmploymentQuerySet.as_manager()

    def is_active_on(self, day):
        return self.assumption_dt <= day and (self.expiration_dt is None or day <= self.expiration_dt)

    def overlaps(self, start, end):
        return self.assumption_dt <= end and (self.expiration_dt is None or self.expiration_dt >= start)

    class Meta:
        managed = False
        db_table = 'employment'
        unique_together = (('field', 'employee', 'position', 'assumption_dt', 'contract_type'),)


class Field(models.Model):
    field_id = models.AutoField(primary_key=True)
    field_name = models.CharField(unique=True, max_length=100, db_collation='SQL_Latin1_General_CP1_CI_AS')
    latitude = models.FloatField()
    longitude = models.FloatField()

    class Meta:
        managed = False
        db_table = 'field'


class StaffingPlan(models.Model):
    staffing_plan_id = models.AutoField(primary_key=True)
    field = models.ForeignKey(Field, models.DO_NOTHING)
    position = models.ForeignKey(CareerPosition, models.DO_NOTHING)
    target_count = models.PositiveIntegerField()

    class Meta:
        managed = False
        db_table = 'staffing_plan'
        unique_together = (('field', 'position'),)


class ScheduleEmployment(models.Model):
    schedule_employment_id = models.AutoField(primary_key=True)
    employment = models.ForeignKey(Employment, on_delete=models.CASCADE)
    schedule = models.ForeignKey('WorkSchedule', models.DO_NOTHING)
    start_dt = models.DateField()
    end_dt = models.DateField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = 'schedule_employment'


class WorkSchedule(models.Model):
    schedule_id = models.AutoField(primary_key=True)
    schedule_type = models.CharField(unique=True, max_length=20, db_collation='SQL_Latin1_General_CP1_CI_AS')
    work_day_start_time = models.TimeField()
    work_day_end_time = models.TimeField()
    is_night_shift = models.BooleanField()

    class Meta:
        managed = False
        db_table = 'work_schedule'


class WorkShiftQuerySet(models.QuerySet):
    def for_field(self, field_id):
        return self.filter(
            models.Q(requirement__field_id=field_id)
            | models.Q(requirement__isnull=True, field_id=field_id),
        )

    def for_position(self, position_id):
        return self.filter(
            models.Q(requirement__position_id=position_id)
            | models.Q(requirement__isnull=True, position_id=position_id),
        )


class WorkShift(models.Model):
    work_shift_id = models.AutoField(primary_key=True)
    employee = models.ForeignKey(Employee, models.DO_NOTHING)
    requirement = models.ForeignKey(EmployeesRequirement, models.SET_NULL, blank=True, null=True)
    field = models.ForeignKey(Field, models.DO_NOTHING, blank=True, null=True)
    position = models.ForeignKey(CareerPosition, models.DO_NOTHING, blank=True, null=True)
    shift_start_dt = models.DateTimeField()
    shift_end_dt = models.DateTimeField()
    shift_dt = models.DateField()
    is_overtime = models.BooleanField(blank=True, null=True)
    status = models.CharField(max_length=20, db_collation='SQL_Latin1_General_CP1_CI_AS')

    objects = WorkShiftQuerySet.as_manager()

    @property
    def work_position(self):
        return self.requirement.position if self.requirement_id is not None else self.position

    class Meta:
        managed = False
        db_table = 'work_shift'
