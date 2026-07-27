<#
.SYNOPSIS
    Registra (o elimina) una tarea diaria en el Programador de tareas de
    Windows que ejecuta daily_uploader.py todos los dias a la hora indicada.

    Incluye "StartWhenAvailable": si la PC esta apagada o dormida a la hora
    programada, la tarea se corre automaticamente apenas la prendas (no hace
    falta que este encendida justo a esa hora). El script en si es seguro de
    correr tarde o mas de una vez el mismo dia, ya que solo sube el archivo
    del dia una vez.

.EXAMPLE
    .\setup_task_scheduler.ps1 -Time "09:00"

.EXAMPLE
    .\setup_task_scheduler.ps1 -Remove
#>

param(
    [string]$Time = "09:00",
    [string]$TaskName = "DailyGitHubUploader",
    [switch]$Remove
)

$ErrorActionPreference = "Stop"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Tarea '$TaskName' eliminada."
    exit 0
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCmd) {
    throw "No se encontro 'python' en el PATH. Instalalo o ajusta este script con la ruta completa."
}
$pythonPath = $pythonCmd.Source
$scriptPath = Join-Path $scriptDir "daily_uploader.py"

$action = New-ScheduledTaskAction -Execute $pythonPath -Argument "`"$scriptPath`"" -WorkingDirectory $scriptDir
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -DontStopIfGoingOnBatteries `
    -AllowStartIfOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description "Sube un archivo diario al repo de GitHub configurado en config.local.json" -Force | Out-Null

Write-Host ""
Write-Host "Tarea '$TaskName' creada: correra todos los dias a las $Time."
Write-Host "Si la PC esta apagada o dormida a esa hora, se ejecutara apenas la prendas (StartWhenAvailable)."
Write-Host ""
Write-Host "Para probarla ya mismo:   Start-ScheduledTask -TaskName `"$TaskName`""
Write-Host "Para ver su estado:       Get-ScheduledTaskInfo -TaskName `"$TaskName`""
Write-Host "Para eliminarla:          .\setup_task_scheduler.ps1 -Remove"
