#Requires -Version 5.1
[CmdletBinding()]
param([string]$Cartella = 'Q:\Programmi\App\server_zeneize')
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Cartella -PathType Container)) {
    New-Item -ItemType Directory -Path $Cartella -Force | Out-Null
}
# Schede originali sintetiche, non trascrizioni di ricettari.
# Sono bozze editoriali: ingredienti senza dosi e procedure abbreviate.
# NON pubblicare come ricette validate prima della revisione gastronomica.
$testi = @'
Pesto alla genovese|Salse|basilico; pinoli; aglio; Parmigiano; pecorino; olio extravergine; sale|Pestare aglio e sale, unire basilico e pinoli, incorporare formaggi e olio a filo.
Salsa di noci|Salse|noci; mollica; latte; aglio; maggiorana; olio; sale|Ammollare la mollica, frullare o pestare con noci e aromi e diluire con olio.
Tocco alla genovese|Salse|manzo; cipolla; carota; sedano; pomodoro; vino; olio|Rosolare il pezzo di carne con gli odori, sfumare e cuocere lentamente nel sugo.
Salsa verde ligure|Salse|prezzemolo; capperi; acciughe; aglio; pane; aceto; olio|Tritare gli ingredienti e amalgamare con olio fino a ottenere una salsa.
Salsa di pinoli|Salse|pinoli; mollica; latte; aglio; maggiorana; olio|Pestare pinoli e mollica ammollata con aromi e ammorbidire con olio.
Agliata ligure|Salse|aglio; mollica; aceto; olio; sale|Pestare l'aglio con la mollica ammollata e incorporare aceto e olio.
Pesto di fave|Salse|fave fresche; pecorino; aglio; menta; olio; sale|Sbucciare le fave e pestarle con formaggio, menta, aglio e olio.
Sugo di funghi alla ligure|Salse|funghi; aglio; prezzemolo; pomodoro; olio|Saltare i funghi con aglio, unire pomodoro e far restringere.
Focaccia genovese|Forno|farina; acqua; lievito; olio; sale; salamoia|Impastare, far lievitare, stendere in teglia, creare fossette, aggiungere salamoia e cuocere.
Focaccia con cipolle|Forno|farina; acqua; lievito; cipolle; olio; sale|Preparare l'impasto della focaccia, coprire con cipolle affettate e cuocere.
Focaccia secca ligure|Forno|farina; acqua; olio; lievito; sale|Stendere l'impasto molto sottile e cuocere fino a consistenza croccante.
Focaccia col formaggio tipo Recco|Forno|farina; acqua; olio; sale; formaggio fresco|Stendere due sfoglie sottilissime, farcire con formaggio e cuocere ad alta temperatura.
Focaccette al formaggio|Forno|farina; acqua; olio; sale; formaggio fresco|Chiudere il formaggio fra dischi di pasta sottile e friggere fino a doratura.
Sardenaira sanremese|Forno|farina; acqua; lievito; pomodoro; acciughe; olive; capperi; aglio|Stendere la pasta lievitata, condire con salsa e ingredienti e infornare.
Pissalandrea|Forno|farina; acqua; lievito; cipolle; acciughe; olive; olio|Stendere la base lievitata, distribuire cipolle stufate, acciughe e olive e cuocere.
Focaccia di patate|Forno|farina; patate; acqua; lievito; olio; sale|Unire patate schiacciate all'impasto, far lievitare e cuocere in teglia.
Farinata di ceci|Forno|farina di ceci; acqua; olio; sale|Mescolare la pastella, lasciarla riposare e cuocere sottile in teglia molto calda.
Farinata bianca savonese|Forno|farina di grano; acqua; olio; sale|Preparare una pastella fluida, riposare e cuocere in teglia unta molto calda.
Panissa ligure|Antipasti|farina di ceci; acqua; sale; olio|Cuocere la farina di ceci in acqua salata, raffreddare e tagliare a fette.
Panissa fritta|Antipasti|panissa rassodata; olio per friggere; sale|Tagliare la panissa a bastoncini e friggere fino a crosta dorata.
Sgabei|Forno|farina; acqua; lievito; sale; olio per friggere|Far lievitare l'impasto, tagliarlo a strisce e friggerle.
Torta pasqualina|Torte salate|sfoglia; bietole; prescinseua o ricotta; uova; maggiorana; olio|Foderare la teglia, alternare verdure e formaggio, creare incavi per le uova e cuocere.
Torta di bietole ligure|Torte salate|bietole; farina; ricotta; uova; maggiorana; olio|Farcire la sfoglia con bietole stufate e formaggio, chiudere e infornare.
Torta di riso ligure|Torte salate|riso; latte; uova; formaggio; maggiorana; sfoglia|Lessare il riso, amalgamare con uova e formaggio, versare sulla sfoglia e cuocere.
Torta di zucca ligure|Torte salate|zucca; cipolla; formaggio; uova; sfoglia; olio|Cuocere la zucca con cipolla, mescolare al ripieno e infornare nella sfoglia.
Torta di carciofi|Torte salate|carciofi; sfoglia; uova; formaggio; maggiorana; olio|Saltare i carciofi, mescolarli al ripieno e cuocere fra sfoglie.
Torta di cipolle ligure|Torte salate|cipolle; sfoglia; ricotta; uova; olio|Stufare le cipolle, unire ricotta e uova, farcire e cuocere.
Torta di porri ligure|Torte salate|porri; sfoglia; uova; formaggio; olio|Appassire i porri, unirli a uova e formaggio e infornare nella sfoglia.
Baciocca|Torte salate|patate; cipolla; farina; uova; formaggio; olio|Affettare le patate, condire con cipolla e formaggio e cuocere in teglia.
Frandura|Torte salate|patate; farina; latte; formaggio; olio|Disporre patate sottili in teglia, coprire con pastella e formaggio e infornare.
Polpettone genovese di fagiolini|Torte salate|fagiolini; patate; uova; formaggio; maggiorana; pangrattato|Schiacciare patate e fagiolini, mescolare e cuocere in teglia spolverata di pane.
Verdure ripiene alla genovese|Antipasti|zucchine; cipolle; peperoni; pane; uova; formaggio; maggiorana|Svuotare le verdure, preparare il ripieno con la polpa e cuocere al forno.
Zucchine ripiene|Antipasti|zucchine; mollica; uova; formaggio; maggiorana; olio|Sbollentare e svuotare le zucchine, farcire e gratinare.
Melanzane ripiene|Antipasti|melanzane; pane; uova; formaggio; aglio; maggiorana|Sbollentare, svuotare, mescolare la polpa al ripieno e infornare.
Cipolle ripiene|Antipasti|cipolle; pane; uova; formaggio; maggiorana|Sbollentare le cipolle, separare gli strati, riempire e gratinare.
Gattafin di Levanto|Antipasti|sfoglia; erbette; ricotta; uova; formaggio; olio|Farcire dischi di pasta con erbette e formaggio, chiudere e friggere.
Frisceu di erbette|Antipasti|farina; acqua; lievito; erbette; olio|Mescolare una pastella lievitata con erbette tritate e friggere a cucchiaiate.
Cuculli di patate|Antipasti|patate; uova; formaggio; maggiorana; olio|Amalgamare patate lessate e aromi, formare bocconcini e friggere.
Fiori di zucca fritti|Antipasti|fiori di zucca; farina; acqua; sale; olio|Immergere i fiori nella pastella e friggere brevemente.
Stecchi genovesi|Antipasti|carne cotta; verdure; besciamella; uova; pangrattato; olio|Infilzare bocconi su stecchini, rivestire di besciamella, impanare e friggere.
Latte dolce fritto|Dolci|latte; farina; zucchero; uova; limone; pangrattato|Cuocere una crema densa, raffreddarla, tagliarla, impanare e friggere.
Trofie al pesto|Primi|trofie; basilico; pinoli; aglio; formaggi; olio|Lessare le trofie e condire fuori dal fuoco con pesto allungato con acqua di cottura.
Trenette al pesto con patate e fagiolini|Primi|trenette; patate; fagiolini; pesto; sale|Lessare patate e fagiolini con la pasta e condire con pesto.
Mandilli de sea al pesto|Primi|sfoglia all'uovo; basilico; pinoli; formaggi; olio|Tagliare la sfoglia in quadrati sottili, lessare brevemente e condire col pesto.
Pansoti con salsa di noci|Primi|farina; uova; preboggion; ricotta; noci; mollica; aglio|Preparare ravioli di erbette, lessarli e condire con salsa di noci.
Ravioli genovesi al tocco|Primi|pasta all'uovo; carne cotta; borragine; uova; formaggio; tocco|Farcire la sfoglia, chiudere i ravioli, lessare e condire col sugo di carne.
Ravioli di borragine|Primi|farina; uova; borragine; ricotta; formaggio; maggiorana|Lessare la borragine, preparare il ripieno, chiudere la pasta e cuocere.
Ravioli di pesce liguri|Primi|sfoglia; pesce bianco; patate; prezzemolo; limone; olio|Cuocere il pesce, preparare il ripieno, formare ravioli e condire leggermente.
Corzetti stampati al pesto|Primi|corzetti; basilico; pinoli; formaggi; aglio; olio|Lessare i corzetti stampati e condire con pesto.
Corzetti al sugo di pinoli|Primi|corzetti; pinoli; mollica; aglio; olio; maggiorana|Preparare salsa pestata di pinoli e condire la pasta lessata.
Lasagne al pesto|Primi|lasagne; pesto; patate; fagiolini; besciamella|Alternare pasta, verdure, pesto e besciamella e gratinare.
Gnocchi di patate al pesto|Primi|patate; farina; uova; pesto|Impastare patate schiacciate e farina, formare gnocchi, lessare e condire.
Gnocchi di castagne|Primi|farina di castagne; farina di grano; acqua; sale; pesto|Impastare le farine, formare gnocchi e lessare, poi condire.
Batolli al pesto|Primi|farina di castagne; farina di grano; acqua; pesto|Preparare una pasta con le due farine, tagliarla e condirla con pesto.
Testaroli al pesto|Primi|farina; acqua; sale; pesto|Cuocere la pastella nel testo, tagliare a losanghe, rinvenire in acqua e condire.
Panigacci con pesto|Primi|farina; acqua; sale; pesto|Cuocere dischi di pastella nei testi caldi e servire con pesto.
Scucuzzù in brodo|Minestre|scucuzzù; brodo; verdure; formaggio|Cuocere la pastina in brodo con verdure tritate e servire calda.
Natalini in brodo|Minestre|natalini; brodo di cappone; carne; sale|Preparare brodo saporito, lessare i natalini e servire ben caldi.
Minestrone alla genovese|Minestre|verdure stagionali; fagioli; patate; pasta; pesto|Cuocere a lungo verdure e legumi, aggiungere pasta e finire con pesto.
Minestra di preboggion|Minestre|preboggion; patate; riso; olio; formaggio|Lessare le erbe con patate, unire riso e completare con olio.
Zimino di ceci|Minestre|ceci; bietole; pomodoro; cipolla; funghi secchi; olio|Cuocere ceci ammollati e unirli a un soffritto di bietole e pomodoro.
Mesciua spezzina|Minestre|ceci; fagioli; farro; olio; pepe|Ammollare separatamente i legumi, lessarli con il farro e condire con olio.
Pancotto ligure|Minestre|pane raffermo; acqua o brodo; aglio; olio; formaggio|Cuocere il pane nel brodo con aglio, mantecare con olio e formaggio.
Zuppa di pesce ligure|Minestre|pesci misti; pomodoro; aglio; vino; prezzemolo|Preparare un fondo aromatico e cuocere i pesci in ordine di consistenza.
Ciuppin|Minestre|pesce da zuppa; pomodoro; aglio; cipolla; vino; pane|Cuocere i pesci nel sugo, passare parte del brodo e servire su pane tostato.
Bagnun di acciughe|Minestre|acciughe; pomodoro; cipolla; aglio; prezzemolo; gallette|Cuocere il pomodoro con odori, unire le acciughe e servire sulle gallette.
Buridda di pesce|Secondi|pesce misto; pomodoro; cipolla; funghi; vino; olio|Stufare il pesce nel fondo di verdure e vino fino a cottura.
Buridda di seppie|Secondi|seppie; piselli; patate; pomodoro; cipolla|Rosolare la cipolla, unire seppie e pomodoro e completare con piselli e patate.
Cappon magro|Secondi|pesce bianco; crostacei; verdure; gallette; salsa verde; olio|Lessare separatamente pesce e verdure e montare a strati con gallette e salsa.
Capponadda ligure|Antipasti|gallette; pomodori; tonno; acciughe; olive; capperi; olio|Ammorbidire le gallette e mescolare con gli altri ingredienti conditi.
Condiglione|Contorni|pomodori; peperoni; cetrioli; cipolla; olive; basilico; olio|Tagliare le verdure crude, condire con olio e lasciar insaporire.
Acciughe ripiene|Secondi|acciughe; mollica; uova; formaggio; maggiorana; olio|Aprire le acciughe a libro, farcirle e cuocere al forno o friggere.
Acciughe fritte|Secondi|acciughe; farina; olio; sale|Pulire e infarinare le acciughe, friggere e salare.
Acciughe marinate|Antipasti|acciughe abbattute; limone; aceto; olio; prezzemolo|Usare pesce preventivamente bonificato per consumo crudo, marinare e condire.
Acciughe sotto sale|Conserve|acciughe; sale grosso; contenitore idoneo|Disporre a strati con sale e conservare con procedura igienica controllata.
Muscoli ripieni spezzini|Secondi|cozze; pane; uova; formaggio; mortadella; pomodoro|Aprire le cozze, farcirle, legarle e cuocere in salsa di pomodoro.
Totani ripieni|Secondi|totani; pane; uova; prezzemolo; aglio; olio|Farcire le sacche con pane e tentacoli tritati e cuocere in umido.
Seppie in zimino|Secondi|seppie; bietole; pomodoro; cipolla; olio|Stufare le seppie con cipolla e pomodoro, unire le bietole.
Stoccafisso accomodato|Secondi|stoccafisso ammollato; patate; olive; pomodoro; pinoli|Cuocere lentamente lo stoccafisso con patate e aromi.
Brandacujun|Secondi|stoccafisso ammollato; patate; aglio; prezzemolo; olio|Lessare pesce e patate, mantecare energicamente con olio e aromi.
Baccalà all'agliata|Secondi|baccalà dissalato; aglio; aceto; olio; farina|Cuocere il baccalà e condire con salsa d'aglio e aceto.
Pesce alla ligure|Secondi|pesce bianco; patate; olive taggiasche; pinoli; pomodorini; olio|Cuocere il pesce in forno con patate e condimenti.
Polpo e patate alla ligure|Antipasti|polpo; patate; prezzemolo; limone; olio|Lessare il polpo e le patate, tagliare e condire.
Moscardini alla ligure|Antipasti|moscardini; aglio; prezzemolo; vino bianco; olio|Cuocere i moscardini in umido con vino ed erbe.
Cima alla genovese|Secondi|tasca di vitello; carne; uova; piselli; maggiorana; formaggio|Farcire e cucire la tasca, lessare dolcemente, pressare e affettare fredda.
Coniglio alla ligure|Secondi|coniglio; olive taggiasche; pinoli; vino; rosmarino; olio|Rosolare il coniglio, sfumare e stufare con olive e pinoli.
Coniglio alla sanremasca|Secondi|coniglio; cipolla; aglio; timo; vino bianco; olio|Rosolare con gli odori e cuocere lentamente con vino bianco.
Tomaselle genovesi|Secondi|fettine di vitello; carne tritata; pane; uova; maggiorana; sugo|Farcire le fettine, arrotolarle e cuocere nel sugo.
Trippe accomodate|Secondi|trippa precotta; patate; fagioli; pomodoro; odori|Stufare la trippa con verdure, patate e pomodoro.
Spezzatino alla genovese|Secondi|manzo; cipolla; carota; sedano; vino; pomodoro|Rosolare la carne e cuocere lentamente nel fondo aromatico.
Pollo alla ligure|Secondi|pollo; olive; pinoli; rosmarino; vino; olio|Rosolare il pollo, sfumare col vino e stufare con olive e aromi.
Carne all'uccelletto ligure|Secondi|vitello a striscioline; aglio; salvia; vino bianco; olio|Saltare rapidamente la carne con aglio e salvia e sfumare.
Funghi porcini alla ligure|Contorni|porcini; aglio; prezzemolo; olio; sale|Tagliare i funghi e cuocerli in padella con aglio e prezzemolo.
Patate e funghi al forno|Contorni|patate; funghi; aglio; prezzemolo; olio|Disporre a strati patate e funghi e cuocere al forno.
Scorzonera in insalata|Contorni|scorzonera; limone; olio; prezzemolo|Pulire e lessare la scorzonera, condire con olio e limone.
Fagioli di Pigna in insalata|Contorni|fagioli di Pigna; cipolla; olio; erbe; sale|Lessare i fagioli ammollati e condire tiepidi con cipolla e olio.
Pandolce genovese basso|Dolci|farina; burro; zucchero; uvetta; canditi; pinoli; lievito|Impastare gli ingredienti, formare una pagnotta bassa e cuocere.
Pandolce genovese alto|Dolci|farina; lievito madre; zucchero; burro; uvetta; canditi; pinoli|Preparare impasto lievitato ricco, far crescere e cuocere lentamente.
Canestrelli liguri|Dolci|farina; burro; zucchero; tuorli; limone|Preparare frolla, ritagliare fiori e cuocere senza scurire.
Amaretti del Sassello|Dolci|mandorle; zucchero; albumi; mandorle amare|Lavorare il composto, formare dolcetti e cuocere fino a leggera doratura.
Baci di Alassio|Dolci|nocciole; cacao; zucchero; albumi; cioccolato|Preparare gusci alle nocciole e unirli a coppie con ganache.
Biscotti del Lagaccio|Dolci|farina; lievito; burro; zucchero; semi di anice|Preparare filoni lievitati, cuocere, affettare e biscottare.
Sacripantina|Dolci|pan di Spagna; crema al burro; cacao; liquore; zucchero|Alternare strati di pan di Spagna e creme, modellare e raffreddare.
Cubeletti di Rapallo|Dolci|farina; burro; zucchero; uova; confettura|Foderare stampini con frolla, riempire di confettura e cuocere.
Castagnaccio ligure|Dolci|farina di castagne; acqua; pinoli; uvetta; rosmarino; olio|Preparare pastella, aggiungere frutta secca e cuocere in teglia.
Spongata di Sarzana|Dolci|farina; miele; frutta secca; canditi; spezie; zucchero|Preparare un ripieno speziato, chiuderlo fra sfoglie e cuocere.
Torta di Chiavari|Dolci|pan di Spagna; crema; panna; nocciole; zucchero|Alternare dischi di torta e crema, decorare con panna e nocciole.
Pinolata della Val d'Aveto|Dolci|pinoli; farina; uova; zucchero; burro|Preparare impasto dolce, coprire con pinoli e cuocere.
Torta di riso dolce ligure|Dolci|riso; latte; uova; zucchero; limone|Lessare il riso nel latte, unire uova e aromi e cuocere in teglia.
Torta di limone di Bonassola|Dolci|farina; limoni; uova; zucchero; burro|Preparare una torta profumata con scorza e succo di limone e cuocere.
'@
$righe = @($testi -split '\r?\n' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
$ricette = New-Object 'System.Collections.Generic.List[object]'
$nomi = @{}
foreach ($riga in $righe) {
    $parti = $riga.Split('|')
    if ($parti.Count -ne 4) { throw "Riga dati non valida: $riga" }
    $nome = $parti[0].Trim()
    $categoria = $parti[1].Trim()
    $ingredienti = @($parti[2].Split(';') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    $procedimento = $parti[3].Trim()
    if (-not $nome -or -not $procedimento -or $ingredienti.Count -lt 2) { throw "Scheda incompleta: $nome" }
    $chiave = $nome.ToLowerInvariant()
    if ($nomi.ContainsKey($chiave)) { throw "Ricetta duplicata: $nome" }
    $nomi[$chiave] = $true
    $ricette.Add([pscustomobject][ordered]@{
        id = $ricette.Count + 1
        nome = $nome
        categoria = $categoria
        territorio = 'Liguria - localizzazione specifica da verificare'
        ingredienti = @($ingredienti)
        preparazione = $procedimento
        dosi = 'Da integrare'
        porzioni = $null
        tempo_minuti = $null
        fonte = 'Scheda sintetica originale, ispirata alla tradizione culinaria ligure'
        stato_verifica = 'bozza_da_verificare'
        pubblicabile = $false
    })
}
if ($ricette.Count -lt 100) { throw "Sono presenti solo $($ricette.Count) schede: salvataggio annullato." }
$destinazione = Join-Path $Cartella 'ricette_liguri.json'
$temporaneo = Join-Path $Cartella ([guid]::NewGuid().ToString('N') + '.tmp')
$utf8 = New-Object System.Text.UTF8Encoding($false)
try {
    $json = ConvertTo-Json -InputObject @($ricette.ToArray()) -Depth 12
    $controllo = @($json | ConvertFrom-Json)
    if ($controllo.Count -eq 1 -and $controllo[0] -is [array]) { $controllo = @($controllo[0]) }
    if ($controllo.Count -ne $ricette.Count) { throw 'Validazione JSON fallita.' }
    [IO.File]::WriteAllText($temporaneo, $json, $utf8)
    if (Test-Path -LiteralPath $destinazione) {
        $backup = $destinazione + '.' + (Get-Date -Format 'yyyyMMdd_HHmmss_fff') + '.bak'
        Copy-Item -LiteralPath $destinazione -Destination $backup -ErrorAction Stop
        Write-Host "Backup: $backup" -ForegroundColor Yellow
    }
    Move-Item -LiteralPath $temporaneo -Destination $destinazione -Force -ErrorAction Stop
} finally {
    if (Test-Path -LiteralPath $temporaneo) { Remove-Item -LiteralPath $temporaneo -Force }
}
Write-Host "Create $($ricette.Count) schede ricette in $destinazione" -ForegroundColor Green
Write-Host 'ATTENZIONE: bozze sintetiche da completare con dosi, tempi e verifica delle varianti locali.' -ForegroundColor Yellow
