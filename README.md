# Emprize Booking

Outil de booking du groupe + veille automatique des appels à candidatures.

```
index.html                  l'application (radar, scènes, candidatures, agenda, kit de com)
veille/veille.py            le programme de veille (tourne chaque nuit sur GitHub)
veille/sources.yml          la liste des pages, alertes et agendas à surveiller  ← à remplir
data/veille.json            les résultats de la veille (mis à jour automatiquement)
.github/workflows/veille.yml  le déclenchement quotidien
firestore.rules             les règles d'accès Firebase (travail en groupe)
```

Ce dossier est conçu pour devenir **la racine d'un dépôt GitHub dédié** (par ex. `emprize-booking`) :
GitHub ne lance les tâches planifiées que depuis la branche principale d'un dépôt.

---

## 1. Mise en ligne sur GitHub (gratuit)

1. Sur github.com : **+ (en haut à droite) → New repository**. Nom : `emprize-booking`, **Public**
   (public = GitHub Pages gratuit ; on y voit seulement l'outil, la liste des sources et les annonces trouvées,
   jamais vos candidatures ni vos contacts, qui restent dans Firebase). Ne rien cocher d'autre → **Create repository**.
2. Y mettre le contenu de ce dossier. Le plus simple : donner le nom du dépôt à Claude, qui l'envoie.
   Sinon, à la main : **Add file → Upload files**, glisser tout le contenu du dossier (y compris le dossier caché `.github`) → **Commit changes**.
3. **Settings → Pages** : Source « Deploy from a branch », branche `main`, dossier `/ (root)` → Save.
   Au bout d'une minute, l'outil est en ligne à `https://<compte>.github.io/emprize-booking/`.
4. **Settings → Actions → General** : tout en bas, *Workflow permissions* → **Read and write permissions** → Save
   (pour que la veille puisse enregistrer ses résultats).
5. **Settings → Secrets and variables → Actions** : ajouter les réglages du tableau ci-dessous
   (au minimum `APP_URL` ; le reste selon l'IA et l'e-mail choisis).
6. **Actions → Veille Emprize → Run workflow** pour un premier passage manuel. Ensuite, c'est tous les jours vers 5 h.
   Si une croix rouge apparaît, cliquer dessus : le message d'erreur dit ce qui manque.

Variables et secrets : **Settings → Secrets and variables → Actions**.
« Variables » = réglages visibles, « Secrets » = mots de passe et clés (jamais affichés).

| Nom | Type | Exemple / rôle |
|---|---|---|
| `APP_URL` | variable | adresse de l'outil, mise en bouton dans l'e-mail |
| `IA_FOURNISSEUR` | variable | `claude`, `ollama`, `compatible` ou `aucune` (voir §3) |
| `IA_MODELE` | variable | facultatif, ex. `claude-haiku-5-5`, `qwen2.5:3b` |
| `IA_URL` | variable | pour `compatible` : adresse de l'API (voir §3) |
| `ANTHROPIC_API_KEY` | secret | pour `claude` |
| `IA_CLE` | secret | pour `compatible` (Groq, Gemini…) |
| `SMTP_HOTE`, `SMTP_PORT`, `SMTP_UTILISATEUR`, `SMTP_MOT_DE_PASSE` | secrets | boîte mail d'envoi (voir §4) |
| `MAIL_DESTINATAIRES` | secret | `a@x.fr, b@y.fr` |
| `FTP_HOTE`, `FTP_UTILISATEUR`, `FTP_MOT_DE_PASSE` | secrets | facultatif, copie sur votre hébergement (§6) |

## 2. Quoi surveiller : `veille/sources.yml`

Trois types de sources :

- **`rss` : les alertes Google (le plus efficace).** Sur google.com/alerts, créer une alerte
  (ex. `"appel à candidatures" festival rock`, `tremplin rock Hauts-de-France`, `"recherche groupes" concert Lille`),
  « Afficher les options » → *Envoyer à* : **Flux RSS** → copier l'adresse du flux dans `sources.yml`.
  Google fait la recherche sur tout le web, la veille lit et trie les résultats.
- **`page` : une page précise**, par ex. la page « candidatures » d'un festival qui republie son appel chaque année,
  ou la page d'un réseau régional de musiques actuelles. La veille ne relance l'analyse que si la page a changé.
- **`ics` : l'agenda d'une salle** au format .ics.

### Facebook et Instagram

Ils ne sont pas lisibles automatiquement : connexion obligatoire, et leurs conditions interdisent les robots.
Trois façons de ne rien rater quand même :

- **Alertes Google ciblées** : `sources.yml` contient une liste de requêtes `site:facebook.com …` et
  `site:instagram.com …` à créer dans Google Alerts (flux RSS). Google voit une partie des publications publiques.
- **Recherches toutes prêtes du Radar** (« Le reste du web ») : événements Facebook, groupes Facebook,
  appels publiés sur Facebook et Instagram, réglés sur votre zone.
