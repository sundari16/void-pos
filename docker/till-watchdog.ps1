# Keeps the till up on a Windows venue machine that runs Docker Desktop. Every two minutes:
# if Docker's engine doesn't answer and Docker Desktop isn't running, start Docker Desktop.
# The till's containers restart by themselves once the engine is back (restart: unless-stopped).
# Started at sign-in by a scheduled task; see "Windows venue machine" in docs/self-host.md.

$desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'

while ($true) {
    docker info *> $null
    if ($LASTEXITCODE -ne 0 -and -not (Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $desktop
    }
    Start-Sleep -Seconds 120
}
