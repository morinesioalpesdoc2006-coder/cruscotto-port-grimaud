/**
 * Avvio programmato della sincronizzazione – Alpes d'OC
 *
 * Gli orari pianificati di GitHub Actions non sono garantiti (nei fatti partiva circa ogni 2 ore).
 * Questo script di Google Apps Script chiede a GitHub di avviare la sincronizzazione ogni 15 minuti.
 *
 * Installazione (una volta sola):
 *   1. script.google.com → Nuovo progetto → incolla questo file al posto del contenuto.
 *   2. Impostazioni progetto (ingranaggio) → Proprietà dello script → aggiungi
 *        GITHUB_TOKEN = token GitHub "fine-grained" limitato al repository sync-calendari,
 *                       con il solo permesso "Actions: Read and write".
 *   3. Editor → scegli la funzione installaAttivatore → Esegui → autorizza.
 *
 * Se GitHub risponde con un errore (es. token scaduto) Google manda un'email di riepilogo.
 * Il token non va mai scritto qui dentro: sta solo nelle Proprietà dello script.
 */
const REPOSITORY = "morinesioalpesdoc2006-coder/sync-calendari";
const WORKFLOW = "sync.yml";
const MINUTI = 15;   // Apps Script ammette 1, 5, 10, 15 o 30

function avviaSincronizzazione() {
  const token = PropertiesService.getScriptProperties().getProperty("GITHUB_TOKEN");
  if (!token) throw new Error("Manca la proprietà GITHUB_TOKEN (Impostazioni progetto → Proprietà dello script).");
  const risposta = UrlFetchApp.fetch(
    `https://api.github.com/repos/${REPOSITORY}/actions/workflows/${WORKFLOW}/dispatches`, {
      method: "post",
      contentType: "application/json",
      headers: { Authorization: "Bearer " + token, Accept: "application/vnd.github+json" },
      payload: JSON.stringify({ ref: "main" }),
      muteHttpExceptions: true,
    });
  if (risposta.getResponseCode() !== 204) {
    throw new Error(`GitHub ha risposto ${risposta.getResponseCode()}: ${risposta.getContentText()}`);
  }
}

/** Da eseguire una volta: crea (o ricrea) l'attivatore ogni MINUTI minuti e fa subito una prova. */
function installaAttivatore() {
  ScriptApp.getProjectTriggers().forEach((t) => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger("avviaSincronizzazione").timeBased().everyMinutes(MINUTI).create();
  avviaSincronizzazione();
  Logger.log(`Fatto: sincronizzazione avviata ora e poi ogni ${MINUTI} minuti.`);
}
