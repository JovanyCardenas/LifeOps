param(
    [Parameter(Mandatory)]
    [string]$Profile,

    [Parameter(Mandatory)]
    [ValidateSet("Search", "Read", "Save")]
    [string]$Operation,

    [string]$Query = "",
    [long]$RecipeId,
    [string]$PayloadPath
)

$ErrorActionPreference = "Stop"
$helper = Join-Path $env:LOCALAPPDATA "LifeOps\Inventory-Profile.ps1"
. $helper
$connection = Get-LifeOpsConnection -Profile $Profile
$base = [Uri]::new($connection.Uri, "../recipes/")
$http = @{
    Method = "Get"
    Uri = $base
    Headers = $connection.Headers
    MaximumRedirection = 0
    TimeoutSec = 10
}

switch ($Operation) {
    "Search" {
        $http.Uri = [Uri]::new($base, "?q=$([Uri]::EscapeDataString($Query))")
    }
    "Read" {
        if ($RecipeId -le 0) { throw "Read requires a positive recipe ID." }
        $http.Uri = [Uri]::new($base, "$RecipeId/")
    }
    "Save" {
        if (-not $PayloadPath) { throw "Save requires a JSON payload file." }
        $accountCheck = Invoke-RestMethod @http
        if ($accountCheck.account -cne $connection.Account) {
            throw "The LifeOps account does not match the saved profile."
        }
        $http.Method = "Post"
        $http.Uri = [Uri]::new($base, "changes/")
        $http.ContentType = "application/json; charset=utf-8"
        $http.Body = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $PayloadPath).Path)
    }
}

$result = Invoke-RestMethod @http
if ($Operation -ne "Save" -and $result.account -cne $connection.Account) {
    throw "The LifeOps account does not match the saved profile."
}
$result | ConvertTo-Json -Depth 12