- **« Coller une annonce »** (Radar, Candidatures, tableau de bord) : copier le texte d'une publication ou d'un
  événement, le coller, et l'outil remplit la fiche (nom, dates, date limite, lieu, e-mail, formulaire, pièces
  demandées). On vérifie, on enregistre, et la fiche est partagée avec le groupe.
  Sans IA, ce sont des règles simples ; pour une lecture plus fine, **Réglages → IA pour « Coller une annonce »**
  (Gemini ou Groq gratuits, Ollama, ou Claude). Cette clé reste sur l'appareil de chacun, elle n'est pas partagée.

Astuce : s'abonner aux pages des salles, festivals et réseaux de la région et activer les notifications
d'événements ; Facebook fait le tri, « Coller une annonce » fait le reste.

## 3. L'IA : gratuite, locale ou Claude

L'IA lit chaque page comme un humain et en sort : nom, type, lieu, dates, **date limite**, pièces demandées,
contact, lien du formulaire, et une note de pertinence pour votre style. Sans IA, des règles simples font
une partie du travail (mots-clés, dates repérées après « date limite », « jusqu'au »… ; e-mails, liens de formulaire).

| Choix | Réglage | Coût | Qualité | Remarques |
|---|---|---|---|---|
| Aucune | `IA_FOURNISSEUR=aucune` | 0 € | correcte sur des pages simples | marche tout de suite |
| **Locale (Ollama)** sur la machine GitHub | `IA_FOURNISSEUR=ollama`, `IA_MODELE=qwen2.5:3b` | 0 € | moyenne | sans carte graphique : lent (≈ 30 s à 2 min par page), mais seules les pages modifiées sont relues |
| Gratuite en ligne (offre gratuite d'un fournisseur compatible OpenAI : Groq, Google Gemini, Mistral…) | `IA_FOURNISSEUR=compatible`, `IA_URL=…`, `IA_MODELE=…`, secret `IA_CLE` | 0 € dans les quotas | bonne | quotas et conditions changent : vérifier sur le site du fournisseur ; sur certaines offres gratuites, les textes envoyés peuvent servir à entraîner leurs modèles (ici : des pages publiques, donc peu sensible) |
| **Claude Haiku 5.5** (Anthropic) | `IA_FOURNISSEUR=claude` + secret `ANTHROPIC_API_KEY` | ≈ 0,10 $ par million de jetons lus (environ 750 000 mots) : **quelques centimes par mois** pour 30 à 40 pages par jour | très bonne | compte sur console.anthropic.com, à créditer de quelques dollars, qui durent des mois |

Exemples d'adresses pour `compatible` (à vérifier sur la documentation du fournisseur) :
Groq `https://api.groq.com/openai/v1`, Gemini `https://generativelanguage.googleapis.com/v1beta/openai`,
Ollama sur votre ordinateur `http://localhost:11434/v1`.

Le plafond `max_analyses_ia` dans `sources.yml` limite le nombre de pages analysées par nuit.

## 4. Le récapitulatif par e-mail

Utiliser une boîte mail du site (hébergement MassiveHoster) : dans le panneau d'hébergement, les réglages
« client de messagerie » donnent le serveur SMTP. En général : `SMTP_HOTE = mail.votre-domaine.fr`,
`SMTP_PORT = 465`, utilisateur = l'adresse complète, mot de passe = celui de la boîte.
L'e-mail part seulement s'il y a des nouveautés ou une clôture dans les 14 jours.
Sans configuration, le récapitulatif est écrit dans `data/dernier-rapport.md`.

## 5. Travail en groupe avec Firebase

1. console.firebase.google.com → votre projet (ou un nouveau) → **Ajouter une application Web** → copier `firebaseConfig`.
2. **Authentication → Méthode de connexion → Google : activer.**
   **Authentication → Paramètres → Domaines autorisés** : ajouter `<compte>.github.io` (et votre domaine si l'outil est aussi sur MassiveHoster).
3. **Firestore Database → Créer** (mode production), puis **Règles** : coller `firestore.rules`
   en remplaçant les adresses par celles des membres du groupe → Publier.
4. Dans l'outil en ligne : **Réglages → Travail en groupe** : coller `firebaseConfig` → *Se connecter avec Google*.
   Chaque membre fait la même chose sur son appareil.

Sont partagés : candidatures, contacts, kit de com, modèles de messages. Les modifications simultanées
sont fusionnées fiche par fiche (la plus récente gagne). La connexion Google ne fonctionne pas
en ouvrant `index.html` comme fichier local : il faut passer par l'adresse en ligne.
Firebase reste gratuit (offre Spark) pour cet usage.

## 6. Option : héberger l'outil sur MassiveHoster

Ajouter les secrets `FTP_HOTE`, `FTP_UTILISATEUR`, `FTP_MOT_DE_PASSE` (et la variable `FTP_DOSSIER`, par défaut `booking`) :
chaque nuit, `index.html` et `data/veille.json` sont copiés sur le site, par ex. `https://votre-domaine.fr/booking/`.

## Tester sur un ordinateur

```bash
pip install -r veille/requirements.txt
```

```bash
python veille/veille.py
```
