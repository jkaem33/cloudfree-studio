# Creates, restores or removes the encrypted workspace of the Enterprise mode on Windows. Needs an administrator.
#
# Create and Restore are started by modes_windows.py through the elevation prompt of Windows, in a window of their
# own. The passphrase is asked for here and goes only to BitLocker: it is in no command line, no file, no variable of
# the environment.
#
# Remove is for a person who uninstalls Studio, in a PowerShell window opened as administrator:
#   powershell -ExecutionPolicy Bypass -File enterprise-setup.ps1 -Action Remove
# It detaches the workspace and removes the tasks and their script. The encrypted file stays, and its place is
# printed. Only with -DeleteWorkspace and a word typed by the person is it deleted, too.
#
# What is set up, for one user, below %ProgramData%\Cloudfree Studio\Enterprise\<SID of the user>:
#   Workspace.vhdx   virtual disk that grows up to 160 GB, NTFS, BitLocker XTS-AES 256, only a passphrase opens it
#   tasks.ps1        attaches, locks and detaches exactly this one file
#   state.json       what the last task did
# and three scheduled tasks that run tasks.ps1 as SYSTEM. The user may start them, but not change them. One of them,
# Eject, also runs by itself when the user signs out.
#
# Why this is no way to more rights for the user: SYSTEM acts only on files in this folder, only administrators can
# write to it, and the tasks take no input. The user may delete the workspace, but put nothing in its place.
#
# Exit codes: 0 done, 2 cancelled, 4 this Windows cannot create a BitLocker volume, 1 anything else.
# ASCII only and Windows PowerShell 5.1.

param(
    [ValidateSet('Create', 'Restore', 'Remove')][string]$Action = 'Create',
    [string]$UserSid = '',
    [string]$ContainerSid = '',
    [ValidateSet('', 'en', 'de')][string]$Language = '',
    [string]$Source = '',
    [switch]$DeleteWorkspace
)

Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
# Only the modules of Windows: this variable can name folders of the user.
$env:PSModulePath = Join-Path $PSHOME 'Modules'
if (-not $Language) { $Language = if ((Get-UICulture).TwoLetterISOLanguageName -eq 'de') { 'de' } else { 'en' } }

$MaximumMB = 163840
$MinimumLength = 16
$TaskPath = '\Cloudfree Studio\'
$TaskNames = @('Attach', 'Detach', 'Eject')
$ReadOnly = '0x1200a9'            # read and execute
$ReadDelete = '0x1300a9'          # and delete: the user may move the workspace to the trash
$Modify = '0x1301bf'
$ReparsePoint = 0x400
$Trusted = @(
    'S-1-5-18', 'S-1-5-32-544',
    'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'   # SYSTEM, Administrators, TrustedInstaller
)
# DELETE, FILE_DELETE_CHILD, WRITE_DAC, WRITE_OWNER, GENERIC_ALL, GENERIC_WRITE: enough to exchange what is there
$Replace = 0x500D0040
$Change = 0x500D0156              # and every right to write or to add something

function Text([string]$English, [string]$German) {
    if ($Language -ne 'de') { return $English }
    $letters = @{ 'ae' = 0xE4; 'oe' = 0xF6; 'ue' = 0xFC; 'ss' = 0xDF }
    foreach ($key in $letters.Keys) { $German = $German.Replace("{$key}", [string][char]$letters[$key]) }
    return $German
}

# ---- folders -------------------------------------------------------------------------
function Assert-Private([string]$Path, [int]$Forbidden) {
    # A real folder that belongs to the administrators, and nobody else has one of the forbidden rights.
    $item = Get-Item -LiteralPath $Path -Force
    if (-not $item.PSIsContainer -or ([int]$item.Attributes -band $ReparsePoint)) { throw "Not a folder: $Path" }
    $acl = [IO.Directory]::GetAccessControl($Path)
    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
    if ($Trusted -notcontains $owner) { throw "Not owned by the administrators: $Path" }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -ne 'Allow') { continue }
        if ([int]$rule.PropagationFlags -band 2) { continue }      # InheritOnly: not for the folder itself
        if ($Trusted -contains $rule.IdentityReference.Value) { continue }
        if ([int]$rule.FileSystemRights -band $Forbidden) { throw "Others may change: $Path" }
    }
}

