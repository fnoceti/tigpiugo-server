#Requires -Version 5.1

# ============================================================
# ZENEIZE - AGGIUNTA PROVERBI, MODI DI DIRE E SCIOGLILINGUA
# ============================================================

$ErrorActionPreference = "Stop"

$cartella = "Q:\Programmi\App\server_zeneize"

$fileOriginale = Join-Path $cartella "modi_di_dire.json"
$fileOutput = Join-Path $cartella "modi_di_dire_ampliati.json"

$fonti = @{
    PAOLIN = "https://paolin.altervista.org/cult_tradiz/proverbi.html"
    DAIMON = "https://www.daimon.org/lib/proverbi_genovesi_liguri.htm"
    MODI = "https://paolin.altervista.org/cult_tradiz/modidire.html"
    MUGUGNO = "https://www.ilmugugnogenovese.it/scioglilingua-genovesi-prima-parte/"
    FRIENDS = "https://friendsofgenoa.org/dialetto-zeneize/"
}

# ============================================================
# CONTROLLO ARCHIVIO
# ============================================================

if (-not (Test-Path -LiteralPath $fileOriginale)) {
    throw "Archivio originale non trovato: $fileOriginale"
}

$contenuto = Get-Content -LiteralPath $fileOriginale -Raw -Encoding UTF8
$archivio = @($contenuto | ConvertFrom-Json)

if ($archivio.Count -eq 1 -and $archivio[0] -is [array]) {
    $archivio = @($archivio[0])
}

if ($archivio.Count -eq 0) {
    throw "Archivio originale vuoto. Operazione annullata."
}

Write-Host "Archivio originale: $($archivio.Count) elementi" -ForegroundColor Cyan

# ============================================================
# NUOVE ESPRESSIONI
# Formato: GENOVESE | ITALIANO | TIPO | FONTE
# ============================================================

$nuoviTesti = @'
L'é mêgio vîve da âxi che moî da lioìn.|È meglio vivere da asini che morire da leoni.|proverbio|PAOLIN
O tenpo o passa e a mòrte a ven, biâti quelli ch'àn fæto do ben.|Il tempo passa e la morte viene, beati coloro che hanno fatto del bene.|proverbio|PAOLIN
Scinn-a a-a mòrte se gh'ariva vivi.|Fino alla morte ci si arriva vivi.|proverbio|PAOLIN
Figeu e gòtti no son mâi tròppi.|Figli e bicchieri non sono mai troppi.|proverbio|PAOLIN
Vâ ciù 'n amîgo che çento parenti.|Vale più un amico che cento parenti.|proverbio|PAOLIN
Chi no sappa no lappa.|Chi non zappa non mangia.|proverbio|DAIMON
Dio t'avvarde da chi lëze un libbro solo.|Dio ti guardi da chi legge un libro solo.|proverbio|DAIMON
I parenti en comme e scarpe, ciù son streiti ciù fan mä.|I parenti sono come le scarpe: più sono stretti, più fanno male.|proverbio|DAIMON
O cù e i dinê no se mostran a nisciun.|Il sedere e i soldi non si mostrano a nessuno.|proverbio|DAIMON
Pestâ l'ægua in to mortä.|Pestare l'acqua nel mortaio, ossia perdere tempo.|modo_di_dire|DAIMON
Sbaglia finn-a o præve in to dî messa.|Sbaglia perfino il prete nel dire messa.|proverbio|DAIMON
Se i disonesti foissan nuvie, ghe saieiva de longo o diluvio.|Se i disonesti fossero nuvole, ci sarebbe sempre il diluvio.|proverbio|DAIMON
Fâ 'na figûa da cicolatê.|Fare una brutta figura.|modo_di_dire|MODI
Êse inte sbigge.|Essere in difficoltà, al verde o rovinato.|modo_di_dire|MODI
Êse pin de vento.|Essere molto ricco.|modo_di_dire|MODI
Êse in trappa.|Essere in gamba, forte e coraggioso.|modo_di_dire|MODI
Me ven o magón.|Mi viene da piangere; sono commosso.|modo_di_dire|MODI
Cieue cian cian ma cieue.|Piove piano piano, ma piove.|scioglilingua|MUGUGNO
A-o meu neo, ghe neu nae noe, unn-a de neu nae noe a no veu anâ.|Al molo nuovo ci sono nove navi nuove; una non vuole partire.|scioglilingua|MUGUGNO
Sò asæ s'a sâ a sâ asæ pe sâ a sâsissa.|Non so se il sale basterà per salare la salsiccia.|scioglilingua|MUGUGNO
G'àngiei gh'àn gi'euggi e gi'oege e gi'unge cómme gi'atri?|Gli angeli hanno occhi, orecchie e unghie come gli altri?|scioglilingua|MUGUGNO
Son zeneise, riso ræo, strenzo i denti e parlo ciæo.|Sono genovese, rido raramente, stringo i denti e parlo chiaro.|scioglilingua|FRIENDS
Scià scie scignoa, sciando scià xeua 'n scî sci.|Signora, sciando si vola sugli sci.|scioglilingua|MUGUGNO
'@

# ============================================================
# NORMALIZZAZIONE PER RICONOSCIMENTO DUPLICATI
# ============================================================

