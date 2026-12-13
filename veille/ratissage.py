"""
Ratissage large, sans rien configurer :
  • Google Actualités (flux RSS publics) : tremplins, appels à candidatures, scènes ouvertes…
    repérés dans la presse locale et nationale, filtrés pour ne garder que la musique ;
  • OpenAgenda (agendas publics des villes, salles, assos) autour de la zone :
      - scènes ouvertes, jams, tremplins et festivals à venir,
      - la liste des LIEUX qui programment des concerts, avec leurs contacts publics.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from email.utils import parsedate_to_datetime

import requests

UA = "Mozilla/5.0 (compatible; EmprizeVeille/2.0; veille de concerts pour un groupe local)"
ODS = "https://public.opendatasoft.com/api/explore/v2.1/catalog/datasets/evenements-publics-openagenda/records"
GNEWS = "https://news.google.com/rss/search"


def sa(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def ident(*parts: str) -> str:
    return hashlib.sha1("|".join(sa(p).strip() for p in parts).encode()).hexdigest()[:16]


def moins_mois(d: date, n: int) -> date:
    m = d.month - n
    a = d.year + (m - 1) // 12
    m = (m - 1) % 12 + 1
    return date(a, m, min(d.day, 28))


def km(lat1, lon1, lat2, lon2) -> float:
    r = math.radians
    a = math.sin(r(lat2 - lat1) / 2) ** 2 + math.cos(r(lat1)) * math.cos(r(lat2)) * math.sin(r(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def obtenir(s: requests.Session, url: str, **kw) -> requests.Response:
    """GET avec 3 essais : une coupure réseau passagère ne doit pas faire échouer la nuit."""
    for essai in range(3):
        try:
            r = s.get(url, timeout=60, **kw)
            if r.status_code < 500 and r.status_code != 429:
                r.raise_for_status()
                return r
            err: Exception = RuntimeError(f"HTTP {r.status_code}")
        except requests.RequestException as e:
            if isinstance(e, requests.HTTPError):
                raise
            err = e
        time.sleep(3 * (essai + 1))
    raise err


# ----------------------------------------------------------------------------- vocabulaire
STYLE_OUI = r"\b(rock|punk|metal|garage|grunge|stoner|hardcore|indie|inde|alternatif|alt|noise|post-punk|emo|ska|psyche|blues rock|pop rock|fuzz|doom|thrash|crust|oi)\b"
STYLE_NON = r"\b(jazz|classique|orchestre|baroque|lyrique|opera|chorale|choeur|piano|quatuor|harmonie|fanfare|symphoni|musique de chambre|gospel|flamenco|chanson francaise|cabaret|musette|accordeon|celtique|irlandais|baby|bebe)\b"
HORS_SUJET = r"\b(cours|atelier|stage|visite|exposition|expo|yoga|conference|conte|contes|eveil musical|classes? de|conservatoire|messe|cine|cinema|film|lecture|randonnee|rando|emploi|formation|job|apprentissage|salon|marche de noel|loto|brocante|theatre|humour|stand-up|magie|cirque|danse)\b"

MUSIQUE = (r"musi|\brock|punk|metal|concert|chanteu|\brap\b|jazz|songwriter|\bband\b|scene ouverte|open mic|\bjam\b|"
           r"groupes? (de musique|de rock|locaux|amateurs|emergents|du coin)|tremplin des groupes")
OPPORTUNITE = (r"tremplin|appel a (candidature|projet|artiste|participation)|appel aux (groupes|artistes|musiciens)|candidat|inscri|"
               r"recherche|cherche des|selection|concours|scene ouverte|open mic|\bjam\b|reperage|vos maquettes|envoyez|"
               r"premieres? parties?.{0,60}(inscri|candidat|cherche)|(inscri|candidat|cherche).{0,60}premieres? parties?")
FORTE = r"appel a candidature|appel aux|candidatez|candidatures|inscriptions?|recherche (des |de )?(groupes|artistes|musiciens)|vos maquettes|envoyez"
EXCLUS_NEWS = (r"emploi|startup|start-up|foot|basket|rugby|handball|sport|bourse|photo|cinema|court[- ]metrage|immobili|"
               r"exploitation|occupation temporaire|entreprise|btp|politi|election|collegien|lyceen|ecoliers?|scolaire|"
               r"chorale|conservatoire|humour|stand-up|theatre|danse|peinture|litteraire|roman|bd\b|manga|cuisine|"
               r"miss |mister |beaute|stade de france|billetterie|places, billetterie|reservez|complet")
PASSE = r"finalistes|retenus|selectionnes|remporte|vainqueur|laureat|a gagne|ont gagne|retour sur|s'est tenu|a eu lieu|finale .* a (vu|sacre)|sacre"


def type_de(t: str) -> str:
    if re.search(r"tremplin|concours|battle|springboard", t):
        return "tremplin"
    if re.search(r"appel a (candidature|projet|artiste|participation)|appel aux|recherche (des |de )?(groupes|artistes)|candidat", t):
        return "appel"
    if re.search(r"scene ouverte|open mic|jam|boeuf", t):
        return "scene"
    if re.search(r"festival|\bfest\b", t):
        return "festival"
    return "concert"


def style(t: str) -> int:
    if re.search(STYLE_OUI, t):
        return 2
    if re.search(STYLE_NON, t):
        return 0
    return 1


NEUTRES = {"france", "la", "le", "les", "l", "un", "une", "nous", "vous", "noel", "paques", "ete", "hiver", "musique", "musiques",
           "musiques actuelles", "rock", "jazz", "festival", "printemps", "l'ete", "l’ete", "talents", "scene", "europe", "jeunes"}


def lieux_cites(titre: str) -> list[str]:
    """Lieux nommés dans un titre de presse : « Roubaix : … », « Chamonix. … », « … à Toulouse »."""
    out = []
    m = re.match(r"^([A-ZÉÈÂÎ][\w'’-]+(?:[ -](?:sur|en|lès|les|de|du|la|le|d’|d')?[ -]?[A-ZÉ][\w'’-]+)*)\s*[:.]\s", titre)
    if m:
        out.append(m.group(1))
    out += re.findall(r"(?:^|\s)(?:[àÀ]|[Aa]u|en|de|du|d'|d’) ?([A-ZÉÈÂÎ][\w'’-]+(?:[ -](?:sur|en|lès|les|de|du|la|le)?[ -]?[A-ZÉ][\w'’-]+)*)", titre)
    return [x for x in out if sa(x) not in NEUTRES]


def zone_dans(t: str, zone: dict) -> str:
    for v in zone.get("villes", []) + zone.get("regions", []):
        if re.search(r"\b" + re.escape(sa(v)) + r"\b", t):
            return v
    return ""


# ----------------------------------------------------------------------------- Google Actualités
def requetes_news(zone: dict, an: int) -> list[str]:
    villes = zone.get("villes", [])
    reg = zone.get("regions", ["Hauts-de-France"])
    lots = [villes[i:i + 9] for i in range(0, min(len(villes), 27), 9)]
    q = [
        f'tremplin musique "{reg[0]}"',
        f'tremplin musical {reg[0]}',
        "tremplin rock",
        "tremplin groupes musiques actuelles",
        '"appel à candidatures" groupes musique',
        '"appel à candidatures" festival musique groupes',
        '"appel à candidatures" musiques actuelles artistes',
        '"appel aux groupes" OR "appel aux artistes" concert',
        '"recherche des groupes" OR "recherche groupes" festival',
        '"groupes locaux" festival ' + reg[0],
        f'"fête de la musique" {an} inscription groupes',
        '"scène ouverte" musique ' + reg[0],
        "concours groupes rock",
        '"première partie" tremplin groupe',
    ]
    for lot in lots:
        ou = " OR ".join(lot)
        q.append(f"tremplin ({ou})")
        q.append(f'("appel à candidatures" OR "scène ouverte" OR "groupes locaux") musique ({ou})')
    return q + list(zone.get("recherches_en_plus", []))


def google_actualites(zone: dict, aujourdhui: date, jours: int = 120) -> tuple[list[dict], int]:
    s = requests.Session()
    s.headers["User-Agent"] = UA
    vus, items, n_req = set(), [], 0
    for q in requetes_news(zone, aujourdhui.year + (1 if aujourdhui.month >= 9 else 0)):
        try:
            r = obtenir(s, GNEWS, params={"q": f"{q} when:{jours}d", "hl": "fr", "gl": "FR", "ceid": "FR:fr"})
            racine = ET.fromstring(r.content)
            n_req += 1
        except Exception as e:  # une requête en échec n'arrête pas les autres
            print(f"  ⚠ actualités « {q[:40]} » : {e}")
            continue
        for it in racine.iter("item"):
            brut = (it.findtext("title") or "").strip()
            media = (it.findtext("source") or "").strip()
            titre = re.sub(r"\s+-\s+[^-]+$", "", brut) if media and brut.endswith(media) else brut
            cle = sa(re.sub(r"\W+", " ", titre))[:90]
            if not titre or cle in vus:
                continue
            vus.add(cle)
            t = sa(titre)
            if re.search(EXCLUS_NEWS, t) or not re.search(MUSIQUE, t) or not re.search(OPPORTUNITE, t):
                continue
            try:
                publie = parsedate_to_datetime(it.findtext("pubDate") or "").date()
            except Exception:
                publie = aujourdhui
            if publie < aujourdhui - timedelta(days=jours):
                continue
            ou = zone_dans(t, zone)
            if not ou and lieux_cites(titre):
                continue  # article sur une autre ville / région
            score = 1 + (1 if ou else 0) + (1 if re.search(FORTE, t) else 0) + (1 if style(t) == 2 else 0)
            passe = bool(re.search(PASSE, t))
            if passe:
                score -= 1
            if style(t) == 0:
                score -= 1
            if score < 1 or (not ou and score < 2):
                continue  # hors zone ET peu précis : on laisse tomber
            items.append({
                "titre": titre, "type": type_de(t), "lieu": "", "ville": ou, "date": "", "date_fin": "", "date_limite": "",
                "conditions": "", "pieces": [], "email": "", "lien_candidature": "", "url": it.findtext("link") or "",
                "source": "Actualités · " + (media or "presse"), "resume": ("Article sur une édition passée : à surveiller pour la prochaine. " if passe else "")
                + f"Publié le {publie.strftime('%d/%m/%Y')}.", "pertinence": min(3, score), "methode": "actualites", "origine": "actualites",
                "publie": publie.isoformat(), "portee": "zone" if ou else "France",
                "id": ident(titre, "actu"),
            })
    return items, n_req


# ----------------------------------------------------------------------------- OpenAgenda
def contacts(reg) -> tuple[list[str], list[str], list[str]]:
    emails, tels, liens = [], [], []
    if isinstance(reg, str):
        try:
            reg = json.loads(reg)
        except ValueError:
            reg = []
    for x in reg if isinstance(reg, list) else []:
        if not isinstance(x, dict):
            continue
        v = str((x or {}).get("value") or "").strip()
        typ = (x or {}).get("type")
        if typ == "email" and "@" in v:
            if not re.search(MAIL_INUTILE, v.lower()):
                emails.append(v.lower())
        elif typ == "phone":
            tels.append(v)
        elif typ == "link" and v.startswith("http"):
            liens.append(v)
    return emails, tels, liens


GRANDES_SALLES = r"zenith|stade|arena|palais des sports|aeroport"
INSTITUTION = r"\blam\b|studio 43|theatre|opera|conservatoire|auditorium|agence|france travail|musee|cinema|eglise|cathedrale|mediatheque|bibliotheque|ecole de musique|college|lycee|ehpad"
MAIL_INUTILE = r"^(billetterie|resa|reservations?|mediation|ticket|noreply|no-reply)[@.]"


def cle_lieu(nom: str, ville: str) -> str:
    n = sa(nom)
    v = sa(ville)
    if v:
        n = re.sub(r"\s*[-–,(]?\s*" + re.escape(v) + r"\)?\s*$", "", n)
    n = re.sub(r"\s*[-–]\s*(salle|scene|cafe|bar)\b.*$|\bsalle de concerts?\b", "", n)
    return re.sub(r"[^a-z0-9]+", "", n) + "|" + re.sub(r"[^a-z]+", "", sa(ville))


BILLETTERIE = r"weezevent|ticketmaster|fnacspectacles|shotgun|helloasso|billetweb|digitick|seetickets|dice\.fm|yurplan|notre-billetterie|billetterie"


def openagenda(zone: dict, aujourdhui: date, horizon_mois: int = 9) -> tuple[list[dict], list[dict], int]:
    lat, lon, rayon = zone["lat"], zone["lon"], zone.get("rayon_km", 80)
    debut = aujourdhui - timedelta(days=365)
    fin = aujourdhui + timedelta(days=31 * horizon_mois)
    champs = ["uid", "title_fr", "keywords_fr", "description_fr", "firstdate_begin", "lastdate_end", "location_uid", "location_name",
              "location_city", "location_address", "location_coordinates", "location_website", "location_phone", "canonicalurl",
              "registration", "conditions_fr"]
    where = (f"lastdate_end >= date'{debut}' AND firstdate_begin <= date'{fin}' "
             f"AND within_distance(location_coordinates, geom'POINT({lon} {lat})', {rayon}km) "
             '''AND ("concert" OR "festival" OR "tremplin" OR "scène ouverte" OR "jam" OR "rock" OR "punk" OR "metal" OR "live" OR "groupe")''')
    s = requests.Session()
    s.headers["User-Agent"] = UA
    lignes = []
    for off in range(0, 4000, 100):
        r = obtenir(s, ODS, params={"select": ",".join(champs), "where": where, "order_by": "firstdate_begin", "limit": 100, "offset": off})
        d = r.json()
        lignes += d.get("results") or []
        if len(d.get("results") or []) < 100:
            break

    opps, lieux = [], {}
    auj = aujourdhui.isoformat()
    for e in lignes:
        titre = (e.get("title_fr") or "").strip()
        kw = " ".join(e.get("keywords_fr") or [])
        t = sa(f"{titre} {kw} {(e.get('description_fr') or '')[:300]}")
        if re.search(HORS_SUJET, sa(f"{titre} {kw}")):
            continue
        d1 = str(e.get("firstdate_begin") or "")[:10]
        d2 = str(e.get("lastdate_end") or "")[:10]
        geo = e.get("location_coordinates") or {}
        dist = round(km(lat, lon, geo["lat"], geo["lon"])) if geo.get("lat") is not None else None
        emails, tels, liens = contacts(e.get("registration"))
        typ, st = type_de(sa(titre + " " + kw)), style(t)
        a_venir = d2 >= auj

        # 1) opportunités directes à venir
        if a_venir and (typ in ("tremplin", "appel", "scene") or (typ == "festival" and st >= 1)):
            opps.append({
                "titre": titre, "type": typ, "lieu": e.get("location_name") or "", "ville": e.get("location_city") or "",
                "date": max(d1, auj) if typ == "scene" else d1, "date_fin": d2 if d2 != d1 else "", "date_limite": "",
                "conditions": (e.get("conditions_fr") or "")[:200], "pieces": [], "email": emails[0] if emails else "",
                "lien_candidature": next((l for l in liens if not re.search(BILLETTERIE, l)), ""), "url": e.get("canonicalurl") or "",
                "source": "OpenAgenda", "resume": re.sub(r"\s+", " ", e.get("description_fr") or "")[:220],
                "pertinence": 1 + (st == 2) + (typ in ("tremplin", "appel", "scene")), "methode": "agenda", "origine": "openagenda",
                "limite_estimee": (moins_mois(date.fromisoformat(d1), 4).isoformat() if typ == "festival" and d1 > auj and moins_mois(date.fromisoformat(d1), 4) > aujourdhui else ""),
                "distance": dist, "telephone": tels[0] if tels else (e.get("location_phone") or ""),
                "site": e.get("location_website") or "", "portee": "zone",
                "id": ident(titre, d1, e.get("location_city") or ""),
            })

        # 2) lieux qui programment des concerts
        if typ in ("concert", "scene", "tremplin", "festival") and e.get("location_name"):
            cle = cle_lieu(e["location_name"], e.get("location_city") or "")
            L = lieux.setdefault(cle, {"nom": e["location_name"].strip(), "ville": e.get("location_city") or "", "adresse": e.get("location_address") or "",
                                       "distance": dist, "site": "", "telephone": "", "emails": set(), "liens": set(), "nb": 0, "nb_style": 0,
                                       "nb_hors_style": 0, "a_venir": [], "passes": [], "scenes_ouvertes": 0})
            if len(e["location_name"].strip()) < len(L["nom"]):
                L["nom"] = e["location_name"].strip()
            L["nb"] += 1
            L["nb_style"] += st == 2
            L["nb_hors_style"] += st == 0
            L["scenes_ouvertes"] += typ == "scene"
            L["site"] = L["site"] or (e.get("location_website") or "")
            L["telephone"] = L["telephone"] or (e.get("location_phone") or "") or (tels[0] if tels else "")
            L["emails"].update(emails)
            L["liens"].update(l for l in liens if not re.search(BILLETTERIE, l))
            (L["a_venir"] if a_venir else L["passes"]).append({"titre": titre, "date": d1, "url": e.get("canonicalurl") or ""})

    # une jam mensuelle = une seule fiche, avec les prochaines dates
    groupees: dict[str, dict] = {}
    for o in sorted(opps, key=lambda x: x["date"]):
        k = sa(o["titre"]) + "|" + sa(o["lieu"]) + "|" + sa(o["ville"])
        if k in groupees:
            groupees[k].setdefault("autres_dates", []).append(o["date"])
        else:
            groupees[k] = o
    opps = list(groupees.values())
    for o in opps:
        if o.get("autres_dates"):
            o["resume"] = ("Revient régulièrement, prochaines dates : " + ", ".join(
                date.fromisoformat(d).strftime("%d/%m") for d in o["autres_dates"][:5]) + ". " + o["resume"]).strip()

    sortie_lieux = []
    for cle, L in lieux.items():
        if re.search(GRANDES_SALLES, sa(L["nom"])):
            continue  # hors de portée d'un groupe émergent
        if L["nb_style"] == 0 and (L["nb_hors_style"] * 2 >= L["nb"] or re.search(INSTITUTION, sa(L["nom"]))):
            continue  # classique, jazz, théâtre, institution… : pas pour un groupe de rock
        score = L["nb_style"] * 3 + L["scenes_ouvertes"] * 2 + L["nb"] - L["nb_hors_style"]
        site = L["site"] or next(iter(sorted(L["liens"])), "")
        sortie_lieux.append({
            "id": ident(L["nom"], L["ville"]), "nom": L["nom"], "ville": L["ville"], "adresse": L["adresse"], "distance": L["distance"],
            "site": site, "telephone": L["telephone"], "emails": sorted(L["emails"])[:3],
            "nb_concerts": L["nb"], "nb_style": L["nb_style"], "scenes_ouvertes": L["scenes_ouvertes"],
            "exemples": (sorted(L["a_venir"], key=lambda x: x["date"])[:3] + sorted(L["passes"], key=lambda x: x["date"], reverse=True))[:4],
            "pertinence": 3 if L["nb_style"] >= 2 or L["scenes_ouvertes"] else 2 if L["nb_style"] else 1, "score": score,
        })
    sortie_lieux.sort(key=lambda x: (-x["score"], x["distance"] if x["distance"] is not None else 999))
    return opps, sortie_lieux[:200], len(lignes)


# ----------------------------------------------------------------------------- contacts sur les sites des lieux
RX_MAIL = re.compile(r"[a-z0-9][\w.+-]*@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,10}", re.I)
MAIL_BON = r"prog|booking|artist|concert|musique|contact|info|bonjour|hello|accueil|asso|bureau|salle"
MAIL_MAUVAIS = (r"noreply|no-reply|ne-pas-repondre|rgpd|dpo|privacy|abuse|webmaster|wix|sentry|example|exemple|domain|"
                r"\.(png|jpe?g|gif|webp|svg|css|js)$|@sentry|@2x|godaddy|wordpress|ovh\.net")
SITES_ILLISIBLES = r"facebook\.com|instagram\.com|fb\.me|twitter\.com|x\.com/|linktr\.ee|tiktok|youtube|" + BILLETTERIE


def _cfemail(code: str) -> str:
    """Adresse cachée par Cloudflare (data-cfemail)."""
    try:
        k = int(code[:2], 16)
        return "".join(chr(int(code[i:i + 2], 16) ^ k) for i in range(2, len(code), 2))
    except ValueError:
        return ""


def mails_de_page(html_src: str) -> list[str]:
    from html import unescape
    t = re.sub(r"\s*[\[\(\{]\s*(?:at|arobase|@)\s*[\]\)\}]\s*|\s+arobase\s+", "@", unescape(html_src), flags=re.I)
    t = re.sub(r"\s*[\[\(\{]\s*(?:dot|point)\s*[\]\)\}]\s*", ".", t, flags=re.I)
    trouves = RX_MAIL.findall(t) + [_cfemail(c) for c in re.findall(r'data-cfemail="([0-9a-f]+)"', html_src)]
    out = []
    for m in trouves:
        m = m.lower().strip(".")
        if "@" in m and not re.search(MAIL_MAUVAIS, m) and m not in out:
            out.append(m)
    return out


def classer_mails(mails: list[str]) -> list[str]:
    def rang(m: str) -> int:
        local = m.split("@")[0]
        if re.search(r"prog|booking|artist|concert", local):
            return 0
        if re.search(MAIL_BON, local):
            return 1
        if re.search(r"billet|resa|reserv|presse|press|com(munication)?$|rh|emploi|compta", local):
            return 3
        return 2
    return sorted(dict.fromkeys(mails), key=rang)


def contacts_sites(lieux: list[dict], cache: dict, aujourdhui: date, max_sites: int = 90) -> int:
    """Complète les e-mails des lieux en lisant leur site (accueil + page contact). Résultats gardés 30 jours."""
    from urllib.parse import urljoin, urlparse
    from bs4 import BeautifulSoup

    s = requests.Session()
    s.headers["User-Agent"] = UA
    lus = 0
    for v in lieux:
        site = (v.get("site") or "").strip()
        if not site.startswith("http") or re.search(SITES_ILLISIBLES, site, re.I):
            continue
        racine = "{0.scheme}://{0.netloc}/".format(urlparse(site))
        memo = cache.get(racine)
        if not memo or memo.get("le", "") < (aujourdhui - timedelta(days=30)).isoformat():
            if lus >= max_sites:
                memo = memo or {"mails": []}
            else:
                lus += 1
                mails: list[str] = []
                try:
                    r = s.get(racine, timeout=15)
                    r.raise_for_status()
                    mails += mails_de_page(r.text)
                    soup = BeautifulSoup(r.text, "html.parser")
                    pages = []
                    for a in soup.find_all("a", href=True):
                        h = a["href"]
                        if h.startswith("mailto:"):
                            mails.append(h[7:].split("?")[0].lower())
                            continue
                        etiquette = sa(a.get_text(" ", strip=True) + " " + h)
                        u = urljoin(r.url, h)
                        if urlparse(u).netloc == urlparse(r.url).netloc and re.search(r"contact|nous-ecrire|infos?-pratiques|programmation|booking|artistes?|a-propos|about", etiquette):
                            pages.append(u)
                    for u in list(dict.fromkeys(pages))[:2]:
                        try:
                            mails += mails_de_page(s.get(u, timeout=15).text)
                        except requests.RequestException:
                            pass
                except requests.RequestException as e:
                    print(f"  ⚠ site {racine} : {type(e).__name__}")
                memo = {"le": aujourdhui.isoformat(), "mails": classer_mails([m for m in mails if not re.search(MAIL_MAUVAIS, m)])[:4]}
                cache[racine] = memo
        if memo.get("mails"):
            v["emails"] = classer_mails(memo["mails"] + v.get("emails", []))[:4]
            v["emails_du_site"] = True
    return lus


# ----------------------------------------------------------------------------- Heretik Magazine (agenda metal/rock des Hauts-de-France)
HERETIK = "https://www.heretik-magazine.fr"


def heretik(lieux: list[dict], zone: dict, cache: dict, aujourdhui: date, max_pages: int = 250) -> tuple[list[dict], int]:
    """Lit l'agenda d'Heretik Magazine (pages événements au format schema.org) et ajoute ses salles
    à la liste des lieux : des endroits qui programment vraiment du rock / metal dans la région."""
    deps = tuple(str(d) for d in zone.get("departements") or ["59", "62", "80", "02", "60"])
    s = requests.Session()
    s.headers["User-Agent"] = UA
    plan = obtenir(s, f"{HERETIK}/event-pages-sitemap.xml").text
    pages = re.findall(r"<loc>([^<]+/event-details/[^<]+)</loc>\s*<lastmod>([^<]+)</lastmod>", plan)
    seuil = (aujourdhui - timedelta(days=240)).isoformat()
    recentes = sorted((p for p in pages if p[1] >= seuil), key=lambda p: p[1], reverse=True)[:max_pages]
    vus = 0
    for url, _ in recentes:
        if url in cache:
            continue
        if vus >= 120:  # on étale la lecture sur plusieurs nuits
            break
        vus += 1
        try:
            h = obtenir(s, url).text
            m = re.search(r'(?s)<script type="application/ld\+json"[^>]*>(\{.*?"@type":"Event".*?\})</script>', h)
            e = json.loads(m.group(1)) if m else {}
            loc = e.get("location") or {}
            cache[url] = {"titre": e.get("name", ""), "date": str(e.get("startDate", ""))[:10], "lieu": loc.get("name", ""),
                          "adresse": loc.get("address", "")}
        except Exception:
            cache[url] = {}
        time.sleep(0.4)

    index = {cle_lieu(L["nom"], L["ville"]): L for L in lieux}
    auj = aujourdhui.isoformat()
    ajoutes = 0
    for url, ev in cache.items():
        if not url.startswith(HERETIK) or not ev.get("lieu") or not ev.get("date"):
            continue
        cp = re.search(r"\b(\d{5})\b\s+([^,]+)", ev.get("adresse") or "")
        if not cp or not cp.group(1).startswith(deps) or "belg" in sa(ev["adresse"]):
            continue
        ville = cp.group(2).strip().title()
        if re.search(GRANDES_SALLES, sa(ev["lieu"])) or re.search(INSTITUTION, sa(ev["lieu"])):
            continue
        cle = cle_lieu(ev["lieu"], ville)
        L = index.get(cle)
        if not L:
            L = {"id": ident(ev["lieu"], ville), "nom": ev["lieu"].strip(), "ville": ville, "adresse": ev["adresse"], "distance": None,
                 "site": "", "telephone": "", "emails": [], "nb_concerts": 0, "nb_style": 0, "scenes_ouvertes": 0, "exemples": [],
                 "pertinence": 3, "score": 0, "source": "Heretik Magazine"}
            index[cle] = L
            lieux.append(L)
            ajoutes += 1
        if not any(x.get("url") == url for x in L["exemples"]):
            L["nb_concerts"] += 1
            L["nb_style"] += 1
            L["score"] += 3
            L["pertinence"] = 3
            L["exemples"].append({"titre": ev["titre"], "date": ev["date"], "url": url})
    for L in lieux:
        ex = L.get("exemples") or []
        L["exemples"] = (sorted((x for x in ex if x["date"] >= auj), key=lambda x: x["date"])[:3]
                         + sorted((x for x in ex if x["date"] < auj), key=lambda x: x["date"], reverse=True))[:4]
    lieux.sort(key=lambda x: (-x["score"], x["distance"] if x["distance"] is not None else 999))
    return lieux, ajoutes
