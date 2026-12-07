# ARPHE_MCP_BRIDGE_CREATIVE_03

Bridge MCP sperimentale, affiancato ai bridge validati e dedicato alle creative social E09.

- Entry point: `ARPHE_MCP_BRIDGE_CREATIVE_03.py`
- Config locale: `<install_root>\runtime-configs\<WORKSTATION_ID>\creative_config.json`

## Voice-over su CTA

`move_voiceover_tail_to_cta` è una safe write strettamente delimitata: richiede timeline
sorgente e target ARPHÈ, traccia audio, inizio della frase e inizio CTA come frame esatti.
Duplica la timeline, divide una sola clip della traccia indicata e fa read-back dei segmenti.
Non modifica l'originale e non espone un editor audio generico.
- Asset allowlist predefinita: `C:\ARPHE\MCP\assets\creative`
- Render root predefinita: `C:\ARPHE\MCP\renders\creative`
- Stato e audit: nella stessa directory per-workstation della config Creative

Installazione, tool, flag, gate e rollback sono documentati in
`docs/11_CREATIVE_BRIDGE_AND_E09.md`.

Le feature progressive si modificano nella config locale, senza cambiare lo schema MCP, tramite
`set_feature_flag.ps1 -WorkstationId <ID> -ProfilePath <profilo.local.json>`; dopo la modifica
riavviare il runtime Creative03.

Stato: **50 TEST PASS / GATE A-B PASS / GATE C STATIC PASS / GATE D PASS / REVIEW SEQUENCE PASS /
GATE E SEQUENCE TRANSITION PASS / PAPER STACK + GATES F-G PENDING**.

Il modulo longform aggiunge nove azioni gated: lettura media/transcript, validazione e applicazione
del piano, restauro asincrono dell'intera sorgente audio e batch Deliver separato. `CAP_LONGFORM` è
disabilitata di default. L'ordine corretto è: completare il WAV restaurato, passarlo a
`apply_longform_edit_plan`, poi preparare un job per ogni timeline-estratto. L'applicazione crea
sempre un progetto nuovo, una master timeline e una timeline per ogni estratto (massimo 32, massimo
180 secondi ciascuno); non sovrascrive né salva automaticamente.

`ARPHE_DIALOGUE_CLEAN_V1` usa passa-alto, denoise conservativo, compressore moderato e limiter.
Produce PCM WAV 48 kHz stereo e rifiuta il risultato se la durata differisce di oltre un frame.
`ARPHE_DIALOGUE_LEVEL_V2` aggiunge un livellamento dinamico locale per registrazioni con voci a
distanze diverse dal microfono. Recupera fino a circa 12 dB, ignora i tratti sotto la soglia voce,
usa transizioni morbide e conserva il limiter finale. Non esegue diarizzazione: il gate umano deve
verificare che rumore ambientale e respiri non vengano sollevati in modo innaturale.
`ARPHE_DIALOGUE_DISTANT_V3` è il preset di recupero per una seconda voce registrata lontano:
usa denoise più deciso, un rinforzo moderato della presenza intorno a 3,2 kHz, livellamento locale
fino a circa 18 dB e compressione controllata. È intenzionalmente conservato come preset separato,
perché richiede ascolto comparativo prima dell'uso sul montaggio completo. Non sostituisce due
microfoni separati: il recupero selettivo dei turni può amplificare ambiente e riverbero e va
scartato quando peggiora l'ascolto.
`ARPHE_DIALOGUE_DEREVERB_NATURAL_V5` è il preset conservativo per dialogo con rimbombo: usa
passa-alto, denoise leggero, due attenuazioni larghe sui medio-bassi, espansione lenta,
compressione 1,5:1 e limiter a -1 dBFS. Non usa modelli neurali, de-esser o livellamento dinamico;
riduce le code percepite senza promettere una ricostruzione acustica perfetta.

Il flusso generico `start_timeline_dialogue_cleanup_test` →
`get_timeline_dialogue_cleanup_job` lavora sull'audio realmente udito nella timeline Resolve.
Richiede una sola V1 e una sola A1 perfettamente allineate, mette in coda un unico render
Audio Only PCM 48 kHz di proprietà del bridge, ripristina subito timeline e Deliver e conserva
ogni job estraneo. Dopo il worker duplica la sorgente, sostituisce soltanto A1 sulla copia e
verifica una sola copia audio, range, durata, media video e provenienza del WAV. Il poll può
avanzare il job e quindi è una safe write; ripetuto dopo `COMPLETED` è idempotente. Il progetto
resta non salvato e l'ascolto A/B umano è obbligatorio.

