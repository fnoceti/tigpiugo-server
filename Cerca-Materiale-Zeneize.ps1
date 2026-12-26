#Requires -Version 5.1
[CmdletBinding()]
param(
 [string[]]$Cartelle = @('Q:\Programmi\App\server_zeneize'),
 [int]$MaxMB = 10
)
$ErrorActionPreference = 'Stop'
$pattern = '(?i)\b(genovese|zeneize|zeneixi|ligure|liguri|dialetto|proverbi|modi di dire|scioglilingua|storia di genova|repubblica di genova|ricett[ae]|ingredienti|preparazione|pesto|focaccia|farinata|pansoti|trofie|pandolce|cappon magro|preboggion|prescinseua|cima alla genovese|stoccafisso|salsa di noci)\b'
$estensioni = @('.txt','.md','.json','.jsonl','.csv','.tsv','.xml','.html','.htm','.ps1','.rtf','.log')
$risultati = New-Object 'System.Collections.Generic.List[object]'
$problemi = New-Object 'System.Collections.Generic.List[string]'
$esaminati = 0
$limite = [long]$MaxMB * 1MB
$cartelleValide = @($Cartelle | Where-Object { Test-Path -LiteralPath $_ -PathType Container })
if ($cartelleValide.Count -eq 0) { throw 'Nessuna cartella valida. Controlla il percorso Q:.' }
foreach ($radice in $cartelleValide) {
 Write-Host "Analisi: $radice" -ForegroundColor Cyan
 $files = @(Get-ChildItem -LiteralPath $radice -Recurse -File -ErrorAction SilentlyContinue)
 foreach ($f in $files) {
  if ($f.Name -match '^(ricerca_materiale_|rapporto_ricerca_)') { continue }
  if ($f.Extension.ToLowerInvariant() -notin $estensioni) { continue }
  if ($f.Length -gt $limite) { continue }
  $esaminati++
  try {
   $testo = [IO.File]::ReadAllText($f.FullName)
   $matches = @([regex]::Matches($testo,$pattern))
   if ($matches.Count -eq 0) { continue }
   $termini = @($matches | ForEach-Object { $_.Value.ToLowerInvariant() } | Sort-Object -Unique)
   $estratto = [regex]::Replace($testo,'\s+',' ')
   $prima = [regex]::Match($estratto,$pattern)
   $inizio = [math]::Max(0,$prima.Index-65)
   $lunghezza = [math]::Min(200,$estratto.Length-$inizio)
   $risultati.Add([pscustomobject]@{
    percorso = $f.FullName
    nome = $f.Name
    estensione = $f.Extension
    dimensione_kb = [math]::Round($f.Length/1KB,1)
    occorrenze = $matches.Count
    termini = ($termini -join '; ')
    anteprima = $estratto.Substring($inizio,$lunghezza)
   })
  } catch { $problemi.Add("$($f.FullName): $($_.Exception.Message)") }
 }
}
$ordinati = @($risultati | Sort-Object -Property occorrenze -Descending)
$dest = $cartelleValide[0]
$csv = Join-Path $dest 'ricerca_materiale_zeneize.csv'
$json = Join-Path $dest 'ricerca_materiale_zeneize.json'
$log = Join-Path $dest 'rapporto_ricerca_zeneize.txt'
# Scrive nuovi report; non modifica mai i file esaminati.
if ($ordinati.Count -gt 0) {
 $ordinati | Export-Csv -LiteralPath $csv -Delimiter ';' -NoTypeInformation -Encoding UTF8
} else { [IO.File]::WriteAllText($csv,'Nessuna corrispondenza',[Text.Encoding]::UTF8) }
[IO.File]::WriteAllText($json,(ConvertTo-Json -InputObject @($ordinati) -Depth 5),(New-Object Text.UTF8Encoding($false)))
$riepilogo = "File testuali esaminati: $esaminati`r`nFile interessanti: $($ordinati.Count)`r`nErrori lettura: $($problemi.Count)`r`n`r`n" + ($problemi -join "`r`n")
[IO.File]::WriteAllText($log,$riepilogo,(New-Object Text.UTF8Encoding($false)))
Write-Host "Esaminati: $esaminati | Potenzialmente utili: $($ordinati.Count)" -ForegroundColor Green
Write-Host "CSV: $csv`nJSON: $json`nRapporto: $log"
Write-Host 'Nota: PDF, DOCX e altri file binari non sono analizzati in questa versione.' -ForegroundColor Yellow
