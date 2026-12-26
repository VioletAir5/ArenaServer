param(
    [string]$RuntimeImage = 'arena-day58-local:boost-timer',
    [string]$MigrationsImage = 'arena-day58-migrations:boost-timer'
)
$ErrorActionPreference = 'Stop'
$arenaDocker = 'C:\Users\wuzhitao\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe'
$arenaRoot = '\\wsl.localhost\Ubuntu\home\wzt\ArenaServer\.cache'
$arenaNonce = [Guid]::NewGuid().ToString('N').Substring(0, 12)
$arenaPrefix = 'arena-day58-' + $arenaNonce
$arenaNetwork = $arenaPrefix + '-net'
$arenaDatabase = $arenaPrefix + '-pg'
$arenaApplication = $arenaPrefix + '-app'
$arenaState = $arenaPrefix + '-state'
$arenaLogs = $arenaPrefix + '-logs'
$arenaPgImage = 'postgres@sha256:c0e9c0e9bac7e4c1834b698217a03ee5c708de30d313c84a506972de0e24b059'
$arenaContainers = [System.Collections.Generic.List[string]]::new()
$arenaVolumes = [System.Collections.Generic.List[string]]::new()
$arenaOldEnvironment = @{}
$arenaData = [ordered]@{ passed = $false; stage = 'images'; database_image = $arenaPgImage }
$arenaStart = [System.Diagnostics.Stopwatch]::StartNew()

function Invoke-ArenaDocker([string[]]$ArenaArguments) {
    $arenaOutput = & $arenaDocker @ArenaArguments
    if ($LASTEXITCODE -ne 0) { throw ('Docker command failed at ' + $arenaData.stage) }
    return $arenaOutput
}

