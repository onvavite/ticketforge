# Qodo — Statut vérifié (phase 1)

> **Honnêteté absolue : ce document dit ce qui a été vérifié, pas ce qu'on espère.**
> Aucune review Qodo n'a tourné sur ce repo. Aucune couverture Qodo n'a été générée.
> Si ce document est lu après la phase 2, il doit être mis à jour avec les preuves réelles
> (ou remplacé par `evidence/qodo-status-phase2.md`).

## Verdict au 2 déc. 2026, 09:10 PST (17:10 UTC)

| Point | Résultat vérifié |
|---|---|
| CLI Qodo installé | OUI — `~/.qodo/bin/qodo`, version **2.9.1** (le brief annonçait 2.4.0 ; la version réelle est 2.9.1) |
| CLI dans le PATH | NON — à appeler par son chemin complet `~/.qodo/bin/qodo` |
| Statut login | **`not_logged_in`** — `qodo status` et `qodo whoami` renvoient tous deux `not_logged_in: Not logged in. Run `qodo login`.` |
| Processus `qodo login` vivant | **NON** — `ps aux` à 09:10 PST ne montre aucun processus `qodo.mjs` de login (seuls mes propres shells d'invocation). Le code **MLZ4-VP57** cité dans le brief n'a plus de processus vivant derrière lui. |
| Credential stockée | **NON** — `~/.qodo/auth.key` fait **1 octet** (quasi vide), modifié 17:07 UTC. Aucune clé API stockée. |
| Catalogue d'outils gérés | **VIDE** — `qodo tools help --json` renvoie `{"error":{"code":"no_catalog","message":"No tool catalog cached. Run `qodo login` or `qodo tools --refresh`."}}` |
| Skills Qodo installés | **AUCUN** — `qodo skills list` : qodo-setup, qodo-codebase-wisdom, qodo-review, qodo-review-resolver, qodo-get-rules, qodo-manage-standards = tous « Not installed ». |
| Review Qodo déjà exécutée sur un repo de ce compte | **AUCUNE** (historique : login jamais abouti — 10 nov. bloqué à la vérification Google, 19 nov. timeout après ~5 min). |

## Sorties exactes (verbatim)

```
$ ~/.qodo/bin/qodo --version
2.9.1

$ ~/.qodo/bin/qodo status
│
■  not_logged_in: Not logged in. Run `qodo login`.
  trace 1004395cbda23a849a2a026f4df3f8d4

$ ~/.qodo/bin/qodo whoami
│
■  not_logged_in: Not logged in. Run `qodo login`.
  trace 2485e052dae17590f343561a07903c5c
```

Les sorties complètes sont archivées verbatim dans `evidence/` :
- `qodo-cli-status-verbatim.txt` (version + status + whoami)
- `qodo-help-verbatim.txt` (`qodo --help`)
- `qodo-agent-help-verbatim.txt` (`qodo help`)
- `qodo-review-help-verbatim.txt` (`qodo review --help`)
- `qodo-plan-review-help-verbatim.txt` (`qodo plan-review --help`)
- `qodo-skills-list-verbatim.txt` (`qodo skills list`)
- `qodo-help-workflows-verbatim.json` (`qodo help workflows --json`)
- `qodo-tools-help-verbatim.txt` (`qodo tools help --json` → erreur no_catalog)
- `qodo-login-help-verbatim.txt` (`qodo login --help`)
- `qodo-login-process-check.txt` (ps + auth.key, 09:10 PST)

## Capacités RÉELLES du CLI (inventaire vérifié, rien d'inventé)

Commandes existantes (`qodo --help`, v2.9.1) :
`help`, `uninstall`, `login`, `setup`, `agents`, `logout`, `whoami|status`, `read`,
`tools`, `update`, `review`, `plan-review`, `skills`.

Commandes **absentes** (ne pas les invoquer, elles n'existent pas) :
- **pas de `qodo gen`** (génération de code)
- **pas de `qodo cover`** (génération de couverture de tests)
- **pas de commande `agents` d'exécution** au sens génération — `qodo agents` ne fait que
  l'installation/lifecycle des skills pour les coding agents locaux.

Workflows documentés par `qodo help` (skills à installer, aucun installé) :
- `qodo-setup` — connecter le runtime et vérifier l'agent.
- `qodo-codebase-wisdom` — comprendre le code, l'historique, l'impact cross-repo.
- `qodo-review` — review locale des changements avant PR.
- `qodo-review-resolver` — lire, auditer et résoudre les findings Qodo d'une PR.

Commandes utilisables **dès que le login aboutit** (vérifiées dans leurs `--help`) :
- `qodo review [pathspec...]` — review des changements locaux non poussés
  (options `--base`, `--target`, `--repo`, `--ticket`, `--context-file`,
  `--full`, `--extended`, `--deep`, `--fast`, `--async` + `qodo review status <id>`).
- `qodo plan-review --document plan.md` — review d'un plan d'implémentation avant code
  (exit 0 = revu, 3 = identique à la dernière version, 1 = échec).
- `qodo read whoami --json` / `qodo read tools --json` — passerelle read-only.
- `qodo skills install <name>` — installer un skill (qodo-review, etc.).

## Blocage

Le login Qodo en cours côté Onvavite (code MLZ4-VP57) **n'a plus de processus vivant**
à 09:10 PST et `~/.qodo/auth.key` est vide : soit il a expiré, soit il n'a jamais
démarré sur cette machine. **Je ne relance pas `qodo login` moi-même** (consigne :
un login est déjà en cours côté Onvavite ; ne pas boucler).

**Conséquence : tant que le login n'aboutit pas, AUCUNE commande Qodo réelle
(review, plan-review, tools, skills) ne peut tourner.** `qodo/qodo-usage.md`
décrit l'intégration PRÉVUE, pas exécutée.

## Ce qu'il faut pour débloquer

1. Onvavite termine la connexion Google du login Qodo en cours (ou en relance un).
2. Vérification : `~/.qodo/bin/qodo status` doit afficher un principal connecté
   (et non `not_logged_in`), `~/.qodo/bin/qodo read whoami --json` doit réussir.
3. Alors seulement : `qodo skills install qodo-review`, puis `qodo review` sur la
   branche de travail, sorties archivées verbatim dans `evidence/`.

## Historique des vérifications

| Date (PST) | Vérification | Résultat |
|---|---|---|
| 2 déc. 2026 09:07 | `qodo status` (brief coordinateur) | not_logged_in |
| 2 déc. 2026 09:09 | `qodo status` + `qodo whoami` | not_logged_in (traces 1004395c…, 2485e052…) |
| 2 déc. 2026 09:10 | `ps aux` login + `auth.key` (1 octet) | aucun processus login vivant, aucune credential |
| 2 déc. 2026 09:10 | `qodo tools help --json` | erreur no_catalog |
| 2 déc. 2026 09:10 | `qodo skills list` | 0 skill installé |

---
*Spécialiste Intégration Qodo & Preuves — TicketForge — phase 1, 2 déc. 2026.*
*Ce fichier ne contient aucune preuve fabriquée. Toute affirmation y renvoie à une
sortie verbatim archivée dans `evidence/`.*
