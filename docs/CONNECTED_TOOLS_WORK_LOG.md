# Connected Tools work log

**You:** Can each major LifeOps section be its own tool, with one token and separate permissions?

**Me:** Yes. The same account-bound token can use Inventory, Recipes, Meal Plans, Budget,
Debt, Schedule, Requirements, Habits, Career, and Messages. Edit its permissions in
Profile Settings > Inventory Access. Existing pairings still work. For a new pairing
that has no Inventory permission, use the project-local Connect-LifeOps.ps1, which
verifies identity using the connection endpoint. Each API checks its own section
permission and filters records by the token's authenticated account.

**You:** What can I do from ChatGPT?

**Me:** Use Desktop Commander on your paired Windows PC and call the project-local
Invoke-LifeOps.ps1 with the explicit profile and operation. For example, from the project:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Invoke-LifeOps.ps1 -Profile Demo -Operation Connection
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Invoke-LifeOps.ps1 -Profile Demo -Operation List -Section budget -Query Groceries
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Invoke-LifeOps.ps1 -Profile Demo -Operation Read -Section debt -RecordId 1
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Invoke-LifeOps.ps1 -Profile Demo -Operation History -Section debt -RecordId 1
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Invoke-LifeOps.ps1 -Profile Demo -Operation Write -Section budget -PayloadPath C:\path\expense.json
```

For the eight new sections, List accepts Query and Offset and returns a next_offset
when more results are available. History returns recent audited changes for a record
that belongs to the token's account. Inventory and Recipes keep their existing
request formats. Inventory uses List to retrieve its batches. See RECIPE_WORK_LOG.md
for the recipe format.

**You:** What can it write?

**Me:** Add and edit accept the following model fields. Edit takes only the supplied
fields and retains the others. Use an ISO date, an ISO timestamp with UTC offset, a
JSON boolean, or decimal money as a string where appropriate.

| Section | Fields |
|---|---|
| meals | meal_date, meal_type, recipe_name, protein_grams |
| budget | name, monthly_limit, current_spend |
| debt | name, balance, minimum_payment, apr |
| schedule | title, category, starts_at, ends_at, location |
| requirements | title, category, due_at, completed, notes |
| habits | name, target_per_week, current_streak |
| career | company, role, status, deadline, notes |
| messages | send uses recipient (an existing user ID) and body |

For add or send, submit operation, request_id, and values. For edit, expense, and
payment, also submit the record id and expected_revision from a recent read.
Use a fresh UUID per logical operation. An uncertain retry uses the same UUID and
the same JSON. A conflict means reread the record before deciding on a new write.

Example budget expense payload:

```json
{
  "request_id": "b04e5602-4c5f-4d52-acc8-3d8273520054",
  "operation": "expense",
  "id": 1,
  "expected_revision": "2026-11-20T18:00:00+00:00",
  "values": {"amount": "38.42", "date": "2026-11-20", "note": "FoodMaxx"}
}
```

Replace the sample UUID, ID, and revision. An expense increments the category's
existing current_spend total and records the event date in Activity. The current
budget model has a running total, so dates are history metadata and do not create
separate monthly ledgers. A debt payment logs the amount and date. Include an
optional balance only if the user has confirmed the new balance. These operations
record data in LifeOps and cannot move money. For Messages, send only when the user
explicitly asks to send a message to a confirmed recipient.

**You:** Where is the audit trail?

**Me:** Open Activity in the sidebar, then filter by section. It shows recent inventory
and recipe edits alongside the new sections, with source and before/after values.
Website and API saves for these sections share the same service. Website deletes of
ordinary records are logged. The connector does not offer delete for the new sections.
Inventory keeps its existing archive and undo flow. Automatic website message-read
receipts and token last-used timestamps are separate from record-change activity.

**You:** What needs to happen before I use this in a chat?

**Me:** Keep Django and Desktop Commander running, grant the needed scopes to the
specific profile, and use Connection to verify its account and scopes. Then ask
ChatGPT to run Invoke-LifeOps.ps1 with that profile and section. Use a test profile
before writing personal records. The installed Budget Meal Planner skill was left
as-is. These scripts and instructions are local to this repository.

**You:** Did you push anything?

**Me:** All changes were made locally. No commit or push was made. The existing data
models supported this pass, so it required no new migration.


**You:** Did the final checks pass?

**Me:** All 27 tests passed. Django checks passed, there was no migration drift, and
migrate found nothing pending. Both PowerShell scripts passed syntax checks. I used
the live Demo profile through Desktop Commander to verify all ten List operations.
Live writes were left to your use. Write, audit, permission, and retry behavior
was verified in the Django test database.
