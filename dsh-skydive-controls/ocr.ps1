# Reads the words in pictures and draws the pages of a PDF with what Windows itself brings along. Nothing leaves this computer.
# Input: a text file with one job per line, fields separated by tabs:
#   read <picture> <language>            -> "R angle", then one line "W x y width height text" per word
#   draw <pdf> <page, from 1> <width> <picture to write>   -> "P number-of-pages"
param([Parameter(Mandatory)][string]$Jobs, [Parameter(Mandatory)][string]$Answers)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
foreach ($type in 'Windows.Media.Ocr.OcrEngine, Windows.Foundation', 'Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf', 'Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics',
        'Windows.Storage.StorageFile, Windows.Storage', 'Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams', 'Windows.Globalization.Language, Windows.Globalization') {
    [void][Type]::GetType("$type, ContentType=WindowsRuntime", $true)
}
$ways = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$withResult = ($ways | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$withoutResult = ($ways | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
function Wait-For($operation, $type) {
    $task = if ($type) { $withResult.MakeGenericMethod($type).Invoke($null, @($operation)) } else { $withoutResult.Invoke($null, @($operation)) }
    if (-not $task.Wait(60000)) { throw 'too slow' }
    if ($type) { $task.Result }
}
$engines = @{}; $papers = @{}
$out = New-Object System.IO.StreamWriter($Answers, $false, (New-Object System.Text.UTF8Encoding($false)))
$plain = [Globalization.CultureInfo]::InvariantCulture
foreach ($line in [IO.File]::ReadAllLines($Jobs, [Text.Encoding]::UTF8)) {
    if (-not $line) { continue }
    $part = $line.Split("`t")
    try {
        if ($part[0] -eq 'read') {
            $lang = $part[2]
            if (-not $engines.ContainsKey($lang)) {
                $engines[$lang] = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language($lang)))
            }
            if ($null -eq $engines[$lang]) { throw "no language $lang" }
            $file = Wait-For ([Windows.Storage.StorageFile]::GetFileFromPathAsync($part[1])) ([Windows.Storage.StorageFile])
            $stream = Wait-For ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
            try {
                $decoder = Wait-For ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
                $picture = Wait-For ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                $result = Wait-For ($engines[$lang].RecognizeAsync($picture)) ([Windows.Media.Ocr.OcrResult])
            } finally { $stream.Dispose() }
            $angle = if ($null -eq $result.TextAngle) { 0.0 } else { [double]$result.TextAngle }
            $out.WriteLine([string]::Format($plain, "R`t{0:0.##}", $angle))
            foreach ($row in $result.Lines) {
                foreach ($word in $row.Words) {
                    $box = $word.BoundingRect
                    $out.WriteLine([string]::Format($plain, "W`t{0:0.#}`t{1:0.#}`t{2:0.#}`t{3:0.#}`t{4}", $box.X, $box.Y, $box.Width, $box.Height, $word.Text))
                }
            }
        } else {
            if (-not $papers.ContainsKey($part[1])) {
                $file = Wait-For ([Windows.Storage.StorageFile]::GetFileFromPathAsync($part[1])) ([Windows.Storage.StorageFile])
                $papers[$part[1]] = Wait-For ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
            }
            $paper = $papers[$part[1]]
            if ([int]$part[2] -le $paper.PageCount) {
                $page = $paper.GetPage([int]$part[2] - 1)
                $how = New-Object Windows.Data.Pdf.PdfPageRenderOptions
                $how.DestinationWidth = [int]$part[3]
                $memory = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
                Wait-For ($page.RenderToStreamAsync($memory, $how)) $null
                $source = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($memory.GetInputStreamAt(0))
                $target = [IO.File]::Create($part[4])
                try { $source.CopyTo($target) } finally { $target.Dispose(); $source.Dispose(); $memory.Dispose(); $page.Dispose() }
            }
            $out.WriteLine("P`t$($paper.PageCount)")
        }
    } catch {
        $out.WriteLine('E' + "`t" + ($_.Exception.GetBaseException().Message -replace '\s+', ' '))
    }
    $out.Flush()
}
$out.Dispose()