Prima installazione e prova live: soltanto `PC_PERSONALE`, con backup del runtime, ping che legga
`PC_PERSONALE` e progetto di prova. `PC_SEGRETERIA` non va aggiornata nello stesso passaggio: il
rollout successivo richiede backup, installazione del medesimo commit, ping/read-back e una prova
usa-e-getta prima dei progetti reali. Lavori indipendenti, come una prova colore che produce codice,
restano su ramo e PR distinti e si integrano con merge separati.
`queue_longform_exports` non avvia il render; l'avvio resta separato e protetto da `CAP_RENDER`.
`create_edge_fade_test` duplica una timeline con una sola clip V1/A1 e applica un fade video Fusion
e un WAV audio derivato con fade lineari. Il preset predefinito è 6/8 frame video e 4/10 frame audio;
la timeline sorgente resta intatta e il progetto non viene salvato automaticamente.
`apply_longform_edit_plan` accetta inoltre `full_timeline_name` e `apply_edge_fades`: può creare nello
stesso progetto una timeline integrale con audio restaurato e applicare il preset edge fade a ogni
timeline individuale. Il master concatenato resta privo di fade interni.
`queue_publish_package_exports` prepara longform e cut con il preset `YouTube - 1080p`, audio AAC
48 kHz e output sul Desktop. Richiede coda inizialmente vuota, rifiuta collisioni e può avviare il
batch soltanto con `CAP_RENDER=true`.
Il vecchio cleanup generico di progetti, timeline e percorsi non è più esposto. La manutenzione
artefatti usa soltanto il registry locale del profilo e una policy fissa: l'ispezione è read-only,
la quarantena richiede `CAP_ARTIFACT_MAINTENANCE=true` e il ripristino accetta soltanto un ID opaco.
`CAP_CLEANUP` resta leggibile nelle config storiche ma non abilita alcun comando pubblico.
Il ritiro di timeline/progetti è un modulo separato: prima esporta e verifica un `.drp`, poi
richiede approvazione tecnica e ricontrolla target e last-modified. È disabilitato per default da
`CAP_RESOLVE_RETIREMENT`; il recovery importa sempre un nuovo progetto `ARPHE_RECOVERY_...`.

La leggibilità recensioni ha un gate separato, `CAP_READABILITY_GUARD=false` per default.
`inspect_review_readability` è sempre read-only; le scritture Review richiedono contratto valido,
font esatti, 1080×1920/30 per progetto/timeline/playback e, quando necessario, un'approvazione
legata all'impronta. Spegnere il gate è il rollback e non modifica timeline già create.

`ARPHE_PODCAST_REELS_CTA` conserva la risoluzione sorgente ma richiede progetto, timeline e
playback a 30 fps. Su Resolve 21.2 il bridge prova a impostare il playback quando il cambio del
project frame rate non lo allinea automaticamente, verifica tutti e quattro i valori e ripristina
risoluzione, project FPS e playback FPS se una write o il read-back falliscono. Se Resolve rifiuta
la write restituisce `PLAYBACK_FPS_ACTION_REQUIRED` senza creare la timeline.

Gli adapter Resolve 21 espongono `inspect_resolve21_compatibility`,
`export_review_frames21`, `start_native_transcription21` e
`read_native_transcription21`. Gli export restano in memoria e non spostano il playhead. La
trascrizione è non bloccante: il job è legato a clip, sorgente e modalità speaker; il poll è
read-only, accetta soltanto un risultato più recente del transcript preesistente e termina in
`TIMED_OUT` dopo trenta minuti senza un risultato fresco.

Stato operativo E09: progetto `ARPHE_E09_MIODOTTORE_REVIEWS_16X9`; Gate C V5 e timeline
`ARPHE_E09_16X9_GATE_D_V1` sono baseline da conservare. Dal 2026-09-11 il runtime installato
espone 30 azioni, inclusa `create_review_sequence_v2` e il wrapper compatibile
`create_review_sequence`; diagnostica grafo/frame è validata. La V2 usa
una sola composition, divide fino a 9.000 frame in finestre consecutive e ha superato la verifica visuale sulla timeline
`ARPHE_E09_16X9_SEQUENCE_V5`. `CAP_MOTION` è attiva nella config locale del test; la correzione
BezierSpline è applicata anche alle animazioni. Il retest del 2026-09-14 sulla timeline
`ARPHE_E09_16X9_GATE_E_RETEST_V2` ha verificato quattro ingressi `ARPHE_SOFT_DROP` tramite
catture iniziali/intermedie/finali. Il successivo fix usa finestre sovrapposte di 10 frame e
anima l'opacità sul Transform della sola card, non sul Merge della catena. La timeline
`ARPHE_E09_16X9_GATE_E_OVERLAP_V2` ha confermato card visibili ai confini 37/75/112 e fino al
frame finale 149. La transizione sequenziale è PASS; `ARPHE_PAPER_STACK` resta un gate distinto.

