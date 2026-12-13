#!/usr/bin/env python3
"""
Veille Emprize — surveille des pages, flux RSS et agendas, repère les appels à
candidatures / tremplins / festivals, puis :
  • écrit data/veille.json (lu par l'outil Emprize Booking),
  • envoie un récapitulatif par e-mail s'il y a du nouveau.

Lancement : python veille/veille.py            (depuis la racine du dépôt)
Test sans réseau ni e-mail : python veille/veille.py --sec

Configuration par variables d'environnement (voir README) :
  IA_FOURNISSEUR   aucune | claude | compatible     (défaut : auto)
  IA_MODELE        ex. claude-haiku-5-5, qwen2.5:3b, llama-3.1-8b-instant…
  IA_URL, IA_CLE   pour une IA « compatible OpenAI » (Ollama local, Groq, Gemini…)
  ANTHROPIC_API_KEY                                 pour Claude
  SMTP_HOTE, SMTP_PORT, SMTP_UTILISATEUR, SMTP_MOT_DE_PASSE,
  MAIL_DESTINATAIRES, MAIL_EXPEDITEUR, MAIL_TOUJOURS, APP_URL
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import smtplib
import ssl
import sys
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import requests
import yaml
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ratissage  # noqa: E402

RACINE = Path(__file__).resolve().parent.parent
FICHIER_SOURCES = RACINE / "veille" / "sources.yml"
FICHIER_SORTIE = RACINE / "data" / "veille.json"
FICHIER_ETAT = RACINE / "data" / "veille-etat.json"
FICHIER_RAPPORT = RACINE / "data" / "dernier-rapport.md"

AUJOURDHUI = date.today()
UA = "Mozilla/5.0 (compatible; EmprizeVeille/1.0; veille de concerts pour un groupe local)"
MOIS = {"janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
        "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
        "janv": 1, "fevr": 2, "fev": 2, "avr": 4, "juil": 7, "sept": 9, "oct": 10, "nov": 11, "dec": 12}
TYPES = ["festival", "tremplin", "appel", "scene", "concert", "autre"]


# ----------------------------------------------------------------------------- outils
def sans_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def ident(*parts: str) -> str:
    return hashlib.sha1("|".join(sans_accents(p).strip() for p in parts).encode()).hexdigest()[:16]


def iso(d: date | None) -> str:
    return d.isoformat() if d else ""


def lire_json(p: Path, defaut):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaut


def telecharger(url: str) -> str:
    r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "fr,en;q=0.8"}, timeout=30)
    r.raise_for_status()
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding
    return r.text


def deballer_lien_google(url: str) -> str:
    """Les alertes Google renvoient vers google.com/url?url=VRAI_LIEN."""
    u = urlparse(url)
    if "google." in u.netloc and u.path == "/url":
        return parse_qs(u.query).get("url", [url])[0]
    return url


# ----------------------------------------------------------------------------- dates FR
RX_DATE_LONGUE = re.compile(
    r"\b(\d{1,2})(?:er)?\s+(janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre|janv|fevr|fev|avr|juil|sept|oct|nov|dec)\.?(?:\s+(\d{4}))?",
)
RX_DATE_COURTE = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})\b")
RX_LIMITE = re.compile(
    r"(date limite|avant le|jusqu.?au|cloture|clôture|deadline|au plus tard|candidatures? (?:ouvertes )?jusqu|inscriptions? jusqu|fin des (?:inscriptions|candidatures))"
)
RX_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}", re.I)


def _date(j: int, m: int, a: int | None) -> date | None:
    try:
        if a is None:
            d = date(AUJOURDHUI.year, m, j)
            if d < AUJOURDHUI - timedelta(days=45):
                d = date(AUJOURDHUI.year + 1, m, j)
            return d
        if a < 100:
            a += 2000
        return date(a, m, j)
    except ValueError:
        return None


def trouver_dates(texte: str) -> list[tuple[int, date]]:
    """Renvoie [(position, date)] trouvées dans le texte (sans accents, minuscules)."""
    t = sans_accents(texte)
    out = []
    for m in RX_DATE_LONGUE.finditer(t):
        d = _date(int(m.group(1)), MOIS[m.group(2)], int(m.group(3)) if m.group(3) else None)
        if d:
            out.append((m.start(), d))
    for m in RX_DATE_COURTE.finditer(t):
        d = _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if d:
            out.append((m.start(), d))
    return sorted(out)


def date_limite(texte: str) -> date | None:
    t = sans_accents(texte)
    dates = trouver_dates(texte)
    for m in RX_LIMITE.finditer(t):
        for pos, d in dates:
            if m.start() <= pos <= m.end() + 90 and d >= AUJOURDHUI - timedelta(days=2):
                return d
    return None


def date_iso_ok(s: str) -> str:
    return s if isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s or "") else ""


# ----------------------------------------------------------------------------- lecture des sources
def texte_de_page(html_src: str, base: str) -> tuple[str, str, list[str]]:
    soup = BeautifulSoup(html_src, "html.parser")
    titre = (soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else "") or (soup.title.get_text(strip=True) if soup.title else "")
    liens = []
    for a in soup.find_all("a", href=True):
        h = a["href"]
        etiquette = sans_accents(a.get_text(" ", strip=True) + " " + h)
        if re.search(r"candidat|inscri|postul|forms\.gle|docs\.google\.com/forms|typeform|framaforms|tally\.so|jotform|airtable", etiquette):
            liens.append(urljoin(base, h))
    for t in soup(["script", "style", "noscript", "svg", "nav", "footer", "iframe"]):
        t.decompose()
    texte = re.sub(r"\n\s*\n+", "\n", soup.get_text("\n", strip=True))
    return titre, texte, list(dict.fromkeys(liens))


def lire_rss(xml_src: str) -> list[dict]:
    racine = ET.fromstring(xml_src.encode("utf-8") if isinstance(xml_src, str) else xml_src)
    atom = "{http://www.w3.org/2005/Atom}"
    sortie = []
    for e in racine.iter(atom + "entry"):
        lien = e.find(atom + "link")
        sortie.append({
            "titre": e.findtext(atom + "title") or "",
            "url": deballer_lien_google(lien.get("href") if lien is not None else ""),
            "resume": e.findtext(atom + "content") or e.findtext(atom + "summary") or "",
            "publie": (e.findtext(atom + "published") or e.findtext(atom + "updated") or "")[:10],
        })
    for it in racine.iter("item"):
        sortie.append({
            "titre": it.findtext("title") or "",
            "url": deballer_lien_google(it.findtext("link") or ""),
            "resume": it.findtext("description") or "",
            "publie": "",
        })
    for s in sortie:
        s["titre"] = html.unescape(re.sub(r"<[^>]+>", "", s["titre"])).strip()
        s["resume"] = html.unescape(re.sub(r"<[^>]+>", " ", s["resume"])).strip()
    return sortie


def lire_ics(src: str, nom: str, url: str) -> list[dict]:
    src = re.sub(r"\r?\n[ \t]", "", src)
    items = []
    for bloc in src.split("BEGIN:VEVENT")[1:]:
        champs = {}
        for ligne in bloc.split("END:VEVENT")[0].splitlines():
            if ":" in ligne:
                k, v = ligne.split(":", 1)
                champs.setdefault(k.split(";")[0].upper(), v.replace("\\n", " ").replace("\\,", ",").replace("\\;", ";"))
        if champs.get("STATUS") == "CANCELLED":
            continue
        m = re.match(r"(\d{4})(\d{2})(\d{2})", champs.get("DTSTART", ""))
        if not m:
            continue
        titre = champs.get("SUMMARY", "Sans titre")
        lieu = champs.get("LOCATION", "")
        items.append(nouvel_item(titre=titre, date=f"{m[1]}-{m[2]}-{m[3]}", lieu=lieu.split(",")[0], ville=",".join(lieu.split(",")[1:]).strip(),
                                 url=champs.get("URL", url), source=nom, resume=champs.get("DESCRIPTION", "")[:300], methode="agenda"))
    return items


def nouvel_item(**k) -> dict:
    item = {"titre": "", "type": "autre", "lieu": "", "ville": "", "date": "", "date_fin": "", "date_limite": "", "conditions": "",
            "pieces": [], "email": "", "lien_candidature": "", "url": "", "source": "", "resume": "", "pertinence": 1, "methode": "regles"}
    item.update({x: y for x, y in k.items() if y is not None})
    item["type"] = item["type"] if item["type"] in TYPES else "autre"
    item["id"] = ident(item["titre"], item["date"] or item["date_limite"], item["source"])
    return item


# ----------------------------------------------------------------------------- extraction par règles
def extraction_regles(titre: str, texte: str, url: str, source: str, liens: list[str], reglages: dict) -> list[dict]:
    t = sans_accents(titre + " " + texte)
    mots = [sans_accents(m) for m in reglages.get("mots_cles", [])]
    score = sum(1 for m in mots if m and m in t)
    if score == 0:
        return []
    limite = date_limite(texte)
    futures = [d for _, d in trouver_dates(texte) if d >= AUJOURDHUI and d != limite]
    genre = "tremplin" if re.search(r"tremplin|concours|battle", t) else "appel" if re.search(r"appel a (candidature|projet|artiste)", t) else "festival" if "festival" in t else "autre"
    emails = [e for e in RX_EMAIL.findall(texte) if not e.lower().endswith((".png", ".jpg"))]
    pieces = [p for p in ["maquette", "lien d'ecoute", "video live", "dossier de presse", "fiche technique", "biographie", "photos"] if p.split()[0] in t]
    return [nouvel_item(titre=titre or source, type=genre, date=iso(futures[0]) if futures else "", date_limite=iso(limite), url=url, source=source,
                        email=emails[0] if emails else "", lien_candidature=liens[0] if liens else "", pieces=pieces,
                        resume=re.sub(r"\s+", " ", texte[:280]), pertinence=min(3, score))]


# ----------------------------------------------------------------------------- extraction par IA
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["opportunites"],
    "properties": {"opportunites": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["titre", "type", "lieu", "ville", "date", "date_fin", "date_limite", "conditions", "pieces", "email", "lien_candidature", "resume", "pertinence"],
        "properties": {
            "titre": {"type": "string"}, "type": {"type": "string", "enum": TYPES}, "lieu": {"type": "string"}, "ville": {"type": "string"},
            "date": {"type": "string", "description": "AAAA-MM-JJ ou vide"}, "date_fin": {"type": "string"}, "date_limite": {"type": "string"},
            "conditions": {"type": "string"}, "pieces": {"type": "array", "items": {"type": "string"}}, "email": {"type": "string"},
            "lien_candidature": {"type": "string"}, "resume": {"type": "string"}, "pertinence": {"type": "integer", "description": "0 à 3"},
        }}}},
}


def consigne(reglages: dict) -> str:
    return (
        "Tu aides un groupe de musique à trouver des dates. On te donne le texte d'une page web. "
        "Repère uniquement les opportunités auxquelles un groupe peut CANDIDATER ou qu'il peut DÉMARCHER : "
        "appels à candidatures, tremplins, concours, festivals qui recrutent, scènes ouvertes, recherches de premières parties, "
        "lieux qui cherchent des groupes. Ignore les concerts déjà programmés sans possibilité de candidater, sauf s'ils "
        "indiquent un lieu qui programme des groupes locaux (type « concert »).\n"
        f"Date du jour : {AUJOURDHUI.isoformat()}. Styles du groupe : {reglages.get('styles', '')}. Zone : {reglages.get('zone', '')}.\n"
        "Règles : dates au format AAAA-MM-JJ, chaîne vide si inconnue (n'invente rien). « date_limite » = clôture des candidatures. "
        "« pieces » = éléments demandés (maquette, vidéo live, dossier de presse…). « pertinence » : 0 hors sujet ou hors zone, "
        "1 possible, 2 bon, 3 idéal pour ce groupe. Réponse en français, uniquement le JSON demandé."
    )


class IA:
    def __init__(self):
        f = (os.getenv("IA_FOURNISSEUR") or "auto").strip().lower()
        if f == "auto":
            f = "claude" if os.getenv("ANTHROPIC_API_KEY") else "compatible" if os.getenv("IA_URL") else "aucune"
        self.fournisseur = f
        self.modele = os.getenv("IA_MODELE") or ("claude-haiku-5-5" if f == "claude" else "qwen2.5:3b")
        self.actif = f in ("claude", "compatible")
        self.erreurs = 0
        self.appels = 0
        if f == "claude":
            try:
                import anthropic  # noqa: F401
            except ImportError:
                print("⚠ paquet « anthropic » absent : IA désactivée")
                self.actif = False

    def libelle(self) -> str:
        return f"{self.fournisseur} · {self.modele}" if self.actif else "aucune (règles)"

    def extraire(self, texte: str, url: str, reglages: dict) -> list[dict] | None:
        if not self.actif:
            return None
        texte = texte[:14000]
        demande = f"URL : {url}\n\nTEXTE DE LA PAGE :\n{texte}"
        self.appels += 1
        try:
            brut = self._claude(demande, reglages) if self.fournisseur == "claude" else self._compatible(demande, reglages)
            data = json.loads(brut[brut.find("{"): brut.rfind("}") + 1])
            return data.get("opportunites", []) if isinstance(data, dict) else []
        except Exception as e:  # une page en échec ne doit pas arrêter la veille
            self.erreurs += 1
            print(f"  ⚠ IA : {type(e).__name__} {str(e)[:160]}")
            if self.erreurs >= 5:
                print("  ⚠ trop d'erreurs IA : bascule sur les règles pour la suite")
                self.actif = False
            return None

    def _claude(self, demande: str, reglages: dict) -> str:
        import anthropic

        client = anthropic.Anthropic()
        try:
            r = client.messages.create(
                model=self.modele,
                max_tokens=8000,
                system=consigne(reglages),
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": demande}],
            )
        except anthropic.AuthenticationError:
            self.actif = False
            raise RuntimeError("clé ANTHROPIC_API_KEY refusée")
        except anthropic.RateLimitError:
            raise RuntimeError("limite de débit atteinte")
        if r.stop_reason == "refusal":
            raise RuntimeError("page refusée par le modèle")
        if r.stop_reason == "max_tokens":
            raise RuntimeError("réponse tronquée")
        return "".join(b.text for b in r.content if b.type == "text")

    def _compatible(self, demande: str, reglages: dict) -> str:
        base = (os.getenv("IA_URL") or "http://localhost:11434/v1").rstrip("/")
        entetes = {"Content-Type": "application/json"}
        if os.getenv("IA_CLE"):
            entetes["Authorization"] = "Bearer " + os.environ["IA_CLE"]
        corps = {
            "model": self.modele, "temperature": 0,
            "messages": [
                {"role": "system", "content": consigne(reglages) + "\nRéponds avec un objet JSON respectant ce schéma :\n" + json.dumps(SCHEMA, ensure_ascii=False)},
                {"role": "user", "content": demande},
            ],
            "response_format": {"type": "json_object"},
        }
        r = requests.post(base + "/chat/completions", headers=entetes, json=corps, timeout=600)
        if r.status_code == 400:  # certains services n'acceptent pas response_format
            corps.pop("response_format")
            r = requests.post(base + "/chat/completions", headers=entetes, json=corps, timeout=600)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


def normaliser_ia(ops: list[dict], url: str, source: str, liens: list[str]) -> list[dict]:
    out = []
    for o in ops:
        if not isinstance(o, dict) or not o.get("titre"):
            continue
        try:
            pert = max(0, min(3, int(o.get("pertinence", 1))))
        except (TypeError, ValueError):
            pert = 1
        if pert == 0:
            continue
        out.append(nouvel_item(
            titre=str(o["titre"])[:160], type=str(o.get("type", "autre")).lower(), lieu=str(o.get("lieu", ""))[:120], ville=str(o.get("ville", ""))[:80],
            date=date_iso_ok(o.get("date")), date_fin=date_iso_ok(o.get("date_fin")), date_limite=date_iso_ok(o.get("date_limite")),
            conditions=str(o.get("conditions", ""))[:400], pieces=[str(p)[:60] for p in (o.get("pieces") or [])][:8],
            email=str(o.get("email", ""))[:120] if RX_EMAIL.fullmatch(str(o.get("email", ""))) else "",
            lien_candidature=str(o.get("lien_candidature") or (liens[0] if liens else ""))[:400], url=url, source=source,
            resume=str(o.get("resume", ""))[:400], pertinence=pert, methode="ia"))
    return out


# ----------------------------------------------------------------------------- moteur
def encore_utile(it: dict) -> bool:
    dates = [d for d in (it.get("date_fin"), it.get("date"), it.get("date_limite")) if d]
    if dates:
        return max(dates) >= iso(AUJOURDHUI - timedelta(days=1))
    vu = it.get("premiere_vue") or iso(AUJOURDHUI)
    return vu >= iso(AUJOURDHUI - timedelta(days=90))


def analyser_page(url: str, html_src: str, nom: str, ia: IA, reglages: dict, budget: list[int]) -> list[dict]:
    titre, texte, liens = texte_de_page(html_src, url)
    if ia.actif and budget[0] > 0:
        budget[0] -= 1
        ops = ia.extraire(f"{titre}\n{texte}", url, reglages)
        if ops is not None:
            return normaliser_ia(ops, url, nom, liens)
    return extraction_regles(titre, texte, url, nom, liens, reglages)


def lancer(sec: bool = False) -> dict:
    conf = yaml.safe_load(FICHIER_SOURCES.read_text(encoding="utf-8")) or {}
    reglages = conf.get("reglages") or {}
    sources = conf.get("sources") or []
    etat = lire_json(FICHIER_ETAT, {"pages": {}, "rss_vus": {}})
    precedent = {it["id"]: it for it in lire_json(FICHIER_SORTIE, {}).get("items", [])}
    ia = IA()
    budget = [int(reglages.get("max_analyses_ia", 40))]
    print(f"Veille Emprize · {len(sources)} source(s) · IA : {ia.libelle()}")

    trouves: dict[str, dict] = {}
    rapport = []
    for src in sources:
        nom, url, typ = src.get("nom") or src.get("url"), src.get("url", ""), (src.get("type") or "page").lower()
        if not url:
            continue
        print(f"→ {nom}")
        try:
            if sec:
                raise RuntimeError("mode --sec : pas de réseau")
            brut = telecharger(url)
            items: list[dict] = []
            if typ == "ics":
                items = lire_ics(brut, nom, url)
            elif typ == "rss":
                vus = set(etat["rss_vus"].get(url, []))
                for e in lire_rss(brut):
                    cle = e["url"] or e["titre"]
                    if cle in vus:
                        continue
                    vus.add(cle)
                    page_items = None
                    if ia.actif and budget[0] > 0 and e["url"]:
                        try:
                            page_items = analyser_page(e["url"], telecharger(e["url"]), nom, ia, reglages, budget)
                        except Exception as err:
                            print(f"  ⚠ article inaccessible : {err}")
                    if page_items is None:
                        page_items = extraction_regles(e["titre"], e["resume"], e["url"], nom, [], reglages) or [
                            nouvel_item(titre=e["titre"], url=e["url"], source=nom, resume=e["resume"][:280])]
                    items += page_items
                etat["rss_vus"][url] = list(vus)[-400:]
            else:
                empreinte = hashlib.sha1(texte_de_page(brut, url)[1].encode()).hexdigest()
                memo = etat["pages"].get(url)
                if memo and memo.get("empreinte") == empreinte:
                    items = memo.get("items", [])
                    print("  page inchangée")
                else:
                    items = analyser_page(url, brut, nom, ia, reglages, budget)
                    etat["pages"][url] = {"empreinte": empreinte, "items": items}
            for it in items:
                trouves[it["id"]] = it
            rapport.append({"nom": nom, "url": url, "ok": True, "nb": len(items)})
            print(f"  {len(items)} élément(s)")
        except Exception as err:
            rapport.append({"nom": nom, "url": url, "ok": False, "erreur": str(err)[:200]})
            print(f"  ✗ {err}")
            # on garde les résultats précédents de cette source
            for it in precedent.values():
                if it.get("source") == nom:
                    trouves.setdefault(it["id"], it)

    # Ratissage large intégré (rien à configurer) : presse locale + agendas publics
    zone = reglages.get("zone_recherche") or {}
    lieux = lire_json(FICHIER_SORTIE, {}).get("lieux", [])
    origines_ok = set()
    if zone.get("lat") is not None and not sec:
        for nom, fn in (("Actualités (Google)", "actualites"), ("Agendas publics (OpenAgenda)", "openagenda")):
            print(f"→ {nom}")
            try:
                if fn == "actualites":
                    trouvailles, n = ratissage.google_actualites(zone, AUJOURDHUI)
                    detail = f"{n} recherches"
                else:
                    trouvailles, lieux, n = ratissage.openagenda(zone, AUJOURDHUI, int(zone.get("horizon_mois", 9)))
                    sites = ratissage.contacts_sites(lieux, etat.setdefault("sites", {}), AUJOURDHUI)
                    avec_mail = sum(1 for v in lieux if v.get("emails"))
                    detail = f"{n} événements lus, {len(lieux)} lieux dont {avec_mail} avec e-mail ({sites} sites consultés)"
                    try:
                        lieux, plus = ratissage.heretik(lieux, zone, etat.setdefault("heretik", {}), AUJOURDHUI)
                        detail += f" · Heretik Magazine : {plus} salle(s) ajoutée(s)"
                    except Exception as err:
                        detail += f" · Heretik Magazine illisible ({str(err)[:80]})"
                for it in trouvailles:
                    trouves[it["id"]] = it
                origines_ok.add(fn)
                rapport.append({"nom": nom, "url": "", "ok": True, "nb": len(trouvailles), "detail": detail})
                print(f"  {len(trouvailles)} élément(s) · {detail}")
            except Exception as err:
                rapport.append({"nom": nom, "url": "", "ok": False, "erreur": str(err)[:200]})
                print(f"  ✗ {err}")

    # Une page ou un agenda relu avec succès remplace ses anciens résultats.
    # Les annonces RSS déjà vues (et les sources en échec) sont conservées tant qu'elles sont utiles.
    remplaces = {r["nom"] for r, s in zip(rapport, [s for s in sources if s.get("url")])
                 if r["ok"] and (s.get("type") or "page").lower() != "rss"}
    for it in precedent.values():
        if it.get("origine") in origines_ok:
            continue
        if it.get("source") not in remplaces:
            trouves.setdefault(it["id"], it)

    nouveaux, items = [], []
    for it in trouves.values():
        ancien = precedent.get(it["id"])
        it["premiere_vue"] = (ancien or {}).get("premiere_vue") or iso(AUJOURDHUI)
        if not encore_utile(it):
            continue
        if not ancien:
            nouveaux.append(it)
        items.append(it)
    items.sort(key=lambda x: (x.get("date_limite") or x.get("date") or "9999"))

    sortie = {"genere_le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ia": ia.libelle(), "appels_ia": ia.appels,
              "sources": rapport, "zone": {k: zone.get(k) for k in ("nom", "lat", "lon", "rayon_km")}, "items": items, "lieux": lieux}
    FICHIER_SORTIE.parent.mkdir(parents=True, exist_ok=True)
    FICHIER_SORTIE.write_text(json.dumps(sortie, ensure_ascii=False, indent=1), encoding="utf-8")
    FICHIER_ETAT.write_text(json.dumps(etat, ensure_ascii=False), encoding="utf-8")

    bientot = [it for it in items if it.get("date_limite") and iso(AUJOURDHUI) <= it["date_limite"] <= iso(AUJOURDHUI + timedelta(days=14))]
    texte, page_html = recap(nouveaux, bientot, rapport)
    FICHIER_RAPPORT.write_text(texte, encoding="utf-8")
    print(f"\n{len(items)} élément(s) actifs · {len(nouveaux)} nouveau(x) · {len(bientot)} clôture(s) sous 14 j · {ia.appels} analyse(s) IA")
    if not sec and (nouveaux or bientot or os.getenv("MAIL_TOUJOURS") == "1"):
        envoyer_mail(f"Veille Emprize · {len(nouveaux)} nouveauté(s), {len(bientot)} clôture(s) proche(s)", texte, page_html)
    return sortie


# ----------------------------------------------------------------------------- e-mail
def fmt(d: str) -> str:
    try:
        return datetime.strptime(d, "%Y-%m-%d").strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return ""


def recap(nouveaux: list[dict], bientot: list[dict], rapport: list[dict]) -> tuple[str, str]:
    app = os.getenv("APP_URL", "")
    def ligne(it):
        bits = [it["titre"], it.get("ville"), ("clôture " + fmt(it["date_limite"])) if it.get("date_limite") else "", ("date " + fmt(it["date"])) if it.get("date") else ""]
        return " · ".join(b for b in bits if b) + f"\n  {it.get('lien_candidature') or it.get('url')}"
    md = [f"# Veille Emprize — {fmt(iso(AUJOURDHUI))}", ""]
    if bientot:
        md += ["## ⏳ Clôtures dans les 14 jours", *[f"- {ligne(it)}" for it in bientot], ""]
    if nouveaux:
        md += ["## ✨ Nouveautés", *[f"- {ligne(it)}" for it in nouveaux], ""]
    if not (bientot or nouveaux):
        md += ["Rien de nouveau aujourd'hui.", ""]
    ko = [r for r in rapport if not r["ok"]]
    if ko:
        md += ["## Sources en échec", *[f"- {r['nom']} : {r['erreur']}" for r in ko], ""]
    if app:
        md += [f"Ouvrir Emprize Booking : {app}"]
    texte = "\n".join(md)

    def bloc(titre, liste, couleur):
        if not liste:
            return ""
        gris = "color:#a9b2a6;font-size:13px"
        lignes = ""
        for it in liste:
            infos = [it.get("ville", ""), it.get("type", ""),
                     ("clôture " + fmt(it["date_limite"])) if it.get("date_limite") else "",
                     ("le " + fmt(it["date"])) if it.get("date") else ""]
            pieces = f"<span style='{gris}'>Demandé : {html.escape(', '.join(it['pieces']))}</span><br>" if it.get("pieces") else ""
            lien = html.escape(it.get("lien_candidature") or it.get("url", ""))
            lignes += (f"<tr><td style='padding:10px 0;border-bottom:1px solid #22272b'><b style='color:#eef4ea'>{html.escape(it['titre'])}</b><br>"
                       f"<span style='{gris}'>{html.escape(' · '.join(x for x in infos if x))}</span><br>{pieces}"
                       f"<a href='{lien}' style='color:{couleur};font-size:13px'>Voir l'annonce →</a></td></tr>")
        return f"<h2 style='font-family:Arial Narrow,Arial,sans-serif;text-transform:uppercase;color:{couleur};font-size:18px;margin:26px 0 6px'>{titre}</h2><table width='100%' cellspacing='0'>{lignes}</table>"
    vide = "" if (bientot or nouveaux) else "<p style='color:#a9b2a6'>Rien de nouveau aujourd’hui.</p>"
    bouton = (f"<p style='margin-top:28px'><a href='{html.escape(app)}' style='background:#8cff1a;color:#0a1400;padding:12px 18px;"
              f"border-radius:8px;text-decoration:none;font-weight:bold'>Ouvrir Emprize Booking</a></p>") if app else ""
    page = (f"<div style='background:#07080a;padding:28px;font-family:Arial,sans-serif'><div style='max-width:620px;margin:auto'>"
            f"<div style='font-family:Arial Black,Arial,sans-serif;font-size:26px;color:#8cff1a;text-transform:uppercase'>Veille Emprize</div>"
            f"<div style='color:#6c7569;font-size:13px'>{fmt(iso(AUJOURDHUI))}</div>"
            f"{bloc('⏳ Clôtures sous 14 jours', bientot, '#ffb547')}{bloc('✨ Nouveautés', nouveaux, '#8cff1a')}{vide}{bouton}"
            f"</div></div>")
    return texte, page


def envoyer_mail(sujet: str, texte: str, page_html: str) -> None:
    hote, dest = os.getenv("SMTP_HOTE"), os.getenv("MAIL_DESTINATAIRES")
    if not (hote and dest):
        print("(e-mail non configuré : récapitulatif écrit dans data/dernier-rapport.md)")
        return
    port = int(os.getenv("SMTP_PORT") or 465)
    user, mdp = os.getenv("SMTP_UTILISATEUR", ""), os.getenv("SMTP_MOT_DE_PASSE", "")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = sujet, os.getenv("MAIL_EXPEDITEUR") or user, dest
    msg.set_content(texte)
    msg.add_alternative(page_html, subtype="html")
    ctx = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(hote, port, context=ctx, timeout=30) as s:
                s.login(user, mdp)
                s.send_message(msg)
        else:
            with smtplib.SMTP(hote, port, timeout=30) as s:
                s.starttls(context=ctx)
                s.login(user, mdp)
                s.send_message(msg)
        print(f"✉ récapitulatif envoyé à {dest}")
    except Exception as e:
        print(f"⚠ envoi de l'e-mail impossible : {e}")


if __name__ == "__main__":
    lancer(sec="--sec" in sys.argv)
