#Requires -Version 5.1
[CmdletBinding()]
param(
    [string]$Cartella = 'F:\OneDrive\Immagini\Genovesate',
    [string]$CartellaRisultati = 'Q:\Programmi\App\server_zeneize\OCR_Genovesate',
    [string]$Tesseract = '',
    [string]$Lingue = 'ita+eng',
    [int]$TimeoutSecondi = 120,
    [switch]$RipetiTutto
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Cartella -PathType Container)) { throw "Cartella sorgente non trovata: $Cartella" }
if (-not (Test-Path -LiteralPath $CartellaRisultati)) { New-Item -ItemType Directory -Path $CartellaRisultati -Force | Out-Null }
$origine = (Resolve-Path -LiteralPath $Cartella).ProviderPath.TrimEnd('\')
$uscita = (Resolve-Path -LiteralPath $CartellaRisultati).ProviderPath.TrimEnd('\')
if ($uscita.StartsWith($origine + '\',[StringComparison]::OrdinalIgnoreCase)) { throw 'La cartella risultati deve essere esterna alla cartella delle immagini.' }
if (-not $Tesseract) {
    $cmd = Get-Command tesseract.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Tesseract = $cmd.Source }
    else {
        foreach ($p in @('C:\Program Files\Tesseract-OCR\tesseract.exe','C:\Program Files (x86)\Tesseract-OCR\tesseract.exe')) {
            if (Test-Path -LiteralPath $p) { $Tesseract = $p; break }
        }
    }
}
if (-not $Tesseract -or -not (Test-Path -LiteralPath $Tesseract -PathType Leaf)) {
    throw 'Tesseract OCR non trovato. Installa Tesseract OCR per Windows e riprova, oppure specifica -Tesseract "C:\percorso\tesseract.exe". Nessun file modificato.'
}
$lingueDisponibili = @(& $Tesseract --list-langs 2>&1 | ForEach-Object { [string]$_ })
$richieste = @($Lingue.Split('+'))
foreach ($l in $richieste) {
    if ($lingueDisponibili -notcontains $l) { throw "Lingua OCR '$l' non installata. Lingue disponibili: $($lingueDisponibili -join ', ')" }
}
$estensioni = @('.jpg','.jpeg','.png','.tif','.tiff','.bmp','.webp')
$files = @(Get-ChildItem -LiteralPath $origine -File -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.Extension.ToLowerInvariant() -in $estensioni } | Sort-Object FullName)
$manifesto = Join-Path $uscita 'risultati_ocr.csv'
$indice = Join-Path $uscita 'risultati_ocr.json'
$riepilogo = Join-Path $uscita 'riepilogo_ocr.txt'
$cartellaTesti = Join-Path $uscita 'testi'
if (-not (Test-Path -LiteralPath $cartellaTesti)) { New-Item -ItemType Directory -Path $cartellaTesti -Force | Out-Null }
$risultati = New-Object 'System.Collections.Generic.List[object]'
$termini = '(?i)genovese|zeneize|zen[eé]ize|ligur|dialett|ricett|ingredient|preparazion|pesto|focaccia|farinata|pansoti|trofie|pandolce|proverbi|scioglilingua|repubblica di genova|mura di genova|storia di genova'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$numero = 0
foreach ($f in $files) {
    $numero++
    $relativo = $f.FullName.Substring($origine.Length).TrimStart('\')
    $bytes = [Text.Encoding]::UTF8.GetBytes($relativo.ToLowerInvariant())
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $hash = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').Substring(0,24) } finally { $sha.Dispose() }
    $testoFile = Join-Path $cartellaTesti ($hash + '.txt')
    $stato = 'OK'; $errore = ''
    if ($RipetiTutto -or -not (Test-Path -LiteralPath $testoFile)) {
        $baseTemp = Join-Path $cartellaTesti ($hash + '_temp')
        $stdout = Join-Path $cartellaTesti ($hash + '.stdout.log')
        $stderr = Join-Path $cartellaTesti ($hash + '.stderr.log')
        try {
            $argsOCR = @('"' + $f.FullName + '"','"' + $baseTemp + '"','-l',$Lingue,'--psm','3') -join ' '
            $proc = Start-Process -FilePath $Tesseract -ArgumentList $argsOCR -PassThru -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr
            if (-not $proc.WaitForExit($TimeoutSecondi * 1000)) {
                try { $proc.Kill() } catch {}
                $stato = 'TIMEOUT'; $errore = "Superati $TimeoutSecondi secondi"
            } elseif ($proc.ExitCode -ne 0) {
                $stato = 'ERRORE'; $errore = "Codice Tesseract: $($proc.ExitCode)"
            } elseif (Test-Path -LiteralPath ($baseTemp + '.txt')) {
                Move-Item -LiteralPath ($baseTemp + '.txt') -Destination $testoFile -Force
            } else { $stato = 'ERRORE'; $errore = 'Testo OCR non prodotto' }
        } catch { $stato = 'ERRORE'; $errore = $_.Exception.Message }
        finally {
            foreach ($tmp in @($stdout,$stderr,($baseTemp + '.txt'))) { if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue } }
        }
    } else { $stato = 'GIA_ANALIZZATO' }
    $testo = ''
    if (Test-Path -LiteralPath $testoFile) { $testo = [IO.File]::ReadAllText($testoFile) }
    $hits = @([regex]::Matches($testo,$termini))
    $risultati.Add([pscustomobject]@{
        file = $f.FullName; relativo = $relativo; stato = $stato
        caratteri = $testo.Length; corrispondenze = $hits.Count
        parole_chiave = (@($hits | ForEach-Object { $_.Value.ToLowerInvariant() } | Sort-Object -Unique) -join '; ')
        file_testo = $(if (Test-Path -LiteralPath $testoFile) { $testoFile } else { '' })
        errore = $errore
    })
    if (($numero % 25) -eq 0 -or $numero -eq $files.Count) { Write-Host "OCR: $numero / $($files.Count)" -ForegroundColor Cyan }
}
if ($risultati.Count) { $risultati | Export-Csv -LiteralPath $manifesto -NoTypeInformation -Delimiter ';' -Encoding UTF8 }
else { [IO.File]::WriteAllText($manifesto,'Nessuna immagine trovata',$utf8) }
[IO.File]::WriteAllText($indice,(ConvertTo-Json -InputObject @($risultati.ToArray()) -Depth 5),$utf8)
$utili = @($risultati | Where-Object { $_.corrispondenze -gt 0 }).Count
$errori = @($risultati | Where-Object { $_.stato -in @('ERRORE','TIMEOUT') }).Count
$testoRiepilogo = "Immagini individuate: $($files.Count)`r`nImmagini con parole chiave: $utili`r`nErrori o timeout: $errori`r`nCartella testi: $cartellaTesti`r`n"
[IO.File]::WriteAllText($riepilogo,$testoRiepilogo,$utf8)
Write-Host $testoRiepilogo -ForegroundColor Green
Write-Host "Risultati: $indice"
Write-Host 'Nota: OCR automatico, testi e corrispondenze da verificare; non esamina PDF o video.' -ForegroundColor Yellow
