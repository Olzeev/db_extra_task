from datetime import UTC, timedelta

from django.utils import timezone

from .models_mssql import Absence, WorkShift


def _format_hours(duration):
    hours, minutes = divmod(duration // timedelta(minutes=1), 60)
    return f"{hours} ч {minutes:02} мин" if minutes else f"{hours} ч"


def employee_statistics(employee, now):
    shifts = WorkShift.objects.using("mssql").filter(employee=employee)
    counts = dict(past=0, completed=0, upcoming=0)
    durations = dict.fromkeys(counts, timedelta())
    for start, end, status in shifts.values_list("shift_start_dt", "shift_end_dt", "status").iterator():
        duration = end.astimezone(UTC) - start.astimezone(UTC)
        group = "past" if end <= now else "upcoming"
        counts[group] += 1
        durations[group] += duration
        if group == "past" and status.casefold() == "выполнено":
            counts["completed"] += 1
            durations["completed"] += duration

    today = timezone.localdate(now)
    days_off = 0
    upcoming_absences = 0
    last_counted_day = None
    absences = Absence.objects.using("mssql").filter(employee=employee).order_by("start_dt")
    for start, end in absences.values_list("start_dt", "end_dt").iterator():
        if start > now:
            upcoming_absences += 1
            continue
        first_day = timezone.localdate(start)
        last_day = min(today, timezone.localdate(end - timedelta(microseconds=1)))
        # Count a calendar day once if several absences cover it.
        if last_counted_day is not None and first_day <= last_counted_day:
            first_day = last_counted_day + timedelta(days=1)
        if first_day <= last_day:
            days_off += (last_day - first_day).days + 1
            last_counted_day = last_day

    return {
        "past_count": counts["past"],
        "past_hours": _format_hours(durations["past"]),
        "completed_count": counts["completed"],
        "completed_hours": _format_hours(durations["completed"]),
        "upcoming_count": counts["upcoming"],
        "upcoming_hours": _format_hours(durations["upcoming"]),
        "days_off": days_off,
        "upcoming_absences": upcoming_absences,
    }
