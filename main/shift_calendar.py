from collections import defaultdict
from datetime import date, timedelta

from django.db.models import Max, Min, Q
from django.utils import timezone

from .models_mssql import Absence, CareerPosition, Employment, WorkShift


def field_calendar(field, requested_day, *, search="", kind="", position_id=""):
    now = timezone.localtime()
    today = now.date()
    shifts = WorkShift.objects.using("mssql").for_field(field.pk)
    bounds = shifts.aggregate(first=Min("shift_dt"), last=Max("shift_dt"))
    first = min(today, bounds["first"] or today)
    last = max(today, bounds["last"] or today)

    jobs = defaultdict(list)
    field_jobs = Employment.objects.using("mssql").filter(field=field)
    positions = list(
        CareerPosition.objects.using("mssql").filter(
            Q(pk__in=field_jobs.values("position_id"))
            | Q(pk__in=shifts.values("requirement__position_id"))
            | Q(pk__in=shifts.filter(requirement__isnull=True).values("position_id"))
        ).order_by("position_name").values_list("pk", "position_name")
    )
    selected_position = next((pk for pk, _ in positions if str(pk) == position_id), None)
    kind = kind if kind in ("shift", "absence") else ""
    words = search.casefold().split()

    for employee_id, start, end, job_position, position_name in field_jobs.values_list(
        "employee_id", "assumption_dt", "expiration_dt", "position_id", "position__position_name",
    ):
        jobs[employee_id].append((start, end, job_position, position_name))

    absences = []
    for absence in Absence.objects.using("mssql").filter(
        employee_id__in=field_jobs.values("employee_id"),
    ).select_related("employee"):
        start = timezone.localtime(absence.start_dt)
        end = timezone.localtime(absence.end_dt)
        last_day = (end - timedelta(microseconds=1)).date()
        periods = []
        for job_start, job_end, job_position, position_name in jobs[absence.employee_id]:
            period_start = max(start.date(), job_start)
            period_end = min(last_day, job_end) if job_end is not None else last_day
            if period_start <= period_end:
                periods.append((period_start, period_end, job_position, position_name))
                first = min(first, period_start)
                last = max(last, period_end)
        if periods:
            absences.append((absence, start, end, last_day, periods))

    try:
        selected = date.fromisoformat(requested_day)
    except ValueError:
        selected = today
    selected = min(last, max(first, selected))
    today_number = today.toordinal()
    if selected <= today:
        page_end = today_number - ((today - selected).days // 7) * 7
        page_start = page_end - 6
    else:
        page_start = today_number + 1 + (((selected - today).days - 1) // 7) * 7
        page_end = page_start + 6
    start_day = date.fromordinal(max(first.toordinal(), page_start))
    end_day = date.fromordinal(min(last.toordinal(), page_end))
    dates = range(start_day.toordinal(), end_day.toordinal() + 1)
    if selected <= today:
        dates = reversed(dates)
    days = {date.fromordinal(day): [] for day in dates}

    if kind != "absence":
        page_shifts = shifts.filter(shift_dt__range=(start_day, end_day))
        if selected_position is not None:
            page_shifts = page_shifts.for_position(selected_position)
        for shift in page_shifts.select_related(
            "employee", "position", "requirement__position",
        ).order_by("shift_start_dt", "shift_end_dt", "pk"):
            start = timezone.localtime(shift.shift_start_dt)
            end = timezone.localtime(shift.shift_end_dt)
            days[shift.shift_dt].append({
                "shift_id": shift.pk,
                "name": shift.employee.employee_name,
                "position": shift.work_position.position_name,
                "start": start,
                "end": end,
                "is_past": end <= now,
            })

    if kind != "shift":
        for absence, start, end, last_day, periods in absences:
            for day, entries in days.items():
                position_names = {
                    name for left, right, pk, name in periods
                    if left <= day <= right and (selected_position is None or pk == selected_position)
                }
                if position_names:
                    entries.append({
                        "absence_id": absence.pk,
                        "name": absence.employee.employee_name,
                        "position": ", ".join(sorted(position_names)),
                        "start": start,
                        "end": end,
                        "last_day": last_day,
                        "absence_type": absence.absence_type,
                        "is_absence": True,
                        "is_past": day < today or end <= now,
                    })

    for day, entries in days.items():
        days[day] = sorted(
            (entry for entry in entries if all(word in entry["name"].casefold() for word in words)),
            key=lambda entry: (entry["start"], entry["end"]),
        )

    return {
        "days": days,
        "previous_day": start_day - timedelta(days=1) if start_day > first else None,
        "next_day": end_day + timedelta(days=1) if end_day < last else None,
        "show_today_link": today not in days,
        "selected_day": selected,
        "search": search,
        "kind": kind,
        "positions": positions,
        "selected_position": selected_position,
    }
