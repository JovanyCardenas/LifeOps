param(
    [Parameter(Mandatory)]
    [string]$Profile,

    [Parameter(Mandatory)]
    [ValidateSet("Connection", "List", "Read", "History", "Write")]
    [string]$Operation,

    [ValidateSet("inventory", "recipes", "meals", "budget", "debt", "schedule",
                 "requirements", "habits", "career", "messages")]
    [string]$Section,

    [long]$RecordId,
    [int]$Offset = 0,
    [string]$Query = "",
    [string]$StartDate = "",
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
if (-not $Section) { throw "Specify a section." }
$scope = if ($Operation -eq "Write") { "write" } else { "read" }
if ($metadata.scopes -notcontains "${Section}:${scope}") {
    throw "This profile lacks ${Section}:${scope} permission."
}

$relative = if ($Section -in @("inventory", "recipes")) {
    "$Section/"
} else {
    "sections/$Section/"
}

switch ($Operation) {
    "List" {
        if ($Section -eq "recipes" -and $Query) {
            $relative += "?q=$([Uri]::EscapeDataString($Query))"
        } elseif ($Section -notin @("inventory", "recipes")) {
            if ($Offset -lt 0) { throw "Offset must be zero or more." }
            $relative += "?offset=$Offset&q=$([Uri]::EscapeDataString($Query))"
            if ($Section -eq "schedule" -and $StartDate) {
                $relative += "&start=$([Uri]::EscapeDataString($StartDate))&days=$Days"
            }
        }
    }
    "Read" {
        if ($Section -eq "inventory") { throw "Use List for inventory batches." }
        if ($RecordId -le 0) { throw "Read requires a positive record ID." }
        $relative += "$RecordId/"
    }
    "History" {
        if ($Section -in @("inventory", "recipes")) {
            throw "Use Activity in LifeOps for inventory and recipe history."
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

$result = Invoke-RestMethod @http -Uri ([Uri]::new($api, $relative))
$result | ConvertTo-Json -Depth 15

