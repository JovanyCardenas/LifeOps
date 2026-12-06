param(
    [Parameter(Mandatory)]
    [string]$Profile,

    [Parameter(Mandatory)]
    [ValidateSet("Connection", "List", "Read", "History", "Write", "Transactions", "PantryMatches")]
    [string]$Operation,

    [ValidateSet("inventory", "pantry", "household_items", "recipes", "meals", "budget", "debt", "schedule",
                 "requirements", "habits", "habit_checkins", "career", "messages")]
    [string]$Section,

    [long]$RecordId,
    [ValidateRange(0, 100000)]
    [int]$Offset = 0,
    [ValidateRange(1, 100)]
    [int]$Limit,
    [string]$Query = "",
    [string]$StartDate = "",
    [string]$EndDate = "",
    [ValidateSet("all", "in", "out", "low")]
    [string]$Stock,
    [string]$Location,
    [string]$ChangedSince,
    [switch]$IncludeArchived,
    [ValidateRange(1, 31)]
    [int]$Days = 7,
    [string]$PayloadPath
)

$ErrorActionPreference = "Stop"
. (Join-Path $env:LOCALAPPDATA "LifeOps\Inventory-Profile.ps1")
$connection = Get-LifeOpsConnection -Profile $Profile
$api = [Uri]::new($connection.Uri, "../")
$metadataUri = [Uri]::new($api, "connection/")
$http = @{
    Headers = $connection.Headers
    MaximumRedirection = 0
    TimeoutSec = 10
}
$metadata = Invoke-RestMethod @http -Uri $metadataUri
if ($metadata.account -cne $connection.Account) {
    throw "The LifeOps account does not match the saved profile."
}

if ($Operation -eq "Connection") {
    $metadata | ConvertTo-Json -Depth 5
    return
}
switch ($Operation) {
    "Transactions" { $Section = "budget" }
    "PantryMatches" { $Section = "recipes" }
}
if (-not $Section) { throw "Specify a section." }
if ($Operation -eq "PantryMatches" -and
    $metadata.scopes -notcontains "pantry:read" -and $metadata.scopes -notcontains "inventory:read") {
    throw "This profile lacks pantry read permission."
}
$scope = if ($Operation -eq "Write") { "write" } else { "read" }
if ($metadata.scopes -notcontains "${Section}:${scope}") {
    throw "This profile lacks ${Section}:${scope} permission."
}

$relative = switch ($Section) {
    "inventory" { "inventory/" }
    "pantry" { "pantry/" }
    "household_items" { "household-items/" }
    "recipes" { "recipes/" }
    "habit_checkins" { "habits/check-ins/" }
    default { "sections/$Section/" }
}
$params = [System.Collections.Generic.List[string]]::new()

function Add-QueryParam([string]$Name, [string]$Value) {
    $params.Add("$Name=$([Uri]::EscapeDataString($Value))")
}

switch ($Operation) {
    "List" {
        if ($Section -ne "inventory") {
            Add-QueryParam "offset" $Offset
            if ($Limit) { Add-QueryParam "limit" $Limit }
            if ($Query -and $Section -ne "habit_checkins") { Add-QueryParam "q" $Query }
            if ($Section -eq "schedule" -and $StartDate) {
                Add-QueryParam "start" $StartDate
                Add-QueryParam "days" $Days
            }
            if ($Section -eq "habit_checkins") {
                if ($StartDate) { Add-QueryParam "start" $StartDate }
                if ($EndDate) { Add-QueryParam "end" $EndDate }
                if ($RecordId) { Add-QueryParam "habit_id" $RecordId }
            }
            if ($Section -in @("pantry", "household_items")) {
                if ($Stock) { Add-QueryParam "stock" $Stock }
                if ($Location) { Add-QueryParam "location" $Location }
                if ($ChangedSince) { Add-QueryParam "changed_since" $ChangedSince }
                if ($IncludeArchived) { Add-QueryParam "include_archived" "1" }
            }
        }
    }
    "Transactions" {
        $relative = "budget/transactions/"
        Add-QueryParam "offset" $Offset
        if ($Limit) { Add-QueryParam "limit" $Limit }
        if ($StartDate) { Add-QueryParam "start" $StartDate }
        if ($EndDate) { Add-QueryParam "end" $EndDate }
        if ($RecordId) { Add-QueryParam "category_id" $RecordId }
    }
    "PantryMatches" {
        $relative = "recipes/pantry-matches/"
        Add-QueryParam "offset" $Offset
        if ($Limit) { Add-QueryParam "limit" $Limit }
        if ($Query) { Add-QueryParam "q" $Query }
        if ($RecordId) { Add-QueryParam "recipe_id" $RecordId }
    }
    "Read" {
        if ($Section -in @("inventory", "habit_checkins")) { throw "Use List for this section." }
        if ($RecordId -le 0) { throw "Read requires a positive record ID." }
        $relative += "$RecordId/"
        if ($IncludeArchived -and $Section -in @("pantry", "household_items")) {
            Add-QueryParam "include_archived" "1"
        }
    }
    "History" {
        if ($Section -in @("inventory", "pantry", "household_items", "recipes", "habit_checkins")) {
            throw "This section does not expose a record history route."
        }
        if ($RecordId -le 0) { throw "History requires a positive record ID." }
        $relative += "$RecordId/history/"
    }
    "Write" {
        if (-not $PayloadPath) { throw "Write requires a JSON payload file." }
        $relative += "changes/"
        $http.Method = "Post"
        $http.ContentType = "application/json; charset=utf-8"
        $http.Body = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $PayloadPath).Path)
    }
}

if ($params.Count) { $relative += "?" + ($params -join "&") }
$result = Invoke-RestMethod @http -Uri ([Uri]::new($api, $relative))
$result | ConvertTo-Json -Depth 15

