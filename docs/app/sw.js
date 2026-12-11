// Alpes d'OC – Gestione: riceve le notifiche anche ad app chiusa (Web Push).
// I messaggi li manda la sincronizzazione (notifiche.py) e arrivano cifrati: li legge solo il telefono.

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (evento) => evento.waitUntil(self.clients.claim()));

self.addEventListener("push", (evento) => {
  let dati = {};
  try {
    dati = evento.data ? evento.data.json() : {};
  } catch (e) {
    dati = { testo: evento.data ? evento.data.text() : "" };
  }
  const lavori = [
    self.registration.showNotification(dati.titolo || "Alpes d'OC", {
      body: dati.testo || "C'è una novità nel cruscotto.",
      icon: "icona-192.png",
      tag: dati.tag || undefined,
      renotify: Boolean(dati.tag),
      lang: "it",
      data: { apri: dati.apri || "prenotazioni" },
    }),
  ];
  // Il numerino sull'icona, come le app di messaggistica: quante prenotazioni sono da gestire.
  if (typeof dati.conteggio === "number" && self.navigator.setAppBadge) {
    lavori.push(dati.conteggio > 0 ? self.navigator.setAppBadge(dati.conteggio) : self.navigator.clearAppBadge());
  }
  evento.waitUntil(Promise.all(lavori).catch(() => {}));
});

self.addEventListener("notificationclick", (evento) => {
  evento.notification.close();
  const apri = (evento.notification.data && evento.notification.data.apri) || "prenotazioni";
  const indirizzo = new URL("./?apri=" + encodeURIComponent(apri), self.registration.scope).href;
  evento.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((finestre) => {
      // App già aperta: la porto in primo piano e le dico quale pagina mostrare (se il telefono è
      // ricordato ci va da sola; se no resta dov'era, così non chiede di nuovo la password).
      for (const finestra of finestre) {
        if ("focus" in finestra) {
          finestra.postMessage({ tipo: "alpesdoc-apri", pagina: apri });
          return finestra.focus();
        }
      }
      return self.clients.openWindow(indirizzo);
    })
  );
});
