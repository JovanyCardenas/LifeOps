from .models import HabitCheckIn


def set_habit_checkin(habit, day, done):
    if done:
        _, created = HabitCheckIn.objects.get_or_create(habit=habit, date=day)
        return created
    removed, _ = HabitCheckIn.objects.filter(habit=habit, date=day).delete()
    return bool(removed)
