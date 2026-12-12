# Installs Lecture Summariser for the current user and adds Start menu and Desktop shortcuts.
# Double-click Install.bat (run it again to update; your lectures are kept).
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$here = Split-Path -Parent $PSScriptRoot
$dest = if ($env:LS_INSTALL_DIR) { $env:LS_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\Lecture Summariser' }
$bin = Join-Path $HOME '.local\bin'
function Refresh-Path { $env:Path = "$bin;" + [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User') }
function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)." } }
Refresh-Path
if (-not [Environment]::Is64BitOperatingSystem) { throw 'Lecture Summariser needs 64-bit Windows 10 or 11.' }

Write-Host '==> Tools'
if (-not (Has uv)) { Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression; Refresh-Path }
if (-not (Has git)) {
  # Claude Code on Windows needs Git for Windows.
  if (-not (Has winget)) { throw 'Please install Git for Windows from https://git-scm.com/download/win, then run this again.' }
  winget install --id Git.Git -e --source winget; Check 'Installing Git'; Refresh-Path
}
if (-not (Has claude)) { Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression; Refresh-Path }

Write-Host "==> Installing to $dest"
# Close a running copy so its files can be replaced; unfinished jobs resume on next launch.
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
  Where-Object { $_.CommandLine -like "*$dest*server.py*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
New-Item -ItemType Directory -Force $dest | Out-Null
Copy-Item "$here\app\server.py", "$here\app\index.html", "$here\windows\icon.ico" $dest -Force
uv venv -q --allow-existing --python 3.12 "$dest\.venv"; Check 'Creating the Python environment'
$py = "$dest\.venv\Scripts\python.exe"
uv pip install -q --python $py -r "$here\app\requirements.txt"; Check 'Installing packages'

Write-Host '==> Downloading the Whisper model (about 1.6 GB, first time only)'
& $py -c "from faster_whisper import WhisperModel; WhisperModel('large-v3-turbo', device='cpu', compute_type='int8')"; Check 'Downloading the model'

$shell = New-Object -ComObject WScript.Shell
foreach ($dir in [Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop')) {
  $lnk = $shell.CreateShortcut((Join-Path $dir 'Lecture Summariser.lnk'))
  $lnk.TargetPath = "$dest\.venv\Scripts\pythonw.exe"
  $lnk.Arguments = "-X utf8 `"$dest\server.py`""
  $lnk.WorkingDirectory = $dest
  $lnk.IconLocation = "$dest\icon.ico"
  $lnk.Description = 'Record lectures and turn them into notes'
  $lnk.Save()
}

if (-not $env:LS_SKIP_LOGIN) {
  claude auth status | Out-Null  # stderr isn't redirected: Windows PowerShell 5.1 would turn it into a terminating error
  if ($LASTEXITCODE -ne 0) { Write-Host '==> Sign in to Claude (your claude.ai account writes the notes)'; claude auth login }
}
Write-Host '==> Done. Opening Lecture Summariser (also in the Start menu and on your Desktop).'
if (-not $env:LS_NO_OPEN) { Start-Process "$dest\.venv\Scripts\pythonw.exe" -ArgumentList "-X utf8 `"$dest\server.py`"" -WorkingDirectory $dest }