Dal 2026-09-24, quando una composizione richiede oltre 150 frame, il bridge usa il carrier
interno `arphe_fusion_carrier_5m.mp4`: Resolve riceve prima un clip tecnico con la durata
richiesta e poi un Fusion Clip sopra di esso. Il canvas ARPHÈ lo copre integralmente. La durata
è quindi automatica fino a 9.000 frame (5 minuti a 30 fps), senza trim manuale in timeline.
Per `create_review_sequence_v2`, `total_duration_frames: 0` (il valore predefinito) assegna a
ciascuna card il proprio tempo di lettura: quattro parole al secondo più un secondo, minimo tre,
standard massimo dodici secondi, e una breve
sovrapposizione fra le card. Le card non aggiungono un'etichetta se `small_label` viene
omesso: è il comportamento raccomandato per recensioni anonime, senza medico o dicitura
“Paziente verificato”. Gli oggetti opzionali `intro` e `cta` aggiungono rispettivamente
un'apertura (per esempio `Dicono di noi` / `su MioDottore`) e una end-card ARPHÈ burgundy
di almeno quattro secondi, senza estendere manualmente la timeline.

Pubblicazione UI: **35 AZIONI CONFERMATE** il 2026-09-15, incluse le cinque primitive longform.
Il runtime reale espone `CAP_LONGFORM=true` ed è stato verificato con `/readyz` HTTP 200, `ping` e
`get_feature_flags`. I task già aperti possono conservare il catalogo precedente: usare un nuovo
contesto per il primo test delle azioni appena pubblicate.

Stato codice successivo: **40 AZIONI / 53 TEST PASS**. Le azioni audio/export, il preset edge fade e il
parametro `enhanced_audio_path` richiedono ancora **Aggiorna** nella scheda amministrativa dell'app;
fino a quel momento la versione attiva mostra correttamente 35 azioni.

Procedura di aggiornamento app ChatGPT già verificata: prima reinstallare la copia runtime con
`install_on_segreteria.ps1` e riavviare in modalità `Creative03`; poi, nella scheda dell'app già
attivata, usare **Modifica → Vedi dettagli → Aggiorna** e attendere il caricamento completo.
L'elenco pubblicato è passato da 28 a 29 azioni per la prima primitiva; il runtime locale è poi
passato a 30 con la firma versionata, ancora da confermare nella console. Per un'app già presente
in **Attivate**, il salvataggio
aggiorna direttamente la versione attiva: in questo flusso non compare un secondo pulsante
**Pubblica**. La pagina amministrativa può richiedere circa 30 secondi o più a causa del numero
di app/azioni; non ricaricarla durante l'attesa.

## Selezione Reel podcast

La superficie pubblica usa pochi comandi completi: ispezione, preparazione/marker, ispezione job,
review completa, applicazione/ripresa, chiusura e apprendimento. `CAP_EDITORIAL_SELECTION` è
`false` per default. La segreteria ascolta ogni coppia `Rxx_IN/Rxx_OUT`, non modifica i marker e
risponde una volta con decisione e motivo per tutti i candidati. Stati `BLOCKED`,
`FAILED_RECOVERABLE` o `STALE` richiedono assistenza tecnica; non avviare un secondo job sulla
stessa timeline. Il profilo condiviso può cambiare soltanto dopo approvazione `ALESSIO` e revisione
esplicita della patch; motivi, trascrizioni e percorsi restano locali.

## Pulizia YouTube Studio Carabellese

`CARABELLESE_YOUTUBE_CLEANUP` lavora sulla sola timeline originale 1920×1080 agli FPS della
sorgente, con playback uguale agli FPS timeline. La v1 non aggiunge CTA, Graphic Kit, grafiche o
render: individua inizio/fine reali, riduce pause lunghe e segnala indicazioni editoriali parlate.
`CAP_CARABELLESE_CLEANUP` parte `false` e resta separata su ogni PC.

La segreteria ascolta i marker e risponde in un solo messaggio: una decisione con motivo per ogni
boundary e indicazione, più una decisione batch con motivo per le pause. Non sposta i marker e non
avvia un secondo job. Dopo l'approvazione, il bridge esporta il checkpoint `.drt`, applica e
verifica sulla stessa timeline; stati `BLOCKED`, `FAILED_RECOVERABLE` o `STALE` passano ad Alessio
o a personale tecnico. Le soglie possono essere descritte in modo più semplice durante la
calibrazione, ma i valori eseguiti restano quelli del contratto versionato.
# Render batch sicuri

