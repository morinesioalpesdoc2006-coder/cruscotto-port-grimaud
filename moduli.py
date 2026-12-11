"""
Moduli ufficiali dei registri (Agenzia delle Dogane) compilati con i dati dei Contrassegni.

Richiesta di Ed (10/12/2026): oltre ai registri come sono nel cruscotto, scaricare i suoi 5 moduli Word compilati:
  1. Carico e scarico materie prime (alcol): carico = rimanenza + acquisti; scarico = alcol usato nelle lavorazioni.
  2. Semilavorati: carico = alcol entrato nelle lavorazioni; scarico = alcolato ottenuto.
  3. Prodotto finito: carico = semilavorati (alcolato); scarico = prodotto finito sfuso (produzioni).
  4. Prodotto finito condizionato: carico = rimanenza + prodotto finito sfuso; scarico = prodotto in bottiglie
     (Scarichi), in litri per capacità.
  5. Contrassegni: carico = rimanenze + acquisti; scarico = contrassegni messi sulle bottiglie, con serie e numeri.
Il registro Bottiglie non serve.

I modelli (cartella `modelli/`) sono i moduli di Ed senza dati: la ditta, il deposito, il codice ditta e l'anno
sono segnaposto («DITTA», «DEPOSITO», «CODICE_DITTA», «ANNO») e si riempiono con i «Dati della ditta e formati» (il
repository è pubblico: i dati della ditta stanno solo nell'archivio dei Contrassegni).
"""
from __future__ import annotations

import copy
import datetime as dt
import io
import re
import unicodedata
from pathlib import Path

import contrassegni as c

CARTELLA = Path(__file__).with_name("modelli")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MODELLI = {           # chiave → (file del modello, nome del file compilato)
    "materie_prime": ("1 - Registro carico e scarico materie prime.docx", "1 - Registro CARICO E SCARICO MATERIE PRIME"),
    "semilavorati": ("2 - Registro semilavorati.docx", "2 - Registro SEMILAVORATI"),
    "prodotto_finito": ("3 - Registro prodotto finito.docx", "3 - Registro PRODOTTO FINITO"),
    "condizionato": ("4 - Registro prodotto finito condizionato.docx", "4 - Registro PRODOTTO FINITO CONDIZIONATO"),
    "contrassegni": ("5 - Registro contrassegni.docx", "5 - Registro CONTRASSEGNI"),
}
# Ed (10/12/2026): sui pulsanti il numero e lo stesso nome dei suoi file Word
NOMI = {"materie_prime": "1 · Registro carico e scarico materie prime", "semilavorati": "2 · Registro semilavorati",
        "prodotto_finito": "3 · Registro prodotto finito", "condizionato": "4 · Registro prodotto finito condizionato",
        "contrassegni": "5 · Registro contrassegni"}
SEGNAPOSTO = {"DITTA": "nome", "DEPOSITO": "deposito", "CODICE_DITTA": "codice"}
ETICHETTE = ("RIPORTI", "ALCOL ETILICO", "SEMI LAVORATI", "PRODOTTO FINITO SFUSO", "PRODOTTO FINITI SFUSO",
             "PRODOTTI FINITI SFUSO", "PRODOTTI FINITI CONDIZIONATI")


# --------------------------------------------------------------------------- #
# Lettura e scrittura del Word
# --------------------------------------------------------------------------- #
def _testo(el) -> str:
    return "".join(t.text or "" for t in el.iter(W + "t"))


def _norm(testo: str) -> str:
    testo = unicodedata.normalize("NFKD", testo).encode("ascii", "ignore").decode()
    return " ".join(testo.lower().split())


def tabelle_dati(doc) -> list:
    """Le tabelle dei fogli (anche quelle dentro un'altra tabella), in ordine: quelle con "Progressivi" o "Serie"."""
    from docx.table import Table
    tutte = [Table(t, doc) for t in doc.element.body.iter(W + "tbl")]
    return [t for t in tutte if len(t.rows) >= 5 and re.search(r"progressivi|serie", _norm(_testo(t._tbl)))]


def celle(riga) -> dict[int, object]:
    """Celle di una riga per colonna della griglia (le celle unite compaiono una volta, alla prima colonna)."""
    out, prima = {}, None
    for g, cella in enumerate(riga.cells):
        if cella._tc is not prima:
            out[g] = cella
            prima = cella._tc
    return out


