# Recipe work log

**You:** Can you keep working in my local LifeOps project and leave a walkthrough?

**Me:** I started by checking your working tree and migrations. Your recipe models and
migration 0008 were already in place and applied. I reused them and left your existing
model edits in place.

**You:** What can I do from the website?

**Me:** Open Meals, then Recipe library. You can search by title, add a recipe, open
its ingredients and instructions, or edit it. The editor keeps ingredient amounts
like "1/2" and "to taste" as written. Add one ingredient or step per line. The form
shows the optional fields you can add with a pipe separator.

**You:** How do I see what changed?

**Me:** Activity appears on each recipe detail page. The website and API use the
same save function. The recipe, ordered ingredients, steps, and one before/after
activity entry are saved together. Edits reject an outdated revision instead of
overwriting a newer save.

**You:** How does the connector work?

**Me:** In Inventory Access, enable Recipes Read and optionally Write for an
existing paired profile. Search and detail each require Recipes Read. Saving requires
Recipes Write. The API derives the owner from the bearer credential. The API expects
a fresh UUID per logical save. Retry an uncertain save with the same UUID and payload.

On your Windows PC, from the project folder:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Invoke-LifeOpsRecipe.ps1 -Profile Demo -Operation Search -Query "tuna"
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Invoke-LifeOpsRecipe.ps1 -Profile Demo -Operation Read -RecipeId 1
```

For Save, pass `-PayloadPath` with a UTF-8 JSON file shaped like this. Generate a
fresh value for request_id. When editing, also include recipe_id and expected_revision
from the current detail response. Include the complete ordered ingredient and step lists.

```json
{
  "request_id": "d2b029a9-d8d9-440c-b41c-d602c184c967",
  "recipe": {"title": "Tuna tostadas", "servings": 2},
  "ingredients": [{"name": "Tuna", "amount": "1", "unit": "can"}],
  "steps": [{"instruction": "Drain the tuna."}]
}
```

**You:** What did you test?

**Me:** I ran Django's system and migration checks, applied pending migrations
(none), and added tests for website saves and history, stale revisions, API
permission checks, cross-user access, duplicate requests, and invalid recipe data.
The tests use a separate test database. See the final verification entry below.

**You:** What's still open?

**Me:** The Recipe API and project-local PowerShell helper are available. ChatGPT's
installed meal-planning skill still needs recipe operations added in a separate
update. Recipe history is visible on the recipe page. A cross-module Activity page,
recipe archiving and undo, Meal Plan links, and new Budget and Debt endpoints are
later changes. No GitHub push or commit was made.

**You:** Did the final checks pass?

**Me:** Yes. All 18 tests passed. Django system checks and the migration drift
check passed, and migrate reported no pending migrations. The PowerShell
helper parsed and loaded the saved Demo profile. Its live request could not
connect because the local Django address was unavailable during the check.
The API itself was verified through Django's test client. I left the IDE
server state and the Demo token permissions as I found them.