function New-Folder([string]$Path, [string]$Sddl, [int]$Forbidden) {
    if (-not (Test-Path -LiteralPath $Path)) {
        $security = New-Object Security.AccessControl.DirectorySecurity
        $security.SetSecurityDescriptorSddlForm($Sddl)
        [void][IO.Directory]::CreateDirectory($Path, $security)      # the folder never exists without its list
    }
    Assert-Private $Path $Forbidden
}

function Set-FileAccess([string]$Path, [string]$UserRights) {
    $security = New-Object Security.AccessControl.FileSecurity
    $security.SetSecurityDescriptorSddlForm("O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;$UserRights;;;$UserSid)")
    [IO.File]::SetAccessControl($Path, $security)
}

# ---- the passphrase ------------------------------------------------------------------
function Test-Same([Security.SecureString]$First, [Security.SecureString]$Second) {
    if ($First.Length -ne $Second.Length) { return $false }
    $a = $b = [IntPtr]::Zero
    try {
        $a = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($First)
        $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Second)
        for ($i = 0; $i -lt $First.Length * 2; $i += 2) {
            if ([Runtime.InteropServices.Marshal]::ReadInt16($a, $i) -ne
                [Runtime.InteropServices.Marshal]::ReadInt16($b, $i)) { return $false }
        }
        return $true
    } finally {
        if ($a -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($a) }
        if ($b -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
    }
}

function Read-Passphrase {
    Write-Host (Text 'Choose a passphrase with at least 16 characters. An empty line cancels.' `
        'W{ae}hle eine Passphrase mit mindestens 16 Zeichen. Eine leere Zeile bricht ab.')
    Write-Host (Text 'Nobody can restore it. Without it the workspace is lost.' `
        'Niemand kann sie wiederherstellen. Ohne sie ist der Arbeitsbereich verloren.') -ForegroundColor Yellow
    while ($true) {
        $first = Read-Host 'Passphrase' -AsSecureString
        if ($first.Length -eq 0) { return $null }
        if ($first.Length -lt $MinimumLength) {
            Write-Host (Text 'Too short: at least 16 characters.' 'Zu kurz: mindestens 16 Zeichen.')
            continue
        }
        $second = Read-Host (Text 'Repeat the passphrase' 'Passphrase wiederholen') -AsSecureString
        if (Test-Same $first $second) { return $first }
        Write-Host (Text 'The two do not match.' 'Die beiden stimmen nicht {ue}berein.')
    }
}

# ---- the virtual disk ----------------------------------------------------------------
function Get-DataPartition([string]$Image) {
    # Windows finds the volume of a disk that was just attached a moment later.
    for ($i = 0; $i -lt 50; $i++) {
        $found = @()
        $disk = Get-DiskImage -ImagePath $Image | Get-Disk -ErrorAction SilentlyContinue
        if ($disk) {
            $found = @(Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Where-Object { $_.Type -eq 'Basic' })
        }
        if ($found.Count -eq 1 -and $found[0].AccessPaths) { return $found[0] }
        Start-Sleep -Milliseconds 200
    }
    throw 'The virtual disk does not have exactly one volume'
}

function Get-VolumePath([string]$Image) {
    $paths = @((Get-DataPartition $Image).AccessPaths | Where-Object { $_ -like '\\?\Volume{*' })
    if ($paths.Count -ne 1) { throw 'The virtual disk has no volume' }
    return [string]$paths[0]
}

