from collections import defaultdict
from datetime import date, timedelta

from django.db.models import Max, Min
from django.utils import timezone

from .models_mssql import Absence, Employment, WorkShift


def field_calendar(field, requested_day):
    now = timezone.localtime()
    today = now.date()
    shifts = WorkShift.objects.using("mssql").filter(requirement__field=field)
    bounds = shifts.aggregate(first=Min("shift_dt"), last=Max("shift_dt"))
    first = min(today, bounds["first"] or today)
    last = max(today, bounds["last"] or today)

    jobs = defaultdict(list)
    field_jobs = Employment.objects.using("mssql").filter(field=field)
    for employee_id, start, end, position in field_jobs.values_list(
        "employee_id", "assumption_dt", "expiration_dt", "position__position_name",
    ):
        jobs[employee_id].append((start, end, position))

    absences = []
    for absence in Absence.objects.using("mssql").filter(
        employee_id__in=field_jobs.values("employee_id"),
    ).select_related("employee"):
        start = timezone.localtime(absence.start_dt)
        end = timezone.localtime(absence.end_dt)
        last_day = (end - timedelta(microseconds=1)).date()
        periods = []
        for job_start, job_end, position in jobs[absence.employee_id]:
            period_start = max(start.date(), job_start)
            period_end = min(last_day, job_end)
            if period_start <= period_end:
                periods.append((period_start, period_end, position))
                first = min(first, period_start)
                last = max(last, period_end)
        if periods:
            absences.append((absence, start, end, last_day, periods))

    try:
        selected = date.fromisoformat(requested_day)
    except ValueError:
        selected = today
    selected = min(last, max(first, selected))
    # Keep the first future page anchored to today, even when there is earlier history.
    page_start = today.toordinal() + ((selected - today).days // 7) * 7
    start_day = date.fromordinal(max(first.toordinal(), page_start))
    end_day = date.fromordinal(min(last.toordinal(), page_start + 6))
    days = {
        start_day + timedelta(days=offset): []
        for offset in range((end_day - start_day).days + 1)
    }

    for shift in shifts.filter(shift_dt__range=(start_day, end_day)).select_related(
        "employee", "requirement__position",
    ).order_by("shift_start_dt", "shift_end_dt", "pk"):
        start = timezone.localtime(shift.shift_start_dt)
        end = timezone.localtime(shift.shift_end_dt)
        days[shift.shift_dt].append({
            "name": shift.employee.employee_name,
            "position": shift.requirement.position.position_name,
            "start": start,
            "end": end,
            "is_past": end <= now,
        })

    for absence, start, end, last_day, periods in absences:
        for day, entries in days.items():
            positions = sorted({position for left, right, position in periods if left <= day <= right})
            if positions:
                entries.append({
                    "name": absence.employee.employee_name,
                    "position": ", ".join(positions),
                    "start": start,
                    "end": end,
                    "last_day": last_day,
                    "absence_type": absence.absence_type,
                    "is_absence": True,
                    "is_past": day < today or end <= now,
                })

    for entries in days.values():
        entries.sort(key=lambda entry: (entry["start"], entry["end"]))

    return {
        "days": days,
        "previous_day": start_day - timedelta(days=1) if start_day > first else None,
        "next_day": end_day + timedelta(days=1) if end_day < last else None,
        "show_today_link": today not in days,
    }