function Get-Chiave {
    param([string]$Testo)

    $testoNormalizzato = $Testo.ToLowerInvariant().Trim()

    $testoNormalizzato = $testoNormalizzato.Normalize(
        [System.Text.NormalizationForm]::FormD
    )

    $testoNormalizzato = [regex]::Replace(
        $testoNormalizzato,
        "\p{Mn}",
        ""
    )

    $testoNormalizzato = [regex]::Replace(
        $testoNormalizzato,
        "[^\p{L}\p{N}]",
        ""
    )

    return $testoNormalizzato
}

# ============================================================
# PREPARAZIONE
# ============================================================

$chiavi = @{}
$idMassimo = 0

foreach ($elemento in $archivio) {

    if (-not $elemento.PSObject.Properties["genovese_originale"]) {
        throw "Elemento dell'archivio privo di genovese_originale."
    }

    $chiave = Get-Chiave ([string]$elemento.genovese_originale)
    $chiavi[$chiave] = $true

    if ($null -ne $elemento.id) {
        $numero = 0

        if ([int]::TryParse(
            [string]$elemento.id,
            [ref]$numero
        )) {
            if ($numero -gt $idMassimo) {
                $idMassimo = $numero
            }
        }
    }
}

$risultato = New-Object 'System.Collections.Generic.List[object]'

foreach ($elemento in $archivio) {
    $risultato.Add($elemento)
}

$aggiunti = 0
$duplicati = 0

# ============================================================
# INSERIMENTO NUOVI ELEMENTI
# ============================================================

$righe = $nuoviTesti -split "`r?`n"

foreach ($riga in $righe) {

    if ([string]::IsNullOrWhiteSpace($riga)) {
        continue
    }

    $campi = $riga.Split('|')

    if ($campi.Count -ne 4) {
        Write-Warning "Riga non valida: $riga"
        continue
    }

    $genovese = $campi[0].Trim()
    $italiano = $campi[1].Trim()
    $tipo = $campi[2].Trim()
    $codiceFonte = $campi[3].Trim()

    $chiave = Get-Chiave $genovese

    if ($chiavi.ContainsKey($chiave)) {
        $duplicati++
        Write-Host "Duplicato: $genovese" -ForegroundColor Yellow
        continue
    }

    if (-not $fonti.ContainsKey($codiceFonte)) {
        Write-Warning "Fonte sconosciuta: $codiceFonte"
        continue
    }

    $idMassimo++

    $record = [PSCustomObject]@{
        id = $idMassimo
        genovese_originale = $genovese
        grafia_oficia = ""
        traduzione_letterale = ""
        traduzione_senso = $italiano
        tipo = $tipo
        categoria = "Da classificare"
        tags = @()
        fonte = $codiceFonte
        fonti = @($fonti[$codiceFonte])
        licenza = "DA_VERIFICARE"
        stato_verifica = "da_verificare"
    }

    $risultato.Add($record)

    $chiavi[$chiave] = $true

    $aggiunti++

    Write-Host "Aggiunto: $genovese" -ForegroundColor Green
}

# ============================================================
# GENERAZIONE JSON
# ============================================================

$json = ConvertTo-Json -InputObject @($risultato.ToArray()) -Depth 15

# Verifica validita JSON
$null = ConvertFrom-Json -InputObject $json

$encoding = New-Object System.Text.UTF8Encoding($false)

# Salvataggio temporaneo
$fileTemp = Join-Path $cartella (
    "zeneize_" + [guid]::NewGuid().ToString("N") + ".tmp"
)

try {

    [System.IO.File]::WriteAllText(
        $fileTemp,
        $json,
        $encoding
    )

    # Backup se il file ampliato esiste gia
    if (Test-Path -LiteralPath $fileOutput) {

        $timestamp = Get-Date -Format "yyyyMMdd_HHmmss_fff"

        $backup = Join-Path $cartella (
            "modi_di_dire_ampliati_backup_" +
            $timestamp +
            ".json"
        )

        Copy-Item `
            -LiteralPath $fileOutput `
            -Destination $backup `
            -ErrorAction Stop
    }

    Move-Item `
        -LiteralPath $fileTemp `
        -Destination $fileOutput `
        -Force `
        -ErrorAction Stop
}
finally {

    if (Test-Path -LiteralPath $fileTemp) {
        Remove-Item -LiteralPath $fileTemp -Force
    }
}

# ============================================================
# RISULTATO FINALE
# ============================================================

Write-Host ""
Write-Host "============================================" -ForegroundColor Cyan
Write-Host " ZENEIZE - AMPLIAMENTO ARCHIVIO" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan

Write-Host "Elementi originali: $($archivio.Count)"
Write-Host "Nuovi elementi: $aggiunti"
Write-Host "Duplicati esclusi: $duplicati"
Write-Host "Totale archivio: $($risultato.Count)"

Write-Host ""
Write-Host "File generato:"
Write-Host $fileOutput -ForegroundColor Green

Write-Host ""
Write-Host "Il file originale non e stato modificato." -ForegroundColor Yellow
Write-Host "Le nuove voci richiedono verifica prima della pubblicazione." -ForegroundColor Yellow