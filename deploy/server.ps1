<#
Run the Parla bot on its server (AWS or Oracle, Ubuntu 24.04), from the bot folder on your PC (Windows PowerShell):

  powershell -ExecutionPolicy Bypass -File deploy\server.ps1 setup -Ip <server public IP> -Key <path to the .key file>
  powershell -ExecutionPolicy Bypass -File deploy\server.ps1 move
  powershell -ExecutionPolicy Bypass -File deploy\server.ps1 status

  setup     once: prepares the server (GitHub deploy key, code, Python, tests, ngrok). The PC bot keeps running.
  move      stops the bot on this PC, copies .env, knowledge\Pages and the chat database, starts it on the server.
  status    the server bot's health, public address, memory and last backup.
  update    after you push code from VS Code: the server pulls it, runs the tests and restarts.
  settings  after you edit .env.moved-to-server on this PC: copies it to the server as .env and restarts.
  pages     after you change knowledge\Pages: copies them again and restarts.
  logs      the server bot's live log (Ctrl+C to stop watching).
  backup    downloads a copy of the server's chat database to data\server-backups\.
  back      moves the bot back to this PC (server stopped, chat database copied back).

-Ip and -Key are needed once; they are remembered in .server.json (kept out of git).
See docs\HOSTING.md, option C.
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet('setup', 'move', 'status', 'update', 'settings', 'pages', 'logs', 'backup', 'back')]
    [string]$Command = 'status',
    [string]$Ip,
    [string]$Key,
    [string]$User = 'ubuntu',
    [switch]$Force   # move/update even with uncommitted or unpushed code on this PC
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$ConfigFile = Join-Path $Root '.server.json'
$Script = 'bash ~/parla-sales-bot/deploy/server_setup.sh'
$MovedEnv = Join-Path $Root '.env.moved-to-server'

function Say([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }
function Note([string]$Text) { Write-Host "  $Text" }
function Warn([string]$Text) { Write-Host "  WARNING: $Text" -ForegroundColor Yellow }
function Fail([string]$Text) { Write-Host ''; Write-Host "ERROR: $Text" -ForegroundColor Red; exit 1 }

# ------------------------------------------------------------------ server address and key
if (-not (Test-Path (Join-Path $Root 'app\main.py'))) { Fail "run this from the bot folder (the one with app\ and .env)" }
if (-not (Get-Command ssh -ErrorAction SilentlyContinue)) {
    Fail "ssh is missing: Windows Settings > System > Optional features > Add a feature > OpenSSH Client"
}
$cfg = $null
if (Test-Path $ConfigFile) { $cfg = Get-Content $ConfigFile -Raw | ConvertFrom-Json }
if (-not $Ip -and $cfg) { $Ip = $cfg.ip }
if (-not $Key -and $cfg) { $Key = $cfg.key }
if ($cfg -and $cfg.user -and -not $PSBoundParameters.ContainsKey('User')) { $User = $cfg.user }
if (-not $Ip -or -not $Key) { Fail "first time: add -Ip <the server's public IP> -Key <path to the server's private key file (.pem or .key)>" }
if (-not (Test-Path $Key)) { Fail "key file not found: $Key" }
$Key = (Resolve-Path $Key).Path
@{ ip = $Ip; key = $Key; user = $User } | ConvertTo-Json | Set-Content $ConfigFile -Encoding UTF8
if ($Command -in @('setup', 'move', 'update') -and -not (Get-Command git -ErrorAction SilentlyContinue)) {
    Fail "git not found: install Git for Windows (git-scm.com), or run this from VS Code's terminal"
}

# OpenSSH refuses a private key that other Windows users may read ("UNPROTECTED PRIVATE KEY FILE").
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls $Key /inheritance:r /grant:r "${me}:(R)" | Out-Null

$Target = "$User@$Ip"
$SshOpts = @('-i', $Key, '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=30')

function Remote([string]$Cmd, [switch]$Tty) {
    # Runs a command on the server; its output goes straight to this window.
    $a = @()
    if ($Tty) { $a += '-t' }
    $a += $SshOpts
    $a += @($Target, $Cmd)
    & ssh @a
    if ($LASTEXITCODE -ne 0) { Fail "the server command failed (exit $LASTEXITCODE): $Cmd" }
}

function RemoteOutput([string]$Cmd) {
    # Runs a command on the server and returns what it printed.
    $out = & ssh @SshOpts $Target $Cmd
    if ($LASTEXITCODE -ne 0) { Fail "the server command failed (exit $LASTEXITCODE): $Cmd" }
    return (($out | Out-String).Trim())
}

function Upload([string]$Local, [string]$RemotePath, [switch]$Recurse) {
    $a = @('-q', '-i', $Key, '-o', 'StrictHostKeyChecking=accept-new')
    if ($Recurse) { $a += '-r' }
    & scp @a $Local "${Target}:$RemotePath"
    if ($LASTEXITCODE -ne 0) { Fail "copying $Local to the server failed" }
}

function Download([string]$RemotePath, [string]$Local) {
    & scp -q -i $Key -o StrictHostKeyChecking=accept-new "${Target}:$RemotePath" $Local
    if ($LASTEXITCODE -ne 0) { Fail "copying $RemotePath from the server failed" }
}

# ------------------------------------------------------------------ this PC's code and bot
function Branch { return ((& git rev-parse --abbrev-ref HEAD) | Out-String).Trim() }

function RepoSlug {
    $url = ((& git remote get-url origin) | Out-String).Trim()
    if ($url -match 'github\.com[:/](.+?)(\.git)?$') { return $Matches[1] }
    Fail "origin is not a GitHub address: $url"
}

function Assert-CodeOnGitHub {
    # The server takes the code from GitHub, so what runs here must be committed and pushed first.
    $branch = Branch
    & git fetch -q origin $branch
    if ($LASTEXITCODE -ne 0) { Fail "git fetch failed: is this PC online?" }
    $dirty = (& git status --porcelain --untracked-files=no) | Out-String
    $ahead = ((& git rev-list --count "origin/$branch..HEAD") | Out-String).Trim()
    if ($dirty.Trim() -or $ahead -ne '0') {
        if ($dirty.Trim()) { Note "Not committed:"; Write-Host $dirty }
        if ($ahead -ne '0') { Note "$ahead commit(s) on '$branch' not pushed to GitHub" }
        if ($Force) { Warn "continuing anyway (-Force): the server runs what is on GitHub, not these changes" }
        else { Fail "commit and push in VS Code (Source Control > Commit, then Sync), then run this again" }
    }
}

function Find-PcBot {
    $all = Get-CimInstance Win32_Process
    return @{
        bats  = @($all | Where-Object { $_.Name -eq 'cmd.exe' -and $_.CommandLine -match 'Parla' -and $_.CommandLine -match '\.bat' })
        bots  = @($all | Where-Object { $_.CommandLine -match 'uvicorn' -and $_.CommandLine -match 'app\.main' })
        ngrok = @($all | Where-Object { $_.Name -eq 'ngrok.exe' })
    }
}

function Stop-PcBot {
    $found = Find-PcBot
    foreach ($group in @('bats', 'bots', 'ngrok')) {  # the .bat first, so it can't start the bot again
        foreach ($p in $found[$group]) {
            Note "stopping $($p.Name) (pid $($p.ProcessId))"
            Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Seconds 3
    $left = Find-PcBot
    if ($left.bots.Count -or $left.ngrok.Count) { Fail "the bot or ngrok is still running on this PC: close their windows, then run move again" }
    if (-not ($found.bots.Count + $found.ngrok.Count)) { Note "the bot was not running on this PC" }
}

function PcBats { return @(Get-ChildItem -Path $Root -Filter '*.bat' -File | Where-Object { $_.Name -match 'Parla' }) }

function Upload-Pages {
    # Relative paths on purpose: scp can read "E:\..." as a server called "E".
    $pages = @(Get-ChildItem -Path (Join-Path $Root 'knowledge') -Directory | Where-Object { $_.Name -eq 'pages' })
    if (-not $pages) { Warn "knowledge\Pages not found: 'send pages' taps will go to a person"; return }
    foreach ($p in $pages) { Upload "knowledge\$($p.Name)" 'parla-sales-bot/knowledge/' -Recurse; Note "copied knowledge\$($p.Name)" }
}

# ------------------------------------------------------------------ commands
switch ($Command) {

    'setup' {
        # No double quotes inside commands sent to the server: Windows PowerShell 5.1 passes them on broken.
        Say "Connecting to $Target"
        Remote 'echo connected to $(hostname), $(uname -m), $(. /etc/os-release; echo $PRETTY_NAME)'

        $branch = Branch
        $slug = RepoSlug
        Assert-CodeOnGitHub
        $ErrorActionPreference = 'Continue'  # PowerShell 5.1 would stop on git's message for a missing file
        & git cat-file -e "origin/${branch}:deploy/server_setup.sh" 2>$null
        $onGitHub = ($LASTEXITCODE -eq 0)
        $ErrorActionPreference = 'Stop'
        if (-not $onGitHub) { Fail "deploy/server_setup.sh is not on GitHub's '$branch' yet: commit and push it first" }

        Say "GitHub deploy key (lets the server read the private repo, nothing else)"
        $pub = RemoteOutput 'test -f ~/.ssh/github || ssh-keygen -q -t ed25519 -N '''' -C parla-server -f ~/.ssh/github; cat ~/.ssh/github.pub'
        $check = 'ssh -i ~/.ssh/github -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -T git@github.com 2>&1 || true'
        $tries = 0
        while (-not ((RemoteOutput $check) -match 'successfully authenticated')) {
            $tries += 1
            if ($tries -gt 3) { Fail "GitHub still refuses the server's key" }
            Set-Clipboard -Value $pub
            Note "The server's key is copied to your clipboard. In the GitHub page that opens:"
            Note "  Title: Parla server   Key: paste (Ctrl+V)   'Allow write access': leave it OFF   then Add key"
            Start-Process "https://github.com/$slug/settings/keys/new"
            Read-Host "  Press Enter after adding the key" | Out-Null
        }
        Note "GitHub accepts the server's key"

        Say "Getting the code (branch $branch)"
        $git = 'set -e; if [ ! -d ~/parla-sales-bot/.git ]; then GIT_SSH_COMMAND=''ssh -i $HOME/.ssh/github -o IdentitiesOnly=yes'' git clone -q -b BRANCH git@github.com:SLUG.git ~/parla-sales-bot; fi; cd ~/parla-sales-bot; git config core.sshCommand ''ssh -i $HOME/.ssh/github -o IdentitiesOnly=yes''; git fetch -q origin; git checkout -q BRANCH; git pull -q --ff-only; echo server code: $(git log -1 --oneline)'
        Remote ($git.Replace('BRANCH', $branch).Replace('SLUG', $slug))

        Say "Installing (takes a few minutes; it asks for your ngrok token once)"
        Note "ngrok token: https://dashboard.ngrok.com/get-started/your-authtoken (the same account as this PC)"
        Remote "$Script install" -Tty

        Say "Server ready. The PC is still the live bot."
        Note "When you want to switch: powershell -ExecutionPolicy Bypass -File deploy\server.ps1 move"
    }

    'move' {
        if (-not (Test-Path (Join-Path $Root '.env'))) {
            if (Test-Path $MovedEnv) { Fail "already moved: the bot runs on the server. 'status' shows it; 'back' returns it to this PC" }
            Fail ".env not found in $Root"
        }
        $db = 'data\bot.sqlite3'  # relative: see Upload-Pages
        if (-not (Test-Path $db)) { Fail "data\bot.sqlite3 not found: is this the folder the bot runs from?" }
        $ready = RemoteOutput 'test -x ~/parla-sales-bot/.venv/bin/python && echo yes || echo no'
        if ($ready -ne 'yes') { Fail "the server is not set up yet: run setup first" }
        Assert-CodeOnGitHub
        $branch = Branch
        $here = ((& git rev-parse --short HEAD) | Out-String).Trim()

        Write-Host ''
        Write-Host "This stops the bot on this PC and starts it on the server ($Ip)." -ForegroundColor Yellow
        Write-Host "Customers wait about a minute; anything missed is answered by the catch-up." -ForegroundColor Yellow
        if ((Read-Host "Type yes to continue") -ne 'yes') { Fail "nothing changed" }

        Say "Server: same code as this PC ($branch $here)"
        $sync = 'set -e; cd ~/parla-sales-bot; git fetch -q origin; git checkout -q BRANCH; git pull -q --ff-only; .venv/bin/pip install -q -r requirements.txt; git rev-parse --short HEAD'
        $there = RemoteOutput ($sync.Replace('BRANCH', $branch))
        $there = ($there -split "`n")[-1].Trim()
        if ($there -ne $here) { Warn "the server has $there, this PC has $here" } else { Note "both on $here" }
        Remote "$Script stop"

        Say "Stopping the bot on this PC"
        Stop-PcBot
        Note "If anything below stops with an error, the PC's files are untouched: start the PC bot as usual."

        Say "Copying settings, sample pages and the chat database"
        Upload '.env' 'parla-sales-bot/.env'
        Note "copied .env"
        Upload-Pages
        Remote 'cd ~/parla-sales-bot/data && for f in bot.sqlite3 bot.sqlite3-journal; do [ -f $f ] && mv $f $f.before-move-$(date +%Y%m%d-%H%M%S); done; true'
        Upload $db 'parla-sales-bot/data/bot.sqlite3'
        $journal = "$db-journal"
        if (Test-Path $journal) { Upload $journal 'parla-sales-bot/data/bot.sqlite3-journal' }
        Note "copied data\bot.sqlite3 ($([math]::Round((Get-Item $db).Length / 1KB)) KB)"

        Say "Making sure this PC can't answer customers too"
        Rename-Item -Path (Join-Path $Root '.env') -NewName '.env.moved-to-server'
        Note ".env -> .env.moved-to-server (without .env the PC bot can only run as a dry run)"
        foreach ($bat in PcBats) {
            Rename-Item -Path $bat.FullName -NewName "$($bat.Name).moved-to-server"
            Note "$($bat.Name) -> $($bat.Name).moved-to-server"
        }

        Say "Starting on the server"
        & ssh @SshOpts $Target "$Script start"
        if ($LASTEXITCODE -ne 0) {
            Write-Host ''
            Write-Host "The server did not start cleanly (see above). To put the bot back on this PC now:" -ForegroundColor Red
            Write-Host "  powershell -ExecutionPolicy Bypass -File deploy\server.ps1 back" -ForegroundColor Red
            exit 1
        }

        Say "Done: the bot runs on the server"
        Note "Meta's settings don't change: the server uses the same ngrok address as this PC did."
        Note "Test: send the Page a message from a test account, then run 'status' (and 'logs' to watch)."
        Note "You can turn this PC off. Don't start the bot here again; 'back' does that properly."
    }

    'status' { Remote "$Script status" }

    'update' {
        Assert-CodeOnGitHub
        Remote "$Script update"
    }

    'settings' {
        if (-not (Test-Path $MovedEnv)) { Fail ".env.moved-to-server not found: run move first (before that, the PC's .env is the live one)" }
        Remote 'cp ~/parla-sales-bot/.env ~/parla-sales-bot/.env.before-$(date +%Y%m%d-%H%M%S)'
        Upload '.env.moved-to-server' 'parla-sales-bot/.env'
        Remote "sudo systemctl restart parla-bot && sleep 4 && $Script status"
    }

    'pages' {
        Upload-Pages
        Remote "sudo systemctl restart parla-bot && sleep 4 && $Script status"
    }

    'logs' {
        Note "Ctrl+C stops watching (the bot keeps running)"
        & ssh -t @SshOpts $Target 'sudo journalctl -u parla-bot -n 80 -f --no-pager'
    }

    'backup' {
        New-Item -ItemType Directory -Force -Path 'data\server-backups' | Out-Null
        $file = "data\server-backups\bot-{0}.sqlite3" -f (Get-Date -Format 'yyyy-MM-dd_HHmm')
        Remote "$Script backup ~/backups/download.sqlite3"
        Download 'backups/download.sqlite3' $file
        Note "saved $file"
    }

    'back' {
        if (-not (Test-Path $MovedEnv)) { Fail ".env.moved-to-server not found: the bot was not moved with this script" }
        Write-Host "This stops the bot on the server and brings it back to this PC." -ForegroundColor Yellow
        if ((Read-Host "Type yes to continue") -ne 'yes') { Fail "nothing changed" }

        Say "Stopping the server bot and copying the chat database back"
        Remote "$Script stop"
        Remote "$Script backup ~/backups/for-pc.sqlite3"
        $db = 'data\bot.sqlite3'
        if (Test-Path $db) { Move-Item $db ("$db.before-back-{0}" -f (Get-Date -Format 'yyyyMMdd-HHmmss')) }
        Download 'backups/for-pc.sqlite3' $db
        Note "data\bot.sqlite3 now holds the server's chats"

        Say "Restoring this PC's files"
        Rename-Item -Path $MovedEnv -NewName '.env'
        Note ".env.moved-to-server -> .env"
        foreach ($bat in @(Get-ChildItem -Path $Root -Filter '*.bat.moved-to-server' -File)) {
            $name = $bat.Name -replace '\.moved-to-server$', ''
            Rename-Item -Path $bat.FullName -NewName $name
            Note "$($bat.Name) -> $name"
        }
        Say "Back on the PC: start it the usual way (Restart Parla bot.bat). Meta's settings don't change."
    }
}
