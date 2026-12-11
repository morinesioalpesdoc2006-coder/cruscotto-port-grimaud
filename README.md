# Cruscotto Port Grimaud – prenotazioni e sincronizzazione

Gestisci tutte le prenotazioni da **un solo posto: il cruscotto** (`cruscotto.py`, si apre nel browser,
anche dal telefono). Dietro le quinte Google Calendar fa da archivio e lo script di sincronizzazione
tiene allineati agriturismo.it e YesAlps.

## Come funziona una prenotazione

```
 Sito web ───────┐
 agriturismo.it ─┼─►  DA CONFERMARE  ──►  Conferma  ──►  CONFERMATA (date chiuse ovunque)
 YesAlps ────────┘   (date libere)         Rifiuta   ──►  RIFIUTATA  (nell'archivio)
 Cruscotto ──────────────────────────────────────────►  CONFERMATA (o da confermare, a scelta)
```

1. **Arriva una richiesta**, dal sito, da agriturismo.it o da YesAlps. Compare nel cruscotto in
   *Prenotazioni → Da gestire* e sta nel calendario Google delle richieste (`[yesalps].calendario_richieste`,
   "Richieste da confermare"): **non blocca nessuna data**. Le richieste che il sito scrive nel calendario
   dell'alloggio vengono spostate lì alla sincronizzazione successiva (entro un quarto d'ora).
2. **Conferma** dal cruscotto quando è arrivata la caparra: la prenotazione passa nel calendario
   dell'alloggio e le date si chiudono ovunque (sul sito subito, sui portali alla sincronizzazione successiva).
