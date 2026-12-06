# LifeOps connected APIs

Create a personal token in **Settings → Connected-tool tokens**. Copy it at creation and send it as the value in `Authorization: Bearer YOUR_TOKEN`. Grant only the sections the tool needs. Household workspace tokens are created separately in **Households → Tokens**.

Start with `GET /api/connection/` using a personal token. The response lists your account, token scopes, and the routes this token is allowed to use. Existing personal routes under `/api/sections/<section>/` keep their read and write contracts. List routes there accept `q`, `limit`, and `offset`.

## Pantry and personal household items

| Resource | List and detail | Write | Permission |
| --- | --- | --- | --- |
| Pantry | `/api/pantry/` or `/api/pantry/<id>/` | `POST /api/pantry/changes/` | `pantry:read` or `pantry:write` |
| Personal household items | `/api/household-items/` or `/api/household-items/<id>/` | `POST /api/household-items/changes/` | `household_items:read` or `household_items:write` |
| Original pantry integration | `/api/inventory/` | `POST /api/inventory/changes/` | `inventory:read` or `inventory:write` |

The original integration continues to return active, in-stock food, with its existing request and response shapes. Separately grant `pantry` or `household_items` on an existing token to use the new routes.

The new lists return up to 50 items by default, with a maximum of 100. Pass the response's `next_offset` as the next request's `offset`. Filter on `q` (name or location), `location` (exact, case-insensitive), and `stock=all|in|out|low`. For incremental reads, send `changed_since` as an ISO timestamp with a timezone and add `include_archived=1` to include archived entries. Detail requests accept the same `include_archived` option.

**Write operations** use JSON. Send a new UUID as `request_id` for each intentional change. Retrying with the same ID and payload returns the original result. Reads expose each item's integer `revision`.

- `add` creates a new item or food batch. Send `name`, a positive decimal string in `quantity`, and optionally `unit` and `location`.
- `restock` adds stock to an existing item, `use` subtracts stock, and `set` sets the quantity. For each, send `item_id`, `expected_revision`, `quantity` as a decimal string, and the item's current `unit`.
- `edit` changes metadata. Send `item_id`, `expected_revision`, and at least one of `name`, `location`, `unit`, or `reorder_threshold`. Pantry items also accept `printed_date`, `opened_on`, `cooked_on`, and `frozen_on` as ISO dates or `null` to clear them. These metadata fields are also accepted on `add`.
- `archive` takes `item_id` and `expected_revision`. An outdated revision returns HTTP 409. Read the latest item before sending a new change.

## Additional personal endpoints

| Endpoint | Purpose | Required permission |
| --- | --- | --- |
| `GET /api/budget/transactions/` | Dated manual and recurring expenses. Filter by `start`, `end`, and `category_id`. | `budget:read` |
| `GET /api/habits/check-ins/` | Check-in history. Filter by `start`, `end`, and `habit_id`. | `habit_checkins:read` |
| `POST /api/habits/check-ins/changes/` | Set the desired check-in state. JSON fields are `request_id`, `habit_id`, `date`, and `status` (`done` or `undo`). | `habit_checkins:write` |
| `GET /api/recipes/pantry-matches/` | Shows whether each recipe is ready and which ingredients are missing, short, or need a quantity or unit check. Filter by `q` or `recipe_id`. | `recipes:read` and `pantry:read` or legacy `inventory:read` |

Dates use `YYYY-MM-DD`. List endpoints support `limit`, `offset`, and `next_offset`. Recipe matches default to 20 with a maximum of 50. Check-in retries return the saved response for that UUID even if another change was posted later.

## Shared household workspaces

Use a household token with `GET /api/households/<id>/<section>/`. A token can read only its selected household and sections. Those routes accept `page`, `page_size` up to 100, and `q` to match titles or item names, and return `next_page`. Household calendar records include recurrence rules. Household tokens are read-only.


## PowerShell profiles

Existing connection profiles still use the legacy inventory address as their server base. After adding the relevant scopes, use the expanded helper:

    .\Invoke-LifeOps.ps1 -Profile home -Operation List -Section pantry -Stock low
    .\Invoke-LifeOps.ps1 -Profile home -Operation List -Section habit_checkins -StartDate 2026-12-01
    .\Invoke-LifeOps.ps1 -Profile home -Operation Transactions -StartDate 2026-12-01
    .\Invoke-LifeOps.ps1 -Profile home -Operation PantryMatches