I render nuovi seguono il percorso chiuso `validate_editorial_brief` →
`prepare_render_batch` → `approve_render_batch` → `start_render_batch` →
`verify_render_batch`. `render_preview`, `start_longform_exports` e il vecchio
pacchetto pubblicabile non avviano più render direttamente. Dopo l'aggiornamento
del bridge occorre aggiornare lo schema strumenti nell'app prima dei test live.
## Sottotitoli Vertical Social approvati

Il percorso approvato è l'azione generica `CAPTIONS` dopo picture lock. Il grafo Fusion usa
Satoshi maiuscolo, due sole misure (`0.050` standard e `0.065` evidenza), sfondo bordeaux
karaoke e massimo due righe. Se una frase non entra, viene divisa temporalmente: niente fitting
dinamico e nessun comando dedicato a un video.

Vedi `docs/16_CAPTION_ENGINE_AND_MOBILE_SUBTITLES.md` dalla radice della repository.

## Ricerca visuale nell'archivio B-roll

Dalla chat si può chiedere «Cerca tre dettagli del manipolo laser, due secondi ciascuno».
`search_broll_archive` confronta il testo italiano con fotogrammi dei video locali e restituisce
fino a tre estratti con anteprima GIF, nome file, intervallo sorgente e frequenza originale.
La durata richiesta usa i fotogrammi della timeline verticale a 30 fps (1–120, default 60).
Le finestre indicizzate durano al massimo quattro secondi. Il punteggio ordina i candidati.
Verificare visivamente il dispositivo prima di usarlo in un video clinico.

### Preparazione sul PC di montaggio

Usare la copia del bridge che contiene le modifiche locali più recenti. Se un altro montaggio
o aggiornamento è in corso, completarlo prima di intervenire sul runtime. Integrare il commit
sul ramo della postazione, con il normale backup e la procedura di riavvio del profilo.
I due comandi richiedono `CAP_VERTICAL_SOCIAL`. L'indice risiede accanto a `state_path`.

Nell'ambiente Python del bridge, installare le dipendenze opzionali e preparare una volta i due
snapshot compatibili. Il seguente esempio PowerShell usa le revisioni provate insieme.
Eseguire dalla directory di Creative03 con il suo ambiente Python attivo.

```powershell
python -m pip install -r requirements-broll.txt
$modelRoot = Join-Path $env:LOCALAPPDATA 'ARPHE\BrollModels'
$imageModel = Join-Path $modelRoot 'clip-image'
$textModel = Join-Path $modelRoot 'clip-italiano'
hf download sentence-transformers/clip-ViT-B-32 --revision 327ab6726d33c0e22f920c83f2ff9e4bd38ca37f --local-dir $imageModel --include "*.json" "*.txt" "*.safetensors" --exclude "onnx/*" "openvino/*"
hf download sentence-transformers/clip-ViT-B-32-multilingual-v1 --revision 58edf8cada9e398793dca955574a48cbb7f18be2 --local-dir $textModel --include "*.json" "*.txt" "*.safetensors" --exclude "onnx/*" "openvino/*"
python scripts/index_broll.py --config "<creative_config.json della postazione>" --folder "<cartella B-roll locale>" --image-model $imageModel --text-model $textModel
```

Scegliere una cartella leggibile sul PC e compresa nelle `media_roots` del profilo. L'indice
usa immagini campionate dai video e si aggiorna rilanciando lo stesso comando dopo l'aggiunta
di nuovi file. L'analisi e la ricerca usano i modelli in locale. Il bridge restituisce
alla chat solo le anteprime richieste e i dati dei candidati. Il riepilogo dell'indicizzatore
indica i file con timestamp variabili o discontinui che richiedono una copia a frequenza costante.

### Prova in timeline

1. Aggiornare il catalogo dell'app personale e verificare la presenza dei due nuovi comandi.
2. Richiedere uno spezzone di due secondi e confrontare le anteprime. Selezionare un candidato
   con `select_broll_candidate`, gli stessi estremi sorgente ricevuti e il frame di destinazione.
   Per collocarlo su una frase utilizzare il timestamp del montaggio interessato.
3. Passare l'azione restituita a `prepare_vertical_social_plan` e usare la normale approvazione
   e applicazione sul montaggio provvisorio. La selezione da sola prepara l'azione.
4. Per il primo collaudo verificare la posizione e la durata dell'inserto, la voce originale e
   l'immagine a inizio e fine. Ripetere con una sorgente di frequenza diversa se presente.