3. **Rifiuta**: la richiesta va nell'archivio; le sue date non sono mai state chiuse.
4. Dopo ogni decisione il cruscotto prepara un **messaggio per l'ospite**, già scritto: un pulsante lo apre
   in WhatsApp (se c'è il telefono), un altro nel programma di posta (se c'è l'email).

Finché una richiesta non è confermata, qualcun altro può prenotare le stesse date: il cruscotto lo segnala
sulla scheda ("Date già occupate da una prenotazione confermata").

### Le pagine del cruscotto
In basso c'è la barra con **Home**, **Prenotazioni** e **Contrassegni**.

| Pagina | A cosa serve |
|---|---|
| **Home** | Due grandi riquadri: Prenotazioni (quante da confermare, quante in ritardo) e Contrassegni |
| **Prenotazioni → Da gestire** | Le richieste da confermare, in ordine di ricezione (più recenti o più vecchie) o di arrivo; le richieste YesAlps senza alloggio |
| **Prenotazioni → Calendario** | Il mese di tutti gli alloggi, con il nome dell'ospite su ogni prenotazione |
| **Calendario → Nuova prenotazione** | Mascherina per le prenotazioni arrivate fuori dalle piattaforme (telefono, WhatsApp, di persona): confermata = date chiuse su tutti i calendari |
| **Calendario → Assistente vocale** | Chat: la prenotazione in una frase, scritta o detta a voce («Mario Rossi, Panorama dal 24 al 27 dicembre, 4 persone»). Capisce con regole fisse (gratis), chiede quello che manca e mostra cosa ha capito prima di salvare |
| **Prenotazioni → Tutte** | Ricerca per nome, telefono o email; filtri; modifica e annullamento |
| **Nuova prenotazione** | Quattro passi: date e notti, alloggio (libero / occupato), ospite, stato |
| **Contrassegni** | Registri di alcol, bottiglie e contrassegni |

Ogni scheda mostra in alto **da dove arriva** (Sito alpesdoc.com, agriturismo.it, YesAlps, Google Calendar) e,
a destra, lo stato, **quando è arrivata** e **entro quando gestirla** (7 giorni). Poi i pulsanti:
- **Chiama** (apre il telefono) e **Scrivi**: apre un'email già impostata in Outlook sul web (Microsoft 365),
  che parte dalla casella con cui sei entrato. In `[cruscotto]`: `email_mittente` è la casella da usare
  (mostrata come promemoria), `email_programma = "mailto"` usa invece il programma di posta del dispositivo;
- **Conferma** (verde) · **Modifica** (ocra: date, alloggio, dati dell'ospite, prezzo e note, per gli accordi
  presi dopo, per esempio in chat) · **Rifiuta** (rosso). Le prenotazioni confermate hanno **Modifica** e **Annulla**.

**Promemoria a 7 giorni.** Se una richiesta resta senza risposta per 7 giorni, sulla scheda compare
"Scaduta" in rosso, in Home "N in ritardo" e sul telefono arriva una notifica (una sola volta per richiesta).

Sotto ogni elenco (prenotazioni, calendario del mese, registri, movimenti, % alcolato) ci sono tre pulsanti:
**Excel**, **PDF** (con logo, pronto da stampare; il calendario esce come griglia del mese) e
**Invia su WhatsApp**: dal telefono apre il menu Condividi con il PDF allegato, dal computer apre WhatsApp
con l'elenco in testo. L'aspetto riprende colori, logo e caratteri del sito (`stile.py`, `.streamlit/config.toml`).

| Piattaforma | Cosa fa il programma | Automatico? |
|---|---|---|
| **Sito web** | Le richieste che il sito scrive in Google Calendar compaiono nel cruscotto | ✅ |
| **agriturismo.it → cruscotto** | Ogni 15 minuti legge il calendario esportato dal portale; le nuove prenotazioni entrano "da confermare" | ✅ |
| **cruscotto → agriturismo.it** | Il portale importa il feed iCal con le date occupate | ✅ |
| **YesAlps → cruscotto** | Legge richieste e prenotazioni via AlpineBits (GuestRequests) | ✅ se YesAlps lo supporta |
| **cruscotto → YesAlps** | Invia le disponibilità via AlpineBits | ✅ dopo l'attivazione |

### Cosa i portali non permettono (risposta all'ospite)
agriturismo.it e YesAlps **non accettano conferme o rifiuti da programmi esterni**: i loro calendari
ricevono solo le date libere o occupate. Quando decidi su una prenotazione arrivata da un portale, il
cruscotto ti ricorda di rispondere all'ospite anche lì; puoi impostare il link diretto in `[cruscotto]`.
Le date invece si aggiornano da sole.

---

## Regole d'uso

- Usa il **cruscotto** per inserire, confermare, rifiutare e annullare. Evita di modificare a mano gli
  eventi in Google Calendar: funziona lo stesso, ma il cruscotto è più sicuro (controlla le sovrapposizioni).
- Ogni alloggio ha il suo calendario Google dedicato: contiene solo le prenotazioni **confermate**.
- Le richieste da confermare stanno nel calendario "Richieste da confermare" (`[yesalps].calendario_richieste`),
  con il nome dell'alloggio scritto nell'evento: lì non bloccano nulla. Alla conferma il cruscotto le sposta
  nel calendario dell'alloggio.
- Un evento creato a mano in Google Calendar conta come prenotazione confermata. Se lo segni come "Disponibile"
  non blocca agriturismo.it e YesAlps, **ma il sito alpesdoc.com lo conta comunque come occupato**: per
  liberare le date sul sito l'evento va tolto dal calendario dell'alloggio.
- Rifiutate e annullate dal cruscotto vengono spostate nel calendario **"Archivio prenotazioni"**
  (`generale.calendario_archivio`): le date tornano libere ovunque, sito compreso, e restano come storico
  (pagina Prenotazioni del cruscotto → filtro "Rifiutate e annullate"). La sincronizzazione non le ricrea.
- Nel feed pubblico c'è solo "Non disponibile": nessun nome di ospite.

---

## Configurazione (una volta, ~30 minuti)

### 1. Accesso a Google Calendar (service account, gratuito)
1. Vai su <https://console.cloud.google.com/>, crea un progetto (es. `calendari-agriturismo`).
2. *API e servizi → Libreria* → attiva **Google Calendar API**.
3. *API e servizi → Credenziali → Crea credenziali → Account di servizio*. Poi, nell'account creato: *Chiavi → Aggiungi chiave → JSON*. Scarichi un file `.json`.
4. Copia l'indirizzo email dell'account di servizio (finisce in `iam.gserviceaccount.com`).
5. In Google Calendar, per ogni calendario delle prenotazioni: *Impostazioni → Condividi con persone specifiche* → aggiungi quell'email con il permesso **"Apportare modifiche agli eventi"**.
6. Sempre nelle impostazioni del calendario, copia l'**ID calendario** (sezione "Integra calendario").

### 2. agriturismo.it – link di esportazione
Area riservata → sotto la foto dell'annuncio **Calendario → Esporta** → copia il link. Va in `agriturismo_it_export_url`.

### 3. Repository GitHub
1. Crea un repository **pubblico** (necessario per GitHub Pages gratuito) e carica questi file. *Non caricare* `config.toml` né il `.json` delle credenziali.
2. *Settings → Pages* → Source: **Deploy from a branch**, branch `main`, cartella **`/docs`**.
3. *Settings → Secrets and variables → Actions → New repository secret*:
   - `SYNC_CONFIG` → il contenuto completo del tuo `config.toml` (parti da `config.example.toml`)
   - `GOOGLE_SERVICE_ACCOUNT_JSON` → il contenuto del file `.json` scaricato
   - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` → opzionali, per il riepilogo
4. *Actions → Sincronizza calendari → Run workflow* per il primo avvio.
5. **Avvio ogni 15 minuti (consigliato).** Gli orari pianificati di GitHub non sono garantiti: nei repository
   gratuiti la sincronizzazione partiva circa ogni 2 ore. Il file `avvio_programmato.gs` è uno script di
   Google Apps Script (gratuito, nel tuo account Google) che la fa partire ogni 15 minuti; le istruzioni sono
   in cima al file. Serve un token GitHub *fine-grained* limitato a questo repository con il solo permesso
   *Actions: Read and write* (lo stesso può servire come `GITHUB_TOKEN_SYNC` del cruscotto).

### 4. agriturismo.it – importazione del feed
Dopo il primo avvio il feed è su
`https://<tuo-utente>.github.io/<nome-repository>/<feed_file>`.
Area riservata → **Calendario → Importa** → incolla quell'indirizzo.

### 5. YesAlps

YesAlps non importa feed iCal. Aggiorna le disponibilità in automatico solo con l'**Abbonamento Premium**,
ricevendole da un gestionale tramite il protocollo **AlpineBits**. Il modulo `yesalps_alpinebits.py` fa
proprio la parte del gestionale: questo script diventa il tuo "gestionale".

**Attivazione automatica**
1. Scrivi a YesAlps (info@yesalps.com) chiedendo un collegamento AlpineBits per un software proprio.
   Per i software non in elenco YesAlps prevede una valutazione di fattibilità. Ti servono:
   indirizzo del server, utente e password, HotelCode, codice di ogni tipologia di alloggio, versione del protocollo.
2. Compila la sezione `[yesalps]` e i campi `yesalps_codice_categoria` (e `yesalps_codice_camera`, se usati) di ogni alloggio.
   Utente e password vanno nei secret `YESALPS_USER` e `YESALPS_PASSWORD`.
3. Verifica la connessione senza inviare dati:
   ```bash
   python3 sync_calendari.py --test-yesalps
   ```
   Il comando mostra cosa accetta il server: camere o tipologie, set completo o aggiornamenti parziali.
4. Imposta `attivo = true`. Da quel momento, a ogni esecuzione, lo script:
   - calcola le camere libere notte per notte per i prossimi `mesi_avanti` mesi;
   - invia a YesAlps l'intero quadro delle disponibilità (CompleteSet), ma solo se è cambiato rispetto all'ultimo invio, e comunque una volta al giorno;
   - se un calendario Google non si legge, **non invia** nulla, per non far risultare libero un alloggio occupato.

**Finché il collegamento non è attivo** (`attivo = false`), ricevi su Telegram un messaggio come:
```
🔒 YesAlps – Camera 1: CHIUDI 20/12/2026 → 23/12/2026
🔓 YesAlps – Camera 1: RIAPRI 05/01/2027 → 07/01/2027
```
Le date sono arrivo → partenza.

---

### 6. Il cruscotto (gratuito, su Streamlit Community Cloud)

Prima di tutto puoi provarlo con dati finti, senza toccare Google:
```bash
CRUSCOTTO_DEMO=1 streamlit run cruscotto.py
```

Per usarlo davvero, anche dal telefono:
1. Vai su <https://share.streamlit.io>, accedi con l'account GitHub e scegli **Create app**.
2. Scegli il repository, il branch `main`, il file `cruscotto.py` e (in **Advanced settings**) Python 3.12.
3. In **Advanced settings → Secrets** incolla (il file `segreti_streamlit_cloud.toml`, se l'hai fatto preparare,
   ha già tutto pronto; dopo l'uso cancellalo):
   ```toml
   CRUSCOTTO_PASSWORD = "una-password-lunga-a-tua-scelta"
   SYNC_CONFIG = """
   ...il contenuto di config.toml...
   """
   GOOGLE_SERVICE_ACCOUNT_JSON = """
   ...il contenuto del file .json dell'account di servizio...
   """
   # facoltativo, per sincronizzare subito dopo una conferma:
   GITHUB_TOKEN_SYNC = "github_pat_..."
   ```
4. Salva l'indirizzo dell'app nei preferiti del telefono. Senza password non entra nessuno.

**Contrassegni online.** Sul server di Streamlit i file si cancellano a ogni riavvio, quindi i dati dei
Contrassegni stanno in un file su Google Drive (account dell'agriturismo, «Contrassegni - dati del cruscotto»),
condiviso come editor con il service account: `[contrassegni] drive_id` in `config.toml`. Nel progetto Google
Cloud dev'essere abilitata anche la *Google Drive API*. Il cruscotto sul PC usa lo stesso file: i dati sono uguali
ovunque. Non modificare a mano il file su Drive.

L'app gratuita "si addormenta" dopo qualche giorno senza visite: al primo accesso basta un clic su
"Wake up" e qualche secondo di attesa. La sincronizzazione su GitHub continua comunque.

**Sincronizzazione immediata (facoltativa).** Senza token i portali si aggiornano al giro successivo (ogni 15 minuti con `avvio_programmato.gs`).
Con un token GitHub "fine-grained" limitato a questo repository (permesso *Actions: Read and write*)
e `github_repo` compilato in `[cruscotto]`, il cruscotto lancia la sincronizzazione appena confermi.

### 7. Prenotazioni da YesAlps nel cruscotto
Se YesAlps conferma che il suo server permette di leggere le prenotazioni (AlpineBits *GuestRequests*),
imposta `importa_prenotazioni = true` nella sezione `[yesalps]`. Le richieste arriveranno nel cruscotto
"da confermare" (nel calendario delle richieste: non bloccano date), con nome, contatti e note dell'ospite.
L'alloggio viene scelto in base al codice della tipologia (`yesalps_codice_categoria`); se più alloggi hanno
lo stesso codice, va nel primo libero. Le richieste senza alloggio compaiono in "Da assegnare a un alloggio".

---

## Prova in locale (facoltativa)
```bash
python3 -m pip install -r requirements.txt     # Python 3.11 o superiore
cp config.example.toml config.toml              # e compilalo
python3 sync_calendari.py --dry-run -v          # mostra cosa farebbe, senza modificare nulla
streamlit run cruscotto.py                      # apre il cruscotto nel browser
python3 -m unittest test_sync.py test_contrassegni.py test_assistente.py   # test offline
```
Consiglio: al primo collegamento con agriturismo.it lancia `--dry-run` e controlla che le prenotazioni "importate" siano davvero del portale.

## Limiti da conoscere
- **Ritardo agriturismo.it:** lo script gira ogni 15 minuti, ma agriturismo.it decide quando rileggere il feed (di solito ogni poche ore). Per le prenotazioni dell'ultimo minuto, blocca le date anche a mano. YesAlps invece riceve i dati direttamente, senza questo ritardo.
- **AlpineBits non ancora provato sul server reale:** il modulo segue la specifica ufficiale ed è testato contro un server simulato. Il primo collegamento va verificato con `--test-yesalps` e con YesAlps.
- **Inattività:** GitHub sospende i workflow pianificati dopo 60 giorni senza attività nel repository. Ti avvisa via email: si riattivano con un clic.
- Se agriturismo.it non risponde, lo script salta solo l'importazione: il feed e YesAlps vengono aggiornati comunque. Se il portale restituisce un calendario vuoto, non cancella in blocco le prenotazioni importate.
