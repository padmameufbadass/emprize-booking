# Emprize Dates

L'outil de booking du groupe, pensé pour le téléphone :
**https://padmameufbadass.github.io/emprize-booking/**

- **Opportunités** : tremplins, appels à candidatures, scènes ouvertes, jams et festivals trouvés chaque nuit
  dans la presse locale (Google Actualités) et les agendas publics (OpenAgenda), plus les annonces collées à la main.
- **Lieux** : les salles, bars et lieux qui programment des concerts autour de Lille, classés selon la place qu'ils
  font au rock / punk / metal, avec leurs contacts (trouvés dans les agendas et sur leur site).
- **Notre kit** : présentation, liens, documents. C'est ce qui remplit chaque mail.

Sur chaque fiche, **« Envoyer le mail »** ouvre la messagerie du téléphone avec le destinataire, l'objet et un
message rédigé (présentation, liens d'écoute, dossier de presse, fiche technique, page presse). On relit, on envoie.

## Installer sur le téléphone

Ouvrir l'adresse ci-dessus, puis :
- **iPhone (Safari)** : bouton Partager → « Sur l'écran d'accueil » ;
- **Android (Chrome)** : menu ⋮ → « Ajouter à l'écran d'accueil ».

## À faire une fois : le kit

1. Modifier **`kit.json`** (sur GitHub : ouvrir le fichier → crayon ✏️ → *Commit changes*) :
   présentation, formation, ville, liens, contact booking, et `copie_au_groupe` (une adresse qui reçoit
   une copie de chaque mail envoyé : tout le groupe voit ce qui est parti, pas de doublon).
2. Déposer dans le dossier **`docs/`** (*Add file → Upload files*) : `dossier-de-presse.pdf`,
   `fiche-technique.pdf`, `photo-presse.jpg`.

La page presse **`kit.html`** est générée à partir du kit : c'est le lien envoyé aux programmateurs.

## La recherche automatique

Elle tourne chaque nuit sur GitHub (*Actions → Veille Emprize*) et ne demande aucun réglage.
Pour changer la zone, la distance ou les villes : `veille/sources.yml`, rubrique `zone_recherche`.

On peut y ajouter ses propres sources (`sources:` dans le même fichier) : alertes Google en flux RSS,
pages de festivals, agendas .ics. Une IA facultative peut lire ces pages plus finement
(variables `IA_FOURNISSEUR`, `ANTHROPIC_API_KEY` ou `IA_URL` / `IA_CLE`, voir ci-dessous).

### Réglages facultatifs (Settings → Secrets and variables → Actions)

| Nom | Type | Rôle |
|---|---|---|
| `SMTP_HOTE`, `SMTP_PORT`, `SMTP_UTILISATEUR`, `SMTP_MOT_DE_PASSE` | secrets | envoi d'un récapitulatif des nouveautés par e-mail (boîte MassiveHoster : `mail.votre-domaine.fr`, port 465) |
| `MAIL_DESTINATAIRES` | secret | `a@x.fr, b@y.fr` |
| `APP_URL` | variable | adresse de l'outil, mise en lien dans le récapitulatif |
| `IA_FOURNISSEUR` | variable | `aucune` (défaut), `claude`, `compatible` ou `ollama` |
| `ANTHROPIC_API_KEY` / `IA_CLE`, `IA_URL`, `IA_MODELE` | secrets / variables | pour l'IA choisie |
| `FTP_HOTE`, `FTP_UTILISATEUR`, `FTP_MOT_DE_PASSE` | secrets | copie de l'outil sur le site MassiveHoster (dossier `FTP_DOSSIER`, défaut `booking`) |

Facebook et Instagram ne sont pas lisibles automatiquement (connexion obligatoire) : une annonce vue
là-bas se copie et se colle avec **« Coller une annonce »**.

## Fichiers

```
index.html            l'outil (téléphone)
kit.json              le kit du groupe      ← à remplir
docs/                 PDF et photos         ← à déposer
kit.html              la page presse
complet.html          l'ancienne version complète (ordinateur : pipeline, agenda, Firebase)
veille/veille.py      la recherche de nuit ; veille/ratissage.py : presse, agendas, contacts des lieux
veille/sources.yml    zone de recherche et sources en plus
data/veille.json      les résultats (mis à jour chaque nuit)
```

## Tester sur un ordinateur

```bash
pip install -r veille/requirements.txt
```

```bash
python veille/veille.py
```
