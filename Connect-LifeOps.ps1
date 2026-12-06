param(
    [Parameter(Mandatory)]
    [string]$Profile
)

$ErrorActionPreference = "Stop"
. (Join-Path $env:LOCALAPPDATA "LifeOps\Inventory-Profile.ps1")
$path = Get-LifeOpsProfilePath -Profile $Profile
$uri = Get-LifeOpsApiUri -ApiUrl (Read-Host "Inventory API address shown by LifeOps")
$metadataUri = [Uri]::new($uri, "../connection/")
$expected = Read-Host "Expected LifeOps username"
$token = Read-Host "LifeOps token" -AsSecureString
$credential = [PSCredential]::new("lifeops", $token)
$result = Invoke-RestMethod -Uri $metadataUri -Headers @{
    Authorization = "Bearer $($credential.GetNetworkCredential().Password)"
} -MaximumRedirection 0 -TimeoutSec 10

if (-not $result.account -or $result.account -cne $expected) {
    throw "The token belongs to '$($result.account)'. Profile was not saved."
}
if ((Test-Path -LiteralPath $path) -and (Read-Host "Replace '$Profile'? Type YES") -cne "YES") {
    return
}

[pscustomobject]@{
    ApiUrl = $uri.AbsoluteUri
    Account = $result.account
    Token = $token
} | Export-Clixml -LiteralPath $path

Write-Output "Connected '$Profile' to '$($result.account)'."
$result.scopes

