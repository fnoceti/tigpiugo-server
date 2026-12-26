#Requires -Version 5.1
[CmdletBinding()]
param(
 [string]$InputFile = 'Q:\Programmi\App\server_zeneize\modi_di_dire.json',
 [string]$OutputFile = '',
 [string]$ReportFile = ''
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $InputFile -PathType Leaf)) { throw "File non trovato: $InputFile" }
$dir = Split-Path -Parent $InputFile
if (-not $OutputFile) { $OutputFile = Join-Path $dir 'modi_di_dire_corretti.json' }
if (-not $ReportFile) { $ReportFile = Join-Path $dir 'rapporto_correzioni.json' }
if ([IO.Path]::GetFullPath($InputFile) -eq [IO.Path]::GetFullPath($OutputFile)) { throw 'Il file di uscita deve essere diverso dall originale.' }
if ([IO.Path]::GetFullPath($InputFile) -eq [IO.Path]::GetFullPath($ReportFile)) { throw 'Il rapporto non puo sovrascrivere l originale.' }
function Clean-Templates([string]$Text, [System.Collections.Generic.List[string]]$Notes) {
 if ($null -eq $Text) { return '' }
 $s = $Text
 for ($i=0; $i -lt 15; $i++) {
  $match = [regex]::Match($s, '\{\{([^{}]*)\}\}')
  if (-not $match.Success) { break }
  $parts = $match.Groups[1].Value.Split('|')
  $kind = $parts[0].Trim().ToLowerInvariant()
  $value = if ($parts.Count -gt 1) { ($parts[1..($parts.Count-1)] -join '|').Trim() } else { '' }
  if ($kind -in @('spiegazione','ndr')) {
   if ($value) { $Notes.Add($value) }
   $replacement = ''
  } elseif ($kind -eq 'sic') { $replacement = $value }
  else { $replacement = $match.Value; break }
  $s = $s.Substring(0,$match.Index) + $replacement + $s.Substring($match.Index+$match.Length)
 }
 $s = [Net.WebUtility]::HtmlDecode($s)
 $s = [regex]::Replace($s, '\s+', ' ').Trim()
 return $s
}
function Normalize-Key([string]$Text) {
 if (-not $Text) { return '' }
 return [regex]::Replace($Text.Trim().ToLowerInvariant(),'\s+',' ')
}
$raw = [IO.File]::ReadAllText($InputFile, [Text.Encoding]::UTF8)
# La pipeline espande correttamente l'array JSON in PowerShell 5.1.
$records = @($raw | ConvertFrom-Json)
# Difesa aggiuntiva per array eventualmente annidati.
if ($records.Count -eq 1 -and $records[0] -is [array]) { $records = @($records[0]) }
if ($records.Count -eq 0) { throw 'Archivio vuoto: nessuna modifica eseguita.' }
$seen = @{}
$issues = New-Object 'System.Collections.Generic.List[object]'
$changed = 0
$missing = 0
$duplicates = 0
foreach ($r in $records) {
 if ($null -eq $r -or -not $r.PSObject.Properties['id'] -or -not $r.PSObject.Properties['genovese_originale']) { throw 'Record privo di id o genovese_originale. Verificare la struttura JSON.' }
 $notes = New-Object 'System.Collections.Generic.List[string]'
 $oldGen = [string]$r.genovese_originale
 $oldIta = [string]$r.traduzione_senso
 $gen = Clean-Templates $oldGen $notes
 $ita = Clean-Templates $oldIta $notes
 if ($gen -ne $oldGen -or $ita -ne $oldIta) { $changed++ }
 # Conserva i valori sorgente prima di modificare il record.
 $r | Add-Member -NotePropertyName 'genovese_originale_raw' -NotePropertyValue $oldGen -Force
 $r | Add-Member -NotePropertyName 'traduzione_senso_raw' -NotePropertyValue $oldIta -Force
 $r.genovese_originale = $gen
 $r | Add-Member -NotePropertyName 'traduzione_senso' -NotePropertyValue $ita -Force
 $r | Add-Member -NotePropertyName 'spiegazione_fonte' -NotePropertyValue ($notes -join ' ') -Force
 $type = if ([string]$r.fonte -match 'Scioglilingua') {'scioglilingua'} elseif ([string]$r.fonte -match 'Modi di dire') {'modo_di_dire'} else {'proverbio'}
 $r | Add-Member -NotePropertyName 'tipo' -NotePropertyValue $type -Force
 $warnings = New-Object 'System.Collections.Generic.List[string]'
 if (-not $ita) { $missing++; $warnings.Add('traduzione_mancante') }
 if ($gen -match '\{\{' -or $ita -match '\{\{') { $warnings.Add('template_da_esaminare') }
 $key = Normalize-Key $gen
 if ($seen.ContainsKey($key)) { $duplicates++; $warnings.Add("possibile_duplicato_id_$($seen[$key])") } else { $seen[$key] = $r.id }
 # Solo indicatori di revisione, non diagnosi linguistiche automatiche.
 if ([int]$r.id -in @(6,89,90,91,94)) { $warnings.Add('lingua_da_verificare') }
 if ([int]$r.id -in @(19,22,35,42,66,71,74,79)) { $warnings.Add('categoria_da_verificare') }
 $r | Add-Member -NotePropertyName 'segnalazioni' -NotePropertyValue @($warnings.ToArray()) -Force
 $r | Add-Member -NotePropertyName 'stato_verifica' -NotePropertyValue 'da_verificare' -Force
 if ($warnings.Count -gt 0) { $issues.Add([pscustomobject]@{id=$r.id; testo=$gen; problemi=@($warnings.ToArray())}) }
}
$report = [pscustomobject]@{
 totale=$records.Count; testi_ripuliti=$changed; traduzioni_mancanti=$missing
 duplicati_esatti=$duplicates; voci_da_controllare=$issues.Count
 dettaglio=@($issues.ToArray())
}
$utf8 = New-Object Text.UTF8Encoding($false)
function Save-JsonSafely([object]$Value,[string]$Destination) {
 $parent = Split-Path -Parent $Destination
 if (-not (Test-Path -LiteralPath $parent -PathType Container)) { throw "Cartella inesistente: $parent" }
 $tmp = Join-Path $parent ([guid]::NewGuid().ToString('N')+'.tmp')
 try {
  $json = ConvertTo-Json -InputObject $Value -Depth 20
  $null = ConvertFrom-Json -InputObject $json
  [IO.File]::WriteAllText($tmp,$json,$utf8)
  if (Test-Path -LiteralPath $Destination) {
   $backup = $Destination + '.' + (Get-Date -Format 'yyyyMMdd_HHmmss_fff') + '.bak'
   Copy-Item -LiteralPath $Destination -Destination $backup -ErrorAction Stop
  }
  Move-Item -LiteralPath $tmp -Destination $Destination -Force -ErrorAction Stop
 } finally { if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force } }
}
Save-JsonSafely -Value @($records) -Destination $OutputFile
Save-JsonSafely -Value $report -Destination $ReportFile
Write-Host "Totale: $($report.totale) | Testi ripuliti: $changed | Traduzioni mancanti: $missing | Duplicati esatti: $duplicates | Da controllare: $($issues.Count)" -ForegroundColor Green
Write-Host "Archivio corretto: $OutputFile"
Write-Host "Rapporto: $ReportFile"
