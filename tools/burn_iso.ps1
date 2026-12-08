# Записать ISO-образ диска-ключа на болванку CD-R средствами Windows (IMAPI2), без сторонних программ.
#   powershell -ExecutionPolicy Bypass -File tools\burn_iso.ps1 -Iso "...\MGS1_DISC1.iso" -Drive G:
param(
    [Parameter(Mandatory = $true)][string]$Iso,
    [string]$Drive = ""
)
$ErrorActionPreference = "Stop"

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class IsoStream {
    [DllImport("shlwapi.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHCreateStreamOnFileEx(string file, uint mode, uint attrs, bool create, IntPtr template,
        [MarshalAs(UnmanagedType.Interface)] out object stream);
    public static object Open(string path) {
        object s;
        SHCreateStreamOnFileEx(path, 0x20 /* STGM_READ | STGM_SHARE_DENY_WRITE */, 0, false, IntPtr.Zero, out s);
        return s;
    }
}
"@

$master = New-Object -ComObject IMAPI2.MsftDiscMaster2
$recorder = $null
foreach ($id in $master) {
    $r = New-Object -ComObject IMAPI2.MsftDiscRecorder2
    $r.InitializeDiscRecorder($id)
    $paths = @($r.VolumePathNames)
    if (-not $Drive -or ($paths | Where-Object { $_ -like "$($Drive.TrimEnd('\'))*" })) { $recorder = $r; break }
}
if (-not $recorder) { throw "Не найден пишущий привод $Drive" }
Write-Host "Привод: $($recorder.VendorId.Trim()) $($recorder.ProductId.Trim()) ($(@($recorder.VolumePathNames) -join ', '))"

$format = New-Object -ComObject IMAPI2.MsftDiscFormat2Data
$format.Recorder = $recorder
$format.ClientName = "ShadowMoses"
# только что вставленный диск привод раскручивает несколько секунд — ждём до 30 с
$ready = $false
for ($i = 0; $i -lt 30 -and -not $ready; $i++) {
    try { $ready = $format.IsCurrentMediaSupported($recorder) } catch { $ready = $false }
    if (-not $ready) { Start-Sleep -Seconds 1 }
}
if (-not $ready) { throw "Диск в приводе не подходит для записи (или привод его не видит)" }
if (-not $format.MediaHeuristicallyBlank) { throw "Диск в приводе не пустой" }
$format.ForceMediaToBeClosed = $true   # закрыть диск: потом его читает любой привод

$stream = [IsoStream]::Open((Resolve-Path $Iso).Path)
Write-Host "Записываю $(Split-Path $Iso -Leaf)..."
$started = Get-Date
$format.Write($stream)
Write-Host ("Готово за {0:N0} с" -f ((Get-Date) - $started).TotalSeconds)
$recorder.EjectMedia()