def scrivi(cella, testo) -> None:
    """Scrive nella cella mantenendo il carattere del modello (primo run o segno di paragrafo)."""
    from docx.shared import Pt
    testo = "" if testo is None else str(testo)
    p = cella.paragraphs[0]
    for altro in cella.paragraphs[1:]:
        altro._p.getparent().remove(altro._p)
    esistenti = list(p._p.iter(W + "t"))      # anche dentro smartTag e collegamenti, che p.runs non vede
    if esistenti:
        esistenti[0].text = testo
        esistenti[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        for altro in esistenti[1:]:
            altro.text = ""
        return
    if not testo:
        return
    corsa = p.add_run(testo)
    marca = p._p.pPr.find(W + "rPr") if p._p.pPr is not None else None
    if marca is not None:
        corsa._r.insert(0, copy.deepcopy(marca))
    else:
        corsa.font.size = Pt(8)


def sostituisci_in_paragrafo(p, vecchio: str, nuovo: str) -> bool:
    """Sostituisce `vecchio` anche se è spezzato su più run, toccando solo i caratteri interessati: le tabulazioni
    e gli altri pezzi del paragrafo restano dove sono (es. il piè di pagina "DENOMINAZIONE… ⇥ CODICE DITTA…")."""
    cambiato = False
    while True:
        pezzi = list(p.iter(W + "t"))
        testo = "".join(x.text or "" for x in pezzi)
        inizio = testo.find(vecchio)
        if inizio < 0 or not vecchio:
            return cambiato
        fine, pos, messo = inizio + len(vecchio), 0, False
        for x in pezzi:
            s = x.text or ""
            a, b = pos, pos + len(s)
            pos = b
            if b <= inizio or a >= fine:
                continue
            taglio_da, taglio_a = max(inizio, a) - a, min(fine, b) - a
            x.text = s[:taglio_da] + ("" if messo else nuovo) + s[taglio_a:]
            x.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            messo = True
        cambiato = True


def sostituisci(doc, valori: dict[str, str]) -> None:
    """Sostituisce i segnaposto «NOME» in tutti i paragrafi."""
    for p in doc.element.body.iter(W + "p"):
        if "«" in _testo(p):
            for k, v in valori.items():
                sostituisci_in_paragrafo(p, f"«{k}»", v)


# --------------------------------------------------------------------------- #
# Struttura di un foglio
# --------------------------------------------------------------------------- #
class Foglio:
    """Un foglio dei registri 1-4: intestazione, righe di etichetta (Riporti, ALCOL ETILICO…), righe dei dati,
    riga dei Progressivi; `colonne` = nome del dato → colonna della griglia."""

    def __init__(self, tabella, sezione: str):
        self.tabella, self.sezione = tabella, sezione
        righe = list(tabella.rows)
        self.testa = next(i for i, r in enumerate(righe) if any(_norm(x.text) == "data" for x in celle(r).values()))
        self.progressivi = next(i for i, r in enumerate(righe) if "progressivi" in _norm(_testo(r._tr)))
        def di_etichetta(riga) -> bool:
            """"Riporti", oppure una cella che è proprio l'etichetta (ALCOL ETILICO…) in una riga senza numeri:
            nei moduli di esempio le righe dei dati possono dire "Alcol Etilico" ma hanno sempre dei numeri."""
            testi = [" ".join(x.text.split()).upper() for x in celle(riga).values()]
            return "RIPORTI" in testi or (any(x in ETICHETTE for x in testi) and not any(re.search(r"\d", x)
                                                                                            for x in testi))

        etichette = [i for i in range(self.testa + 1, self.progressivi) if di_etichetta(righe[i])]
        self.etichetta = max(etichette) if etichette else self.testa + 1
        self.prima = self.etichetta + 1
        self.colonne: dict[str, int] = {}
        self.capacita: dict[int, str] = {}     # colonna → etichetta della capacità (prodotto condizionato)
        for g, cella in celle(righe[self.testa]).items():
            n = _norm(cella.text)
            for chiave, parole in (("idrati", ("idrati",)), ("anidri", ("anidri",)), ("note", ("note",)),
                                   ("tipologia", ("tipologia", "qualita")), ("tipo", ("tipo documento",)),
                                   ("numero", ("numero",))):
                if any(p in n for p in parole) and chiave not in self.colonne:
                    self.colonne[chiave] = g
            if n == "data" and "data" not in self.colonne:
                self.colonne["data"] = g
            if n in ("grado", "g", "g°") or re.fullmatch(r"g\W?", n):
                self.colonne["grado"] = g
        sotto = celle(righe[self.testa + 1])
        for g, cella in sotto.items():
            n = _norm(cella.text)
            if n == "tipo":
                self.colonne["tipo"] = g
            elif n == "numero":
                self.colonne["numero"] = g
            elif n == "data" and g != self.colonne.get("data"):
                self.colonne["doc_data"] = g
            elif n == "mittente":
                self.colonne["mittente"] = g
        # Prodotto condizionato: sotto "TOTALE LITRI IDRATI" una colonna per capacità
        idrati = self.colonne.get("idrati")
        if idrati is not None:
            fine = min([g for g in celle(righe[self.testa]) if g > idrati] or [idrati + 1])
            for g in range(idrati, fine):
                if g in sotto and re.fullmatch(r"[\d,]+|l", _norm(sotto[g].text)):
                    self.capacita[g] = sotto[g].text.strip()

    @property
    def posti(self) -> int:
        return self.progressivi - self.prima

    def aggiungi_righe(self, quante: int) -> None:
        """Righe in più (copie di una riga vuota) prima dei Progressivi, se i dati non ci stanno."""
        righe = list(self.tabella.rows)
        modello = righe[self.prima]._tr
        for _ in range(quante):
            nuova = copy.deepcopy(modello)
            for t in nuova.iter(W + "t"):
                t.text = ""
            righe[self.progressivi]._tr.addprevious(nuova)
        self.progressivi += quante


def fogli(doc) -> dict[str, list[Foglio]]:
    """I fogli divisi in "carico" e "scarico" (l'ultima di queste parole prima o nell'intestazione del foglio)."""
    sezioni: dict[str, list[Foglio]] = {"carico": [], "scarico": []}
    testo_prima, sezione = "", "carico"
    corpo = doc.element.body
    tabelle = {t._tbl: t for t in tabelle_dati(doc)}
    for el in corpo.iter(W + "p", W + "tbl"):
        if el.tag == W + "tbl" and el in tabelle:
            righe = el.findall(W + "tr")
            # prima le parole nell'intestazione del foglio, poi quelle sopra (senza il titolo "carico e scarico");
            # se non ce ne sono, il foglio continua la sezione di prima
            for testo in (" ".join(_testo(r) for r in righe[:4]), testo_prima):
                parole = re.findall(r"\b(scarico|carico)\b", _norm(testo).replace("carico e scarico", ""))
                if parole:
                    sezione = parole[-1]
                    break
            if "progressivi" in _norm(_testo(el)):
                sezioni[sezione].append(Foglio(tabelle[el], sezione))
            testo_prima = ""
        elif el.tag == W + "p" and not any(a in tabelle for a in el.iterancestors(W + "tbl")):
            testo_prima += " " + _testo(el)
    return sezioni


# --------------------------------------------------------------------------- #
# Numeri come nei moduli
# --------------------------------------------------------------------------- #
def num(x) -> str:
    """1078 · 551,93 · 51,20 (senza separatore delle migliaia, come scrive Ed nei moduli)."""
    if x is None or x == "":
        return ""
    x = round(float(x), 2)
    if x == int(x):
        return str(int(x))
    return f"{x:.2f}".replace(".", ",")


def data(iso: str | None) -> str:
    return c.data_it(iso) if iso else ""


def capacita(f) -> str:
    return c.numero(float(f), 3).replace(".", ",")


# --------------------------------------------------------------------------- #
# Compilazione dei registri 1-4
# --------------------------------------------------------------------------- #
def compila_fogli(fg: list[Foglio], righe: list[dict], formati_cap: list[str] | None = None) -> list[str]:
    """Scrive le righe nei fogli di una sezione, con Riporti e Progressivi; restituisce gli avvisi."""
    avvisi = []
    if not fg:
        return avvisi
    totali_chiavi = ["idrati", "anidri"]
    cap_col: dict[str, int] = {}
    if fg[0].capacita and formati_cap is not None:
        colonne = sorted(fg[0].capacita)
        usati = formati_cap[:len(colonne)]
        if len(formati_cap) > len(colonne):
            avvisi.append(f"Il modulo ha solo {len(colonne)} colonne per le capacità: i formati "
                          f"{', '.join(capacita(f) + ' L' for f in formati_cap[len(colonne):])} sono nelle note.")
        cap_col = dict(zip(usati, colonne))
    posti = sum(f.posti for f in fg)
    if len(righe) > posti:
        fg[-1].aggiungi_righe(len(righe) - posti)
        avvisi.append(f"Righe in più nell'ultimo foglio: {len(righe) - posti} (i fogli del modello erano pieni).")
    progressivi = {k: 0.0 for k in totali_chiavi} | {f"cap_{f}": 0.0 for f in cap_col}
    i = 0
    for n, foglio in enumerate(fg):
        tab = list(foglio.tabella.rows)
        if cap_col:                  # le capacità usate nell'intestazione (le colonne in più restano vuote)
            sotto = celle(tab[foglio.testa + 1])
            per_colonna = {g: f for f, g in cap_col.items()}
            for g in foglio.capacita:
                scrivi(sotto[g], f"{capacita(per_colonna[g])} L" if g in per_colonna else "")
        blocco = righe[i:i + foglio.posti]
        if not blocco and n:
            break
        etichetta = celle(tab[foglio.etichetta])
        if n:                          # Riporti: i progressivi del foglio prima
            for k in totali_chiavi:
                if k in foglio.colonne and not (cap_col and k == "idrati"):
                    scrivi(etichetta[foglio.colonne[k]], num(progressivi[k]))
            for f, g in cap_col.items():
                scrivi(etichetta[g], num(progressivi[f"cap_{f}"]))
        for riga, dati_riga in zip(tab[foglio.prima:foglio.progressivi], blocco):
            cs = celle(riga)
            for k, g in foglio.colonne.items():
                if cap_col and k == "idrati":     # i litri vanno nelle colonne delle capacità
                    continue
                if k in dati_riga and g in cs:
                    scrivi(cs[g], dati_riga[k] if isinstance(dati_riga[k], str) else num(dati_riga[k]))
            note = [dati_riga.get("note", "")]
            for f, litri in dati_riga.get("capacita", {}).items():
                if f in cap_col:
                    scrivi(cs[cap_col[f]], num(litri))
                    progressivi[f"cap_{f}"] += litri
                elif litri:
                    note.append(f"{capacita(f)} L: {num(litri)} L")
            if "note" in foglio.colonne and any(note):
                scrivi(cs[foglio.colonne["note"]], " · ".join(x for x in note if x))
            for k in totali_chiavi:
                if isinstance(dati_riga.get(k), (int, float)):
                    progressivi[k] += dati_riga[k]
        prog = celle(tab[foglio.progressivi])
        for k in totali_chiavi:
            if cap_col and k == "idrati":
                continue
            if k in foglio.colonne and foglio.colonne[k] in prog:
                scrivi(prog[foglio.colonne[k]], num(progressivi[k]))
        for f, g in cap_col.items():
            if g in prog:
                scrivi(prog[g], num(progressivi[f"cap_{f}"]))
        i += foglio.posti
    return avvisi


def _movimenti(dati: dict, anno: int, tipo: str) -> list[dict]:
    return [m for m in c.ordina(dati["movimenti"]) if m["tipo"] == tipo and m["data"][:4] == str(anno)]


def _grado_medio(idrati: float, anidri: float) -> float | None:
    return round(anidri / idrati * 100, 2) if idrati else None


def righe_registri(dati: dict, anno: int) -> dict[str, dict[str, list[dict]]]:
    """Le righe di carico e scarico dei registri 1-4 per l'anno (esercizio)."""
    r = c.riepiloga(dati, dt.date(anno, 1, 1), dt.date(anno, 12, 31))
    inizio = f"01/01/{anno}"
    a = r.alcol
    carico_mp = []
    if a["iniziale"]:
        carico_mp.append({"data": inizio, "tipologia": f"Alcol etilico rimanenza {anno - 1}", "idrati": a["iniziale"],
                          "grado": num(_grado_medio(a["iniziale"], a["iniziale_anidri"])),
                          "anidri": a["iniziale_anidri"]})
    for m in _movimenti(dati, anno, c.ACQUISTO_ALCOL):
        g = c.grado_alcol(m)
        carico_mp.append({"data": data(m["data"]), "tipo": m.get("doc_tipo") or "", "numero": m.get("doc_numero", ""),
                          "doc_data": data(m.get("doc_data")), "mittente": m.get("mittente", ""),
                          "tipologia": m.get("tipologia") or c.TIPOLOGIA_ALCOL, "idrati": float(m["litri"]),
                          "grado": num(g), "anidri": c.anidri(m["litri"], g),
                          "note": " ".join(x for x in (m.get("documento", ""), m.get("note", "")) if x)})
    lavorazioni = _movimenti(dati, anno, c.LAVORAZIONE)
    alcol_usato = [{"data": data(m["data"]), "tipologia": "Alcol etilico", "idrati": float(m["alcol_litri"]),
                    "grado": num(c.grado_alcol(m)), "anidri": c.anidri(m["alcol_litri"], c.grado_alcol(m)),
                    "note": m.get("note", "")} for m in lavorazioni]
    alcolato = [{"data": data(m["data"]), "tipologia": "Semilavorato", "idrati": float(m["alcolato_litri"]),
                 "grado": f"{float(m['percentuale']):.2f}".replace(".", ","),
                 "anidri": float(m["alcolato_litri"]) * float(m["percentuale"]) / 100, "note": m.get("note", "")}
                for m in lavorazioni if m.get("alcolato_litri") and m.get("percentuale")]
    semilavorati_in = [dict(x, tipologia="Semilavorati") for x in alcolato]
    sfuso = []
    for m in _movimenti(dati, anno, c.PRODUZIONE):
        for g, litri in sorted(m["litri"].items(), key=lambda x: float(x[0])):
            if litri:
                sfuso.append({"data": data(m["data"]), "tipologia": "Prodotto finito sfuso", "grado": num(g),
                              "idrati": float(litri), "anidri": float(litri) * float(g) / 100,
                              "note": m.get("note", "")})
    carico_cond = [{"data": inizio, "tipologia": f"Rimanenza {anno - 1}", "grado": num(g), "idrati": v["iniziale"],
                    "anidri": v["iniziale"] * float(g) / 100}
                   for g, v in sorted(r.prodotto.items(), key=lambda x: float(x[0])) if v["iniziale"]] + sfuso
    condizionati = []
    for m in _movimenti(dati, anno, c.SCARICO):
        litri = c.litri_scarico(m)
        totale = sum(litri.values())
        condizionati.append({"data": data(m["data"]), "tipo": m.get("doc_tipo", "") if m.get("doc_numero") else "",
                             "numero": m.get("doc_numero", ""), "tipologia": "Prodotto condizionato",
                             "grado": num(m["gradazione"]), "idrati": totale,
                             "anidri": totale * float(m["gradazione"]) / 100, "capacita": litri,
                             "note": m.get("note", "")})
    return {"materie_prime": {"carico": carico_mp, "scarico": alcol_usato},
            "semilavorati": {"carico": alcol_usato, "scarico": alcolato},
            "prodotto_finito": {"carico": semilavorati_in, "scarico": sfuso},
            "condizionato": {"carico": carico_cond, "scarico": condizionati}}


# --------------------------------------------------------------------------- #
# Registro 5: contrassegni
# --------------------------------------------------------------------------- #
def righe_contrassegni(dati: dict, anno: int) -> dict[str, list[dict]]:
    r = c.riepiloga(dati, dt.date(anno, 1, 1), dt.date(anno, 12, 31))
    carico = []
    lotti = dati["iniziali"]["contrassegni"].get("lotti", [])
    for k in r.contrassegni_chiavi:
        quanti = r.contrassegni[k]["iniziale"]
        if quanti:
            f = k
            # Serie e numeri delle rimanenze (Rimanenza iniziale): solo se i lotti fanno proprio la rimanenza al
            # 1° gennaio, cioè se nel frattempo non ne sono stati usati (anni dopo il primo).
            suoi = [x for x in lotti if c.kc(x["formato"]) == k]
            if suoi and sum(x["numero_a"] - x["numero_da"] + 1 for x in suoi) == quanti:
                for x in suoi:
                    carico.append({"data": f"01/01/{anno}", "documento": "Rimanenze iniziali", "formato": c.kf(f),
                                   "quantita": x["numero_a"] - x["numero_da"] + 1, "serie": x.get("serie", ""),
                                   "da": x["numero_da"], "a": x["numero_a"]})
                continue
            carico.append({"data": f"01/01/{anno}", "documento": "Rimanenze iniziali",
                           "formato": c.kf(f), "quantita": quanti, "serie": c.serie_contrassegno(dati, k)})
    for m in _movimenti(dati, anno, c.CARICO_CONTRASSEGNI):
        carico.append({"data": data(m["data"]), "formato": c.kf(m["formato"]), "quantita": m["quantita"],
                       "documento": m.get("documento") or "Acquisto",
                       "serie": m.get("serie") or c.serie_contrassegno(dati, c.kc(m["formato"])),
                       "da": m.get("numero_da"), "a": m.get("numero_a")})
    scarico = []
    for m in _movimenti(dati, anno, c.SCARICO):
        for f, n in m["bottiglie"].items():
            if n:
                lotto = m.get("lotti", {}).get(f, {})
                scarico.append({"data": data(m["data"]), "formato": c.kf(f), "quantita": n,
                                # su una riga sola, come nel modulo ("Nota di consegna 12"): la data ha la sua colonna
                                "documento": " ".join(x for x in (m.get("doc_tipo", ""), m.get("doc_numero", ""))
                                                      if x) if m.get("doc_numero") else "Scarico bottiglie",
                                "serie": lotto.get("serie") or c.serie_contrassegno(dati, c.kc(f)), "da": lotto.get("numero_da"),
                                "a": lotto.get("numero_a")})
    return {"carico": carico, "scarico": scarico}


def compila_contrassegni(doc, righe: dict[str, list[dict]]) -> list[str]:
    avvisi = []
    sezioni: dict[str, list] = {"carico": [], "scarico": []}
    for t in tabelle_dati(doc):
        sezione = "scarico" if "scarico" in _norm(t.rows[0].cells[0].text) else "carico"
        sezioni[sezione].append(t)
    for sezione, tabs in sezioni.items():
        if not tabs:
            continue
        dati_sez = righe[sezione]
        cap_col = sorted(g for g, cl in celle(tabs[0].rows[0]).items() if "capacit" in _norm(cl.text))
        formati = sorted({x["formato"] for x in dati_sez}, key=float)
        tutti = sorted({x["formato"] for r in righe.values() for x in r}, key=float)
        if len(tutti) <= len(cap_col):   # stesse colonne in carico e scarico, se ci stanno
            formati = tutti
        if len(formati) > len(cap_col):
            avvisi.append(f"Contrassegni ({sezione}): il modulo ha {len(cap_col)} colonne di capacità, i formati "
                          f"in più hanno solo la quantità.")
        posizione = dict(zip(formati, cap_col))
        posti = sum(len(t.rows) - 3 for t in tabs)
        if len(dati_sez) > posti:
            ultima = tabs[-1]
            modello = ultima.rows[-1]._tr
            for _ in range(len(dati_sez) - posti):
                nuova = copy.deepcopy(modello)
                for x in nuova.iter(W + "t"):
                    x.text = ""
                ultima._tbl.append(nuova)
            avvisi.append(f"Contrassegni ({sezione}): {len(dati_sez) - posti} righe in più nell'ultimo foglio.")
        righe_tab = [rw for t in tabs for rw in list(t.rows)[3:]]
        for t in tabs:
            testa = celle(t.rows[0])
            for g in cap_col:
                f = next((f for f, gg in posizione.items() if gg == g), None)
                scrivi(testa[g], f"capacità {capacita(f)} l" if f else "capacità")
        for n, (rw, x) in enumerate(zip(righe_tab, dati_sez), start=1):
            cs = celle(rw)
            scrivi(cs[0], str(n))
            scrivi(cs[1], x["data"])
            scrivi(cs[2], x["documento"])
            scrivi(cs[3], x.get("serie", ""))
            g = posizione.get(x["formato"])
            if g is not None:
                scrivi(cs[g], "" if x.get("da") is None else str(x["da"]))
                scrivi(cs[g + 1], "" if x.get("a") is None else str(x["a"]))
            scrivi(cs[max(cs)], num(x["quantita"]))
        for n, rw in enumerate(righe_tab[len(dati_sez):], start=len(dati_sez) + 1):
            scrivi(celle(rw)[0], str(n))
    return avvisi


# --------------------------------------------------------------------------- #
# Insieme
# --------------------------------------------------------------------------- #
def dati_mancanti(chiave: str, dati: dict, anno: int) -> list[str]:
    """Ed (10/12/2026): cosa manca per compilare bene il modulo, da dire PRIMA di scaricarlo. Ogni voce dice dove
    si rimedia (Modifica, Rimanenza iniziale, Dati della ditta e formati)."""
    mancano = []
    ditta = dati.get("ditta", {})
    vuoti = [nome for campo, nome in (("nome", "denominazione"), ("deposito", "deposito"), ("codice", "codice ditta"))
             if not ditta.get(campo)]
    if vuoti:
        mancano.append(f"Dati della ditta: {', '.join(vuoti)} (Registri → Strumenti → Dati della ditta e formati).")

    def acquisti_alcol():
        for m in _movimenti(dati, anno, c.ACQUISTO_ALCOL):
            buchi = [] if m.get("documento") else [n for campo, n in (("doc_numero", "numero del documento"),
                                                                       ("doc_data", "data del documento"),
                                                                       ("mittente", "mittente")) if not m.get(campo)]
            if buchi:
                mancano.append(f"Acquisto di alcol del {data(m['data'])}: manca {', '.join(buchi)} (Modifica).")

    def lavorazioni():
        for m in _movimenti(dati, anno, c.LAVORAZIONE):
            if not (m.get("alcolato_litri") and m.get("percentuale")):
                mancano.append(f"Lavorazione del {data(m['data'])}: mancano i litri di alcolato o la percentuale "
                               "(Modifica).")

    def scarichi_documento():
        for m in _movimenti(dati, anno, c.SCARICO):
            if not m.get("doc_numero"):
                mancano.append(f"Scarico del {data(m['data'])}: manca il numero del documento (Modifica).")

    if chiave == "materie_prime":
        acquisti_alcol()
        lavorazioni()
    elif chiave in ("semilavorati", "prodotto_finito"):
        lavorazioni()
    elif chiave == "condizionato":
        scarichi_documento()
    elif chiave == "contrassegni":
        righe = righe_contrassegni(dati, anno)
        for x in righe["carico"]:
            etichetta = f"{c.etichetta_formato(x['formato'])}"
            buchi = [] if x.get("serie") else ["serie"]
            if x.get("documento") != "Rimanenze iniziali" and x.get("da") in (None, ""):
                buchi.append("numeri (dal … al …)")
            if buchi:
                quale = ("Rimanenze iniziali" if x.get("documento") == "Rimanenze iniziali"
                         else f"Acquisto del {x['data']}")
                dove = ("pulsante Rimanenza iniziale del registro" if quale == "Rimanenze iniziali" else "Modifica")
                mancano.append(f"Contrassegni – {quale}, {etichetta}: manca {' e '.join(buchi)} ({dove}).")
        for x in righe["scarico"]:
            buchi = [n for campo, n in (("serie", "serie"), ("da", "numeri dei contrassegni usati"))
                     if x.get(campo) in (None, "")]
            if x.get("documento") == "Scarico bottiglie":
                buchi.insert(0, "numero del documento")
            if buchi:
                mancano.append(f"Contrassegni – scarico del {x['data']}, {c.etichetta_formato(x['formato'])}: "
                               f"manca {', '.join(buchi)} (Modifica).")
    return mancano


def compila(chiave: str, dati: dict, anno: int) -> tuple[bytes, list[str]]:
    """Il modulo `chiave` compilato per l'anno: (file Word, avvisi)."""
    from docx import Document
    doc = Document(str(CARTELLA / MODELLI[chiave][0]))
    ditta = dati.get("ditta", {})
    sostituisci(doc, {k: ditta.get(v, "") for k, v in SEGNAPOSTO.items()} | {"ANNO": str(anno)})
    if chiave == "contrassegni":
        avvisi = compila_contrassegni(doc, righe_contrassegni(dati, anno))
    else:
        righe = righe_registri(dati, anno)[chiave]
        sezioni = fogli(doc)
        formati = sorted({f for x in righe["scarico"] for f in x.get("capacita", {})}, key=float)
        avvisi = (compila_fogli(sezioni["carico"], righe["carico"])
                  + compila_fogli(sezioni["scarico"], righe["scarico"], formati if chiave == "condizionato" else None))
    if not all(ditta.get(v) for v in SEGNAPOSTO.values()):
        avvisi.append("Mancano i dati della ditta: inseriscili in Registri → Strumenti → Dati della ditta e formati.")
    doc.core_properties.author = doc.core_properties.last_modified_by = "Alpes d'OC – Cruscotto"
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue(), avvisi


def nome_file(chiave: str, anno: int) -> str:
    return f"{MODELLI[chiave][1]} {anno}.docx"
