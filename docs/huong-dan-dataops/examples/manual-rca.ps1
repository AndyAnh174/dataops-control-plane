# PowerShell 7. Each invocation performs exactly one selected operation.
# The script never dispatches recovery or automatically retries a model call.
param(
    [Parameter(Mandatory)][string]$BaseUrl,
    [ValidateSet('List','Inspect','Evidence','Runbook','Analyze','Report','Audit')]
    [string]$Step = 'List',
    [guid]$IncidentId,
    [PSCredential]$Credential
)
$ErrorActionPreference = 'Stop'
$base = $BaseUrl.TrimEnd('/')
if (-not $Credential) {
    $Credential = Get-Credential -Message 'DataOps OWNER / OPERATOR account'
}
$login = @{
    Uri = "$base/api/v1/auth/login"
    Method = 'Post'
    ContentType = 'application/json'
    Body = @{
        email = $Credential.UserName
        password = $Credential.GetNetworkCredential().Password
    } | ConvertTo-Json
    SessionVariable = 'DataOpsSession'
}
$null = Invoke-RestMethod @login
$login.Body = $null
if ($Step -eq 'List') {
    Invoke-RestMethod "$base/api/v1/incidents" -WebSession $DataOpsSession |
        ConvertTo-Json -Depth 20
    return
}
if ($IncidentId -eq [guid]::Empty) { throw 'Supply the incident UUID with -IncidentId.' }
$path = "$base/api/v1/incidents/$IncidentId"
$incident = Invoke-RestMethod $path -WebSession $DataOpsSession
$result = switch ($Step) {
    'Inspect' { $incident }
    'Evidence' {
        Invoke-RestMethod "$path/collect-evidence" -Method Post -WebSession $DataOpsSession -TimeoutSec 120
    }
    'Runbook' {
        $document = @{
            document_type = 'RUNBOOK'
            title = 'Manual data-quality recovery procedure'
            content = 'Inspect failed checks and affected rows. Quarantine only rows that fail the validated contract, rerun validation and require operator approval. Do not publish unchecked data. Escalate if evidence is incomplete.'
            source_uri = 'manual://runbooks/data-quality'
            project_ref = $incident.pipeline_run.project_ref
            provider = $incident.pipeline_run.provider
            incident_type = $incident.pipeline_run.failed_stage
            version = 'guide-v1'
        } | ConvertTo-Json
        $request = @{
            Uri = "$base/api/v1/retrieval/documents"
            Method = 'Post'
            WebSession = $DataOpsSession
            ContentType = 'application/json'
            Body = $document
            TimeoutSec = 120
        }
        Invoke-RestMethod @request
    }
    'Analyze' {
        Invoke-RestMethod "$path/analyze" -Method Post -WebSession $DataOpsSession -TimeoutSec 600
    }
    'Report' { Invoke-RestMethod "$path/rca" -WebSession $DataOpsSession }
    'Audit' { Invoke-RestMethod "$path/recovery-audit" -WebSession $DataOpsSession }
}
$result | ConvertTo-Json -Depth 20