function New-Workspace([string]$Image, [Security.SecureString]$Passphrase) {
    # diskpart is part of every edition; New-VHD would need Hyper-V. It reads the code page of the console, so a
    # path with other characters could become a different one.
    if ($Image -match '[^\x20-\x7E]|"') { throw "Unexpected path: $Image" }
    $steps = Join-Path (Split-Path -Parent $Image) 'diskpart.txt'
    [IO.File]::WriteAllText($steps, "create vdisk file=`"$Image`" maximum=$MaximumMB type=expandable`r`n")
    try {
        $output = & (Join-Path ([Environment]::SystemDirectory) 'diskpart.exe') /s $steps
        if ($LASTEXITCODE -or -not (Test-Path -LiteralPath $Image)) { throw "diskpart: $($output -join ' ')" }
    } finally {
        Remove-Item -LiteralPath $steps -Force
    }
    Mount-DiskImage -ImagePath $Image -StorageType VHDX -NoDriveLetter | Out-Null
    $disk = Get-DiskImage -ImagePath $Image | Get-Disk
    if ($disk.PartitionStyle -ne 'RAW') { throw 'The new virtual disk is not empty' }
    Initialize-Disk -Number $disk.Number -PartitionStyle GPT
    $partition = New-Partition -DiskNumber $disk.Number -UseMaximumSize
    # Formatted before it gets a letter, so that Explorer does not offer to format it.
    $partition | Format-Volume -FileSystem NTFS -NewFileSystemLabel 'Cloudfree Studio' -Confirm:$false | Out-Null
    $partition | Add-PartitionAccessPath -AssignDriveLetter
    $letter = [string](Get-DataPartition $Image).DriveLetter
    if ($letter -notmatch '^[A-Za-z]$') { throw 'No free drive letter' }
    # Only this user, SYSTEM and the container of the server. An administrator could put himself on the list.
    $security = New-Object Security.AccessControl.DirectorySecurity
    $security.SetSecurityDescriptorSddlForm(
        "O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;$UserSid)(A;OICI;$Modify;;;$ContainerSid)")
    [IO.Directory]::SetAccessControl("${letter}:\", $security)

    Write-Host (Text 'Encrypting ...' 'Wird verschl{ue}sselt ...')
    Enable-BitLocker -MountPoint "${letter}:" -EncryptionMethod XtsAes256 -UsedSpaceOnly -PasswordProtector `
        -Password $Passphrase -WarningAction SilentlyContinue | Out-Null
    $end = (Get-Date).AddMinutes(10)
    do {
        Start-Sleep -Seconds 1
        $volume = Get-BitLockerVolume -MountPoint "${letter}:"
        $good = [string]$volume.VolumeStatus -eq 'FullyEncrypted' -and [string]$volume.ProtectionStatus -eq 'On'
    } while (-not $good -and (Get-Date) -lt $end)
    if (-not $good -or [string]$volume.EncryptionMethod -ne 'XtsAes256') {
        throw "BitLocker: $($volume.VolumeStatus), $($volume.ProtectionStatus), $($volume.EncryptionMethod)"
    }
    $kinds = @($volume.KeyProtector | ForEach-Object { [string]$_.KeyProtectorType })
    if ($kinds.Count -ne 1 -or $kinds[0] -ne 'Password') { throw "BitLocker has other keys, too: $($kinds -join ', ')" }
    Lock-BitLocker -MountPoint "${letter}:" -ForceDismount | Out-Null
}

function Read-Mark([IO.BinaryReader]$Reader, [int]$Length) {
    return [Text.Encoding]::ASCII.GetString($Reader.ReadBytes($Length))
}

function Get-Crc32c([byte[]]$Data) {
    [long]$value = 4294967295
    foreach ($byte in $Data) {
        $value = $value -bxor [long]$byte
        for ($bit = 0; $bit -lt 8; $bit++) {
            $low = $value -band 1
            $value = $value -shr 1
            if ($low) { $value = $value -bxor 2197175160 }
        }
    }
    return $value -bxor 4294967295
}

function Test-Closed($Stream, $Reader) {
    # Windows writes a waiting log into the file before it opens it, and that can add the name of a parent file.
    # [MS-VHDX]: two copies of the header with a CRC-32C, the valid one with the higher sequence number counts.
    $newest = $null
    $empty = $false
    foreach ($place in 0x10000, 0x20000) {
        [void]$Stream.Seek($place, 'Begin')
        $header = $Reader.ReadBytes(4096)
        if ($header.Length -ne 4096 -or [Text.Encoding]::ASCII.GetString($header, 0, 4) -cne 'head') { continue }
        [long]$checksum = [BitConverter]::ToUInt32($header, 4)
        [Array]::Clear($header, 4, 4)
        if ((Get-Crc32c $header) -ne $checksum) { continue }
        $number = [BitConverter]::ToUInt64($header, 8)
        $none = @($header[48..63] -ne 0).Count -eq 0  # LogGuid
        if ($null -eq $newest -or $number -gt $newest) {
            $newest = $number
            $empty = $none
        } elseif ($number -eq $newest) {
            $empty = $empty -and $none
        }
    }
    return $empty
}

function Test-Independent([string]$Image) {
    # A VHDX can name a parent file, and SYSTEM would open that as well.
    # [MS-VHDX]: region table (two copies), metadata table, file parameters with the bit HasParent.
    $region = [guid]'8b7ca206-4790-4b9a-b8fe-575f050f886e'
    $parameters = [guid]'caa16737-fa36-4d43-b3b6-33f0aa44e76b'
    $stream = [IO.File]::Open($Image, 'Open', 'Read', 'Read')
    $reader = New-Object IO.BinaryReader $stream
    $found = $false
    try {
        if ((Read-Mark $reader 8) -cne 'vhdxfile') { return $false }
        if (-not (Test-Closed $stream $reader)) { return $false }
        foreach ($table in 0x30000, 0x40000) {
            [void]$stream.Seek($table, 'Begin')
            if ((Read-Mark $reader 4) -cne 'regi') { continue }
            [void]$reader.ReadUInt32()
            $count = $reader.ReadUInt32()
            if ($count -gt 2047) { continue }
            for ($i = 0; $i -lt $count; $i++) {
                [void]$stream.Seek($table + 16 + 32 * $i, 'Begin')
                if ([guid]::new($reader.ReadBytes(16)) -ne $region) { continue }
                $start = $reader.ReadInt64()
                [void]$stream.Seek($start, 'Begin')
                if ((Read-Mark $reader 8) -cne 'metadata') { continue }
                [void]$reader.ReadUInt16()
                $items = $reader.ReadUInt16()
                for ($k = 0; $k -lt $items; $k++) {
                    [void]$stream.Seek($start + 32 + 32 * $k, 'Begin')
                    if ([guid]::new($reader.ReadBytes(16)) -ne $parameters) { continue }
                    [void]$stream.Seek($start + $reader.ReadUInt32() + 4, 'Begin')
                    if ($reader.ReadUInt32() -band 2) { return $false }
                    $found = $true
                }
            }
        }
        return $found
    } finally {
        $reader.Close()
    }
}

function Dismount-Quietly([string]$Image) {
    try {
        if ((Get-DiskImage -ImagePath $Image).Attached) { Dismount-DiskImage -ImagePath $Image | Out-Null }
    } catch {
        Write-Host $_.Exception.Message
    }
}

function Copy-Private([string]$From, [string]$To) {
    # The new file belongs to the administrators from its first moment: it may not be a backup at all.
    $security = New-Object Security.AccessControl.FileSecurity
    $security.SetSecurityDescriptorSddlForm('O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)')
    $target = $null
    $origin = [IO.File]::Open($From, 'Open', 'Read', 'Read')
    try {
        $target = [IO.FileStream]::new($To, [IO.FileMode]::CreateNew, [Security.AccessControl.FileSystemRights]::Write,
            [IO.FileShare]::None, 1048576, [IO.FileOptions]::None, $security)
        $origin.CopyTo($target, 1048576)
    } finally {
        if ($target) { $target.Close() }
        $origin.Close()
    }
}

function Restore-Workspace([string]$Image, [string]$From) {
    # First the copy into the folder of the administrators, then every check: nobody can exchange the file after that.
    $folder = Split-Path -Parent $Image
    if ((Test-Path -LiteralPath $Image) -and (Get-DiskImage -ImagePath $Image).Attached) { throw 'The workspace is still open' }
    $incoming = Join-Path $folder ('Incoming-' + [guid]::NewGuid().ToString('N') + '.vhdx')
    try {
        Write-Host (Text 'Copying the backup ...' 'Die Sicherung wird kopiert ...')
        Write-Host $From
        Copy-Private $From $incoming
        if ((Get-FileHash -LiteralPath $From -Algorithm SHA256).Hash -ne
            (Get-FileHash -LiteralPath $incoming -Algorithm SHA256).Hash) { throw 'The copy is not the same' }
        if (-not (Test-Independent $incoming)) { throw 'Not a backup of the workspace' }
        Mount-DiskImage -ImagePath $incoming -StorageType VHDX -Access ReadOnly -NoDriveLetter | Out-Null
        $status = [string](Get-BitLockerVolume -MountPoint (Get-VolumePath $incoming)).LockStatus
        Dismount-DiskImage -ImagePath $incoming | Out-Null
        if ($status -ne 'Locked') { throw 'The backup is not encrypted' }
        # The retention period counts from the first day of the content.
        [IO.File]::SetCreationTimeUtc($incoming, [IO.File]::GetCreationTimeUtc($From))
        Set-FileAccess $incoming $ReadDelete
        if (Test-Path -LiteralPath $Image) {
            [IO.File]::Move($Image, (Join-Path $folder ('Replaced-' + (Get-Date -Format 'yyyy-MM-dd-HHmmss') + '.vhdx')))
        }
        [IO.File]::Move($incoming, $Image)
    } finally {
        if (Test-Path -LiteralPath $incoming) {      # only the copy made above
            Dismount-Quietly $incoming
            Remove-Item -LiteralPath $incoming -Force
        }
    }
}

# ---- the tasks of SYSTEM -------------------------------------------------------------
# Runs as SYSTEM. Takes only one of three words, and that word stands in the task, which the user cannot change.
$TaskScript = @'
param([ValidateSet('Attach', 'Detach', 'Eject')][string]$Action)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
$image = Join-Path $PSScriptRoot 'Workspace.vhdx'
$file = Join-Path $PSScriptRoot 'state.json'

function Get-DataPartition {
    # Windows finds the volume of a disk that was just attached a moment later.
    for ($i = 0; $i -lt 50; $i++) {
        $found = @()
        $disk = Get-DiskImage -ImagePath $image | Get-Disk -ErrorAction SilentlyContinue
        if ($disk) {
            $found = @(Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Where-Object { $_.Type -eq 'Basic' })
        }
        if ($found.Count -eq 1 -and $found[0].AccessPaths) { return $found[0] }
        Start-Sleep -Milliseconds 200
    }
    throw 'The virtual disk does not have exactly one volume'
}

function Read-Volume {
    $partition = Get-DataPartition
    $volume = Get-BitLockerVolume -MountPoint "$($partition.DriveLetter):"
    $state.letter = [string]$partition.DriveLetter
    $state.volume = [string]@($partition.AccessPaths | Where-Object { $_ -like '\\?\Volume{*' })[0]
    $state.lock = [string]$volume.LockStatus
    $state.protection = [string]$volume.ProtectionStatus
    $state.method = [string]$volume.EncryptionMethod
    $state.status = [string]$volume.VolumeStatus
}

function Mount-Workspace([bool]$Attached) {
    if (-not $Attached) { Mount-DiskImage -ImagePath $image -StorageType VHDX -NoDriveLetter | Out-Null }
    try {
        if ([string](Get-DataPartition).DriveLetter -notmatch '^[A-Za-z]$') {
            Get-DataPartition | Add-PartitionAccessPath -AssignDriveLetter
        }
        if ([string](Get-DataPartition).DriveLetter -notmatch '^[A-Za-z]$') { throw 'No free drive letter' }
        Read-Volume
        if (-not $Attached -and $state.lock -eq 'Unlocked' -and $state.protection -eq 'On') {
            # Somebody told Windows to open it by itself. The workspace always asks.
            try { Disable-BitLockerAutoUnlock -MountPoint "$($state.letter):" | Out-Null } catch { }
            Lock-BitLocker -MountPoint "$($state.letter):" -ForceDismount | Out-Null
            Read-Volume
        }
        if ($state.lock -ne 'Locked' -and $state.protection -ne 'On') { throw 'The workspace is not encrypted' }
    } catch {
        Dismount-DiskImage -ImagePath $image | Out-Null
        throw
    }
}

function Dismount-Workspace([bool]$Force) {
    try {
        $letter = [string](Get-DataPartition).DriveLetter
        if ([string](Get-BitLockerVolume -MountPoint "${letter}:").LockStatus -ne 'Locked') {
            Lock-BitLocker -MountPoint "${letter}:" -ForceDismount:$Force | Out-Null      # fails while a file is open
        }
        if ([string](Get-BitLockerVolume -MountPoint "${letter}:").LockStatus -ne 'Locked') { throw 'Still in use' }
    } catch {
        if (-not $Force) { throw }
        $state.error = $_.Exception.Message
    }
    Dismount-DiskImage -ImagePath $image | Out-Null
}

$state = [ordered]@{ seq = 1; action = $Action; ok = $false; error = ''; letter = ''; volume = ''
                     lock = ''; protection = ''; method = ''; status = '' }
# One task at a time.
$gate = $null
for ($i = 0; $i -lt 150 -and -not $gate; $i++) {
    try { $gate = [IO.File]::Open((Join-Path $PSScriptRoot 'tasks.lock'), 'OpenOrCreate', 'ReadWrite', 'None') }
    catch { Start-Sleep -Milliseconds 200 }
}
if (-not $gate) { exit 1 }
try {
    # Always a higher number than before, also if the old one cannot be read
    $state.seq = [long]([DateTime]::UtcNow - [DateTime]'2020-01-01').TotalSeconds
    try { $state.seq = [Math]::Max($state.seq, 1 + [long](Get-Content -LiteralPath $file -Raw | ConvertFrom-Json).seq) } catch { }
    try {
        $item = Get-Item -LiteralPath $image -Force
        if ([int]$item.Attributes -band 0x400) { throw 'The workspace is a link' }
        $attached = [bool](Get-DiskImage -ImagePath $image).Attached
        if ($Action -eq 'Attach') {
            Mount-Workspace $attached
            $state.ok = $true
        } else {
            if ($attached) { Dismount-Workspace ($Action -eq 'Eject') }
            $state.ok = -not (Get-DiskImage -ImagePath $image).Attached
        }
    } catch {
        $state.ok = $false
        $state.error = $_.Exception.Message
    }
    [IO.File]::WriteAllText("$file.new", ($state | ConvertTo-Json -Compress))
    for ($i = 0; ; $i++) {      # Studio may be reading the old one right now
        try { Move-Item -LiteralPath "$file.new" -Destination $file -Force; break }
        catch { if ($i -ge 50) { throw }; Start-Sleep -Milliseconds 100 }
    }
} finally {
    $gate.Close()
}
if (-not $state.ok) { exit 1 }
'@

function Register-Tasks([string]$Folder) {
    $script = Join-Path $Folder 'tasks.ps1'
    [IO.File]::WriteAllText($script, $TaskScript, [Text.Encoding]::ASCII)
    Set-FileAccess $script $ReadOnly
    $shell = Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
    $principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances Queue -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    # When the user signs out, everything of Studio in that session ends at once, but the drive belongs to SYSTEM and
    # would stay unlocked. Winlogon writes event 7002 for every sign-out.
    $class = Get-CimClass -Namespace 'Root/Microsoft/Windows/TaskScheduler' -ClassName 'MSFT_TaskEventTrigger'
    $signOut = New-CimInstance -CimClass $class -ClientOnly
    $signOut.Enabled = $true
    $signOut.Subscription = "<QueryList><Query Id='0' Path='System'><Select Path='System'>" +
        "*[System[Provider[@Name='Microsoft-Windows-Winlogon'] and EventID=7002] and " +
        "EventData[Data[@Name='UserSid']='$UserSid']]</Select></Query></QueryList>"
    $service = New-Object -ComObject 'Schedule.Service'
    $service.Connect()
    foreach ($name in $TaskNames) {
        $argument = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$script`" -Action $name"
        $task = New-ScheduledTaskAction -Execute $shell -Argument $argument
        $trigger = @{}
        if ($name -eq 'Eject') { $trigger = @{ Trigger = $signOut } }
        Register-ScheduledTask -TaskPath $TaskPath -TaskName "$name-$UserSid" -Action $task -Principal $principal `
            -Settings $settings @trigger -Force | Out-Null
        # The user may read and start it, nothing else. 0x10 = TASK_DONT_ADD_PRINCIPAL_ACE
        $registered = $service.GetFolder($TaskPath.TrimEnd('\')).GetTask("$name-$UserSid")
        $registered.SetSecurityDescriptor("O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;GRGX;;;$UserSid)", 0x10)
    }
}

# ---- remove --------------------------------------------------------------------------
function Remove-Setup([string]$Folder, [string]$Image) {
    if ((Test-Path -LiteralPath $Image) -and (Get-DiskImage -ImagePath $Image).Attached) {
        $volume = Get-BitLockerVolume -MountPoint (Get-VolumePath $Image)
        if ([string]$volume.LockStatus -ne 'Locked') {
            try { $volume | Lock-BitLocker | Out-Null } catch {      # without force: an open file must not lose anything
                throw (Text 'The workspace is in use. Quit Studio and try again.' `
                    'Der Arbeitsbereich wird benutzt. Beende Studio und versuche es noch einmal.')
            }
        }
        Dismount-DiskImage -ImagePath $Image | Out-Null
        if ((Get-DiskImage -ImagePath $Image).Attached) { throw 'The workspace is still open' }
    }
    foreach ($name in $TaskNames) {
        Get-ScheduledTask -TaskPath $TaskPath -TaskName "$name-$UserSid" -ErrorAction SilentlyContinue |
            Unregister-ScheduledTask -Confirm:$false
    }
    foreach ($name in 'tasks.ps1', 'tasks.lock', 'state.json', 'state.json.new') {
        $path = Join-Path $Folder $name
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
    }
    Write-Host (Text 'The scheduled tasks and their script are removed.' 'Die geplanten Aufgaben und ihr Skript sind entfernt.')

    $files = @(Get-ChildItem -LiteralPath $Folder -Filter '*.vhdx' -File -Force)
    if ($files.Count -and $DeleteWorkspace) {
        Write-Host (Text 'These encrypted files are deleted for good, with all chats and pictures in them:' `
            'Diese verschl{ue}sselten Dateien werden endg{ue}ltig gel{oe}scht, mit allen Chats und Bildern darin:') -ForegroundColor Yellow
        $files | ForEach-Object { Write-Host "  $($_.FullName)" }
        $word = Text 'DELETE' 'L{oe}schen'
        $typed = Read-Host (Text "Type $word to confirm" "Zur Best{ae}tigung $word eingeben")
        if ($typed -ceq $word) {
            $files | ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
            $files = @()
            Write-Host (Text 'Deleted.' 'Gel{oe}scht.')
        } else {
            Write-Host (Text 'Nothing was deleted.' 'Es wurde nichts gel{oe}scht.')
        }
    }
    if ($files.Count) {
        Write-Host (Text 'The encrypted workspace is still here:' 'Der verschl{ue}sselte Arbeitsbereich liegt weiter hier:')
        $files | ForEach-Object { Write-Host "  $($_.FullName)" }
    } elseif (-not @(Get-ChildItem -LiteralPath $Folder -Force).Count) {
        Remove-Item -LiteralPath $Folder -Force      # empty
    }
}

# ---- main ----------------------------------------------------------------------------
$code = 1
try {
    $current = [Security.Principal.WindowsIdentity]::GetCurrent()
    $administrator = [Security.Principal.WindowsBuiltInRole]::Administrator
    if (-not (New-Object Security.Principal.WindowsPrincipal $current).IsInRole($administrator)) {
        throw (Text 'Open PowerShell as administrator and start this again.' `
            '{OE}ffne PowerShell als Administrator und starte das noch einmal.'.Replace('{OE}', [string][char]0xD6))
    }
    if (-not $UserSid -and $Action -eq 'Remove') { $UserSid = $current.User.Value }
    if ($UserSid -notmatch '^S-1-(5-21|12-1)(-[0-9]{1,10}){4}$') { throw 'UserSid' }

    $data = [Environment]::GetFolderPath('CommonApplicationData')
    $parent = Join-Path $data 'Cloudfree Studio\Enterprise'
    $folder = Join-Path $parent $UserSid
    $image = Join-Path $folder 'Workspace.vhdx'

    if ($Action -eq 'Remove') {
        if (-not (Test-Path -LiteralPath $folder)) {
            # An administrator with an account of his own has to say whose workspace he means.
            Write-Host (Text 'No Enterprise workspace for this account. Others on this computer (-UserSid):' `
                'Kein Enterprise-Arbeitsbereich f{ue}r dieses Konto. Andere auf diesem Computer (-UserSid):')
            Get-ChildItem -LiteralPath $parent -Directory -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $($_.Name)" }
            exit 1
        }
        Assert-Private $folder $Change
        Remove-Setup $folder $image
        exit 0
    }

    if ($ContainerSid -notmatch '^S-1-15-2(-[0-9]{1,10}){7}$') { throw 'ContainerSid' }
    $edition = [string](Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID
    if ($edition -like 'Core*' -or -not (Get-Command Enable-BitLocker -ErrorAction SilentlyContinue)) {
        Write-Host (Text 'This edition of Windows cannot create a BitLocker volume.' `
            'Diese Windows-Edition kann kein BitLocker-Laufwerk anlegen.')
        exit 4
    }
    $user = $UserSid
    try { $user = (New-Object Security.Principal.SecurityIdentifier $UserSid).Translate([Security.Principal.NTAccount]).Value } catch { }
    Write-Host "Cloudfree Studio Enterprise - $user"

    $common = "O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;$ReadOnly;;;BU)"
    New-Folder (Join-Path $data 'Cloudfree Studio') $common $Replace
    New-Folder $parent $common $Replace
    New-Folder $folder "O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;$ReadOnly;;;$UserSid)" $Change

    if ($Action -eq 'Restore') {
        if (-not [IO.File]::Exists($Source)) { throw "Not found: $Source" }
        Restore-Workspace $image $Source
    } elseif (-not (Test-Path -LiteralPath $image)) {
        $passphrase = Read-Passphrase
        if (-not $passphrase) { exit 2 }
        $work = Join-Path $folder ('New-' + [guid]::NewGuid().ToString('N') + '.vhdx')
        try {
            New-Workspace $work $passphrase
            Dismount-DiskImage -ImagePath $work | Out-Null
            Set-FileAccess $work $ReadDelete
            [IO.File]::Move($work, $image)      # only a finished workspace gets the name
        } finally {
            $passphrase.Dispose()
            if (Test-Path -LiteralPath $work) {      # only the unfinished file made above
                Dismount-Quietly $work
                Remove-Item -LiteralPath $work -Force
            }
        }
    }
    Register-Tasks $folder
    Write-Host (Text 'Done.' 'Fertig.')
    $code = 0
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    if ($Action -ne 'Remove') { [void](Read-Host (Text 'Press Enter to close' 'Zum Schlie{ss}en Enter dr{ue}cken')) }
}
exit $code
