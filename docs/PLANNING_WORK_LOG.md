# Planning work log

**You:** Can Schedule handle repeating events and be easier to use?

**Me:** I added a 7-day and 30-day agenda with a start date, previous and next
links, and category filtering. Events can repeat daily, on weekdays, or weekly
through a date you choose. LifeOps stores one series, generates occurrences
in the site's local time zone, and links to the series editor from the agenda.
Changing a series changes all its occurrences. Individual exceptions and monthly
recurrence are future work. The dashboard shows upcoming occurrences.

**You:** Can ChatGPT use the agenda too?

**Me:** Yes. Use your existing schedule permissions. Schedule writes accept
repeat_frequency (none, daily, weekdays, weekly) and repeat_until (ISO date).
Schedule List returns the stored events and series by default. For an expanded
agenda, use the optional date and day count in the Windows helper:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Invoke-LifeOps.ps1 -Profile Demo -Operation List -Section schedule -StartDate 2026-11-20 -Days 7
```

The returned occurrence ID and revision belong to the series. Use Read to load
the original series before proposing an edit. A repeat needs an end date within
two years. Repeat rules use LifeOps time zone settings.

**You:** What changed for Budget and Debt?

**Me:** Budget shows tracked spend and the sum of monthly category limits.
Each category has a Record expense action that adds to its tracked spend.
Debt shows your total balance and recorded minimums. Each debt has a Record
payment action. A payment can record a confirmed new balance, or keep the
existing balance when the new balance is unknown. Both forms accept a date and
note, use the existing audit service, and appear in Activity. The budget still
tracks a running total. Event dates do not create monthly ledgers, and these
actions do not contact a bank.

**You:** What changed for Meals?

**Me:** The Meals page can show the next seven days, all upcoming meals, or
all dates. Each planned meal shows its date and meal type, plus protein when
recorded. Find recipe searches the Recipe Library using the planned meal name.
Saving a meal plan does not consume food inventory.

**You:** Did you push anything?

**Me:** No. These changes are local to your LifeOps project. Migration and test
results are recorded below.

**You:** Did the checks and migration work?

**Me:** All 30 tests passed. Django's system and migration drift checks passed.
I applied migration 0009 successfully. Live Demo reads verified: schedule, budget, debt, meals.
The tests use temporary data. I did not create or edit your actual planning records.
