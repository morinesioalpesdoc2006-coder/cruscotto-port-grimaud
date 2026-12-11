# Cruscotto Port Grimaud – prenotazioni dell'appartamento

Un solo posto per vedere **quando l'appartamento è prenotato e quando è libero**: il cruscotto
(`cruscotto.py`, si apre nel browser, anche dal telefono). Dietro le quinte Google Calendar fa da archivio e
lo script di sincronizzazione tiene allineato **Airbnb**.

Il progetto è nato l'11/12/2026 come copia del cruscotto di un agriturismo; di quello restano l'aspetto
(colori, logo, caratteri), che verrà adattato.

## Come funziona una prenotazione

```
 Airbnb ─────────────────────────────────────────────►  CONFERMATA (date chiuse)
 Cruscotto (telefono, WhatsApp, di persona) ─────────►  CONFERMATA, oppure
                                                        DA CONFERMARE ──► Conferma / Rifiuta
```

1. **Prenotazione da Airbnb**: ogni 20 minuti lo script legge il calendario esportato dall'annuncio Airbnb e
   la copia in Google, **già confermata** (l'ospite ha pagato su Airbnb). Airbnb dà solo le date e il codice
   della prenotazione (HM…): nome, numero di persone e prezzo si aggiungono con **Modifica**.
   Se su Airbnb le date cambiano o la prenotazione viene annullata, il cruscotto si aggiorna da solo.
2. **Prenotazione presa fuori da Airbnb** (telefono, WhatsApp, di persona): si inserisce con
   **Nuova prenotazione** o con l'**assistente vocale**. Confermata = le date si chiudono subito in Google e,
   alla sincronizzazione successiva, anche su Airbnb (tramite il feed iCal che Airbnb importa).
   Da confermare = le date restano libere finché non premi **Conferma** (per esempio quando arriva la caparra).
3. Dopo ogni decisione il cruscotto prepara un **messaggio per l'ospite**, già scritto: un pulsante lo apre
   in WhatsApp (se c'è il telefono), un altro nel programma di posta (se c'è l'email).

### Le pagine del cruscotto
In basso c'è la barra con **Home** e **Prenotazioni**.

| Pagina | A cosa serve |
|---|---|
| **Home** | Il riquadro Prenotazioni, con quante sono da confermare o in ritardo |
| **Prenotazioni → Da gestire** | Le prenotazioni inserite «da confermare» |
| **Prenotazioni → Calendario** | Il mese, con le prenotazioni confermate |
| **Prenotazioni → Camere** | Il calendario dell'appartamento, con il nome dell'ospite nelle barre |
| **Prenotazioni → Tutte** | Ricerca per nome, telefono o email; filtri; modifica e annullamento |
| **Nuova prenotazione** | Quattro passi: date e notti, alloggio (libero / occupato), ospite, stato |
| **Assistente vocale** | La prenotazione in una frase, scritta o detta a voce. Capisce con regole fisse (gratis), chiede quello che manca e mostra cosa ha capito prima di salvare |

Ogni scheda mostra in alto **da dove arriva** (Airbnb, Inserita da te, Google Calendar) e lo stato.
Poi i pulsanti **Chiama**, **Scrivi**, **Modifica**, **Annulla** (e **Conferma** / **Rifiuta** per quelle da
confermare). Per le prenotazioni Airbnb date e alloggio non si cambiano dal cruscotto (li decide Airbnb), e un
annullamento va fatto **anche su Airbnb**: il cruscotto lo ricorda.

Sotto ogni elenco ci sono i pulsanti **Excel**, **Word**, **PDF** e **Invia su WhatsApp**.

| Collegamento | Cosa fa il programma | Automatico? |
|---|---|---|
| **Airbnb → cruscotto** | Legge il calendario esportato dall'annuncio: prenotazioni nuove, spostate, annullate | ✅ ogni 20 minuti |
| **cruscotto → Airbnb** | Airbnb importa il feed iCal con le date occupate dalle prenotazioni inserite a mano | ✅ (Airbnb lo rilegge ogni poche ore) |

### Cosa Airbnb non permette
Airbnb non dà accesso diretto ai privati (solo a software partner). Il calendario iCal, gratuito, contiene
**solo le date e il codice** della prenotazione: niente nome dell'ospite, telefono o prezzo. Le date
chiuse a mano su Airbnb («Non disponibile») non sono prenotazioni e non vengono importate.

---

## Regole d'uso

- Usa il **cruscotto** per inserire, confermare, rifiutare e annullare. Evita di modificare a mano gli
  eventi in Google Calendar: funziona lo stesso, ma il cruscotto è più sicuro (controlla le sovrapposizioni).
- L'appartamento ha il suo calendario Google dedicato: contiene solo le prenotazioni **confermate**.
- Le prenotazioni da confermare stanno nel calendario «Richieste da confermare»
  (`[generale] calendario_richieste`), con il nome dell'alloggio scritto nell'evento: lì non bloccano nulla.
- Rifiutate e annullate dal cruscotto vanno nel calendario **«Archivio prenotazioni»**
  (`[generale] calendario_archivio`): restano come storico e la sincronizzazione non le ricrea.
- Nel feed pubblico c'è solo «Non disponibile»: nessun nome di ospite.
- Il repository è **pubblico**: mai nomi o contatti degli ospiti, password, link privati o token nei file
  caricati. Il link del calendario Airbnb e le altre impostazioni private stanno solo nei «segreti».

---

## Configurazione (una volta)

### 1. Accesso a Google Calendar (service account, gratuito)
1. Vai su <https://console.cloud.google.com/>, crea un progetto (es. `calendari-port-grimaud`).
2. *API e servizi → Libreria* → attiva **Google Calendar API** (e **Google Drive API**, per le notifiche).
3. *API e servizi → Credenziali → Crea credenziali → Account di servizio*. Poi, nell'account creato:
   *Chiavi → Aggiungi chiave → JSON*. Scarichi un file `.json`.
4. Copia l'indirizzo email dell'account di servizio (finisce in `iam.gserviceaccount.com`).
5. Crea in Google Calendar i calendari «Port Grimaud» (l'appartamento), «Richieste da confermare» e
   «Archivio prenotazioni». Per ognuno: *Impostazioni → Condividi con persone specifiche* → aggiungi quell'email
   con il permesso **«Apportare modifiche agli eventi»**, e copia l'**ID calendario** («Integra calendario»).

### 2. Airbnb – link del calendario (quando l'annuncio c'è)
Airbnb → *Calendario* → l'annuncio → *Disponibilità* → **Sincronizza calendari** → **Esporta calendario** →
copia il link. Va in `airbnb_ical_url`. Finché l'annuncio non c'è, lascialo vuoto: il cruscotto funziona lo
stesso con le prenotazioni inserite a mano.

### 3. Repository GitHub
1. Il repository è pubblico (serve per GitHub Pages e GitHub Actions gratuiti). *Non caricare* `config.toml`
   né il `.json` delle credenziali.
2. *Settings → Pages* → Source: **Deploy from a branch**, branch `main`, cartella **`/docs`**.
3. *Settings → Secrets and variables → Actions → New repository secret*:
   - `SYNC_CONFIG` → il contenuto completo del tuo `config.toml` (parti da `config.example.toml`)
   - `GOOGLE_SERVICE_ACCOUNT_JSON` → il contenuto del file `.json` scaricato
   - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` → opzionali, per il riepilogo
4. *Actions → Sincronizza calendari → Run workflow* per il primo avvio.
5. L'avvio automatico ogni 20 minuti è **sospeso** in `.github/workflows/sync.yml` finché i segreti non sono
   pronti: va riattivato lì. Gli orari pianificati di GitHub non sono garantiti; `avvio_programmato.gs`
   (Google Apps Script, gratuito) può farla partire con regolarità: le istruzioni sono in cima al file.

### 4. Airbnb – importazione del feed
Dopo il primo avvio il feed è su `https://<utente>.github.io/cruscotto-port-grimaud/<feed_file>`.
Airbnb → *Sincronizza calendari* → **Importa calendario** → incolla quell'indirizzo.

### 5. Il cruscotto (gratuito, su Streamlit Community Cloud)

Prima di tutto puoi provarlo con dati finti, senza toccare Google:
```bash
CRUSCOTTO_DEMO=1 streamlit run cruscotto.py
```

Per usarlo davvero, anche dal telefono:
1. Vai su <https://share.streamlit.io>, accedi con l'account GitHub e scegli **Create app**.
2. Scegli il repository, il branch `main`, il file `cruscotto.py` e (in **Advanced settings**) Python 3.12.
3. In **Advanced settings → Secrets** incolla:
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

**Notifiche sul telefono.** Le iscrizioni dei telefoni stanno in un file su Google Drive condiviso come editor
con il service account: `[dati] drive_id` in `config.toml` (e il secret `NOTIFICHE_DRIVE_ID` per la
sincronizzazione). L'app installabile è in `docs/app/` (da adattare: indirizzo dell'app e chiavi).

L'app gratuita «si addormenta» dopo qualche giorno senza visite: al primo accesso basta un clic su
«Wake up» e qualche secondo di attesa.

---

## Prova in locale (facoltativa)
```bash
python -m pip install -r requirements.txt       # Python 3.11 o superiore
cp config.example.toml config.toml              # e compilalo
python sync_calendari.py --dry-run -v           # mostra cosa farebbe, senza modificare nulla
streamlit run cruscotto.py                      # apre il cruscotto nel browser
python -m unittest test_accesso.py test_notifiche.py test_tema.py test_sync.py test_archivio.py test_assistente.py test_rete_google.py
```

## Limiti da conoscere
- **Ritardo di Airbnb:** lo script gira ogni 20 minuti, ma Airbnb decide quando rileggere il nostro feed
  (di solito ogni poche ore). Per una prenotazione dell'ultimo minuto presa fuori da Airbnb, chiudi le date
  anche a mano su Airbnb.
- **Inattività:** GitHub sospende i workflow pianificati dopo 60 giorni senza attività nel repository. Ti
  avvisa via email: si riattivano con un clic.
- Se Airbnb non risponde, lo script salta solo l'importazione: il feed viene aggiornato comunque. Se Airbnb
  restituisce un calendario vuoto, non cancella in blocco le prenotazioni importate.