function Set-ArenaEnvironment([string]$Name, [string]$Value) {
    $arenaOldEnvironment[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
    [Environment]::SetEnvironmentVariable($Name, $Value, 'Process')
}

function New-ArenaSecret {
    return [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
}

try {
    $arenaMetadata = (Invoke-ArenaDocker @('image','inspect','--format','{{.Config.User}}|{{.Size}}|{{.Id}}',$RuntimeImage)) -split '\|'
    if ($arenaMetadata[0] -ne '10001:10001') { throw 'Runtime image UID/GID mismatch' }
    $arenaData.image_user = $arenaMetadata[0]
    $arenaData.image_size_bytes = [long]$arenaMetadata[1]
    $arenaData.image_id = $arenaMetadata[2]
    $arenaData.migration_image_id = Invoke-ArenaDocker @('image','inspect','--format','{{.Id}}',$MigrationsImage)

    $arenaData.stage = 'runtime_inventory'
    $arenaInventory = "import os, pathlib, shutil; root=pathlib.Path('/opt/arena'); bad={'.py','.cc','.cpp','.h','.hpp','.pem','.key'}; assert os.geteuid()==10001 and os.getegid()==10001; assert not [x for x in root.rglob('*') if x.is_file() and x.suffix in bad]; assert not any(shutil.which(x) for x in ('gcc','g++','cc','clang','cmake','ninja','git','protoc')); assert len([x for x in (root/'build').rglob('Arena*') if x.is_file()])==4; print('uid_10001_runtime_inventory_ok')"
    $arenaData.inventory = Invoke-ArenaDocker @('run','--rm','--read-only','--network','none','--entrypoint','/usr/bin/python3',$RuntimeImage,'-c',$arenaInventory)
    $arenaData.stage = 'configuration_diagnostics'
    $arenaDiagnostic = & $arenaDocker run --rm --read-only --network none $RuntimeImage 2>&1
    $arenaDiagnosticStatus = $LASTEXITCODE
    if ($arenaDiagnosticStatus -eq 0 -or -not ($arenaDiagnostic | Select-String -Quiet -Pattern 'missing|invalid')) { throw 'Missing startup configuration was not diagnosed' }
    $arenaData.invalid_configuration_exit = $arenaDiagnosticStatus

    $arenaData.stage = 'private_database'
    $arenaPassword = New-ArenaSecret
    Set-ArenaEnvironment 'POSTGRES_PASSWORD' $arenaPassword
    Set-ArenaEnvironment 'PGPASSWORD' $arenaPassword
    Set-ArenaEnvironment 'PGHOST' $arenaDatabase
    Set-ArenaEnvironment 'PGPORT' '5432'
    Set-ArenaEnvironment 'PGUSER' 'arena_acceptance'
    Set-ArenaEnvironment 'PGDATABASE' 'arena_acceptance'
    $arenaCredentials = @('ARENA_STORAGE_AUTH_TOKEN','ARENA_STORAGE_LOBBY_TOKEN','ARENA_AUTH_TOKEN','ARENA_LOBBY_TOKEN','ARENA_ROOM_TOKEN','ARENA_JWT_KEY')
    foreach ($arenaKey in $arenaCredentials) {
        Set-ArenaEnvironment $arenaKey (New-ArenaSecret)
    }
    Invoke-ArenaDocker @('network','create','--internal',$arenaNetwork) | Out-Null
    $arenaData.private_network_created = $true
    Invoke-ArenaDocker @('run','-d','--name',$arenaDatabase,'--network',$arenaNetwork,'--env','POSTGRES_PASSWORD','--env','POSTGRES_USER=arena_acceptance','--env','POSTGRES_DB=arena_acceptance','--tmpfs','/var/lib/postgresql/data:rw',$arenaPgImage) | Out-Null
    $arenaContainers.Add($arenaDatabase)
    $arenaPgReady = $false
    for ($arenaTry = 0; $arenaTry -lt 60; ++$arenaTry) {
        & $arenaDocker exec $arenaDatabase pg_isready -h 127.0.0.1 -U arena_acceptance -d arena_acceptance *> $null
        if ($LASTEXITCODE -eq 0) { $arenaPgReady = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $arenaPgReady) { throw 'Private PostgreSQL never opened TCP' }

    $arenaData.stage = 'migrations'
    $arenaPgArguments = @('--env','PGHOST','--env','PGPORT','--env','PGUSER','--env','PGDATABASE','--env','PGPASSWORD')
    Invoke-ArenaDocker (@('run','--rm','--read-only','--network',$arenaNetwork) + $arenaPgArguments + @($MigrationsImage,'up')) | Out-Null
    Invoke-ArenaDocker (@('run','--rm','--read-only','--network',$arenaNetwork) + $arenaPgArguments + @($MigrationsImage,'status')) | Out-Null
    $arenaData.migrations_ready = $true

    $arenaData.stage = 'read_only_runtime_and_readiness'
    foreach ($arenaVolume in @($arenaState,$arenaLogs)) {
        Invoke-ArenaDocker @('volume','create',$arenaVolume) | Out-Null
        $arenaVolumes.Add($arenaVolume)
    }
    $arenaEnvArguments = foreach ($arenaKey in $arenaCredentials) { '--env'; $arenaKey }
    Invoke-ArenaDocker (@('run','-d','--name',$arenaApplication,'--network',$arenaNetwork,'--read-only','--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=16m','--cap-drop','ALL','--security-opt','no-new-privileges',
            '--mount',"type=volume,source=$arenaState,target=/var/lib/arena/state",
            '--mount',"type=volume,source=$arenaLogs,target=/var/lib/arena/log") + $arenaPgArguments + $arenaEnvArguments + @($RuntimeImage)) | Out-Null
    $arenaContainers.Add($arenaApplication)
    $arenaAppStatus = 'starting'
    for ($arenaTry = 0; $arenaTry -lt 85; ++$arenaTry) {
        $arenaAppStatus = Invoke-ArenaDocker @('inspect','--format','{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}',$arenaApplication)
        if ($arenaAppStatus -eq 'running|healthy') { break }
        if ($arenaAppStatus.StartsWith('exited|')) { throw 'Application container exited before readiness' }
        Start-Sleep -Seconds 1
    }
    if ($arenaAppStatus -ne 'running|healthy') { throw 'Application container never became healthy' }
    $arenaData.steady_health = $arenaAppStatus
    $arenaProbe = "from tools.runtime.RunServices import health_ready; import socket; nodes={'storage':17105,'auth':17101,'lobby':17102,'room-a':17103,'room-b':17104,'gateway':18888}; assert all(health_ready(port,'room' if name.startswith('room-') else name,0.5,name) for name,port in nodes.items()); host=socket.gethostbyname(socket.gethostname()); s=socket.create_connection((host,8889),1); s.close(); print(','.join(nodes))"
    $arenaData.healthy_nodes = (Invoke-ArenaDocker @('exec',$arenaApplication,'/usr/bin/python3','-c',$arenaProbe)) -split ','
    $arenaData.root_read_only = Invoke-ArenaDocker @('inspect','--format','{{.HostConfig.ReadonlyRootfs}}',$arenaApplication)

    $arenaData.stage = 'graceful_SIGTERM'
    Invoke-ArenaDocker @('stop','--time','20',$arenaApplication) | Out-Null
    $arenaData.stop_exit_code = [int](Invoke-ArenaDocker @('inspect','--format','{{.State.ExitCode}}',$arenaApplication))
    if ($arenaData.stop_exit_code -ne 0) { throw 'Runtime supervisor did not exit cleanly on SIGTERM' }
    $arenaData.passed = $true
}
catch {
    $arenaData.failure = $_.Exception.Message
}
finally {
    for ($arenaIndex = $arenaContainers.Count - 1; $arenaIndex -ge 0; --$arenaIndex) {
        $arenaOwned = $arenaContainers[$arenaIndex]
        & $arenaDocker stop --time 15 $arenaOwned *> $null
        & $arenaDocker rm --volumes $arenaOwned *> $null
        if ($LASTEXITCODE -ne 0) { $arenaData.passed = $false; $arenaData.cleanup_failed = $true }
    }
    foreach ($arenaVolume in $arenaVolumes) {
        & $arenaDocker volume rm $arenaVolume *> $null
        if ($LASTEXITCODE -ne 0) { $arenaData.passed = $false; $arenaData.cleanup_failed = $true }
    }
    if ($arenaData.private_network_created) {
        & $arenaDocker network rm $arenaNetwork *> $null
        if ($LASTEXITCODE -ne 0) { $arenaData.passed = $false; $arenaData.cleanup_failed = $true }
    }
    foreach ($arenaKey in $arenaOldEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($arenaKey, $arenaOldEnvironment[$arenaKey], 'Process')
    }
    $arenaData.elapsed_seconds = [Math]::Round($arenaStart.Elapsed.TotalSeconds, 3)
    $arenaEvidence = $arenaData | ConvertTo-Json -Depth 5
    $arenaEvidence | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $arenaRoot 'day58-container-runtime-result.json')
    $arenaEvidence
}
if (-not $arenaData.passed) { exit 1 }
