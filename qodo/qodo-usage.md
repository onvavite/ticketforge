# Qodo — Comment Qodo a été utilisé (TicketForge)

> **Statut phase 1 (2 déc. 2026, 09:10 PST) : AUCUNE commande Qodo réelle n'a été
> exécutée.** Le CLI est en `not_logged_in` (voir `evidence/qodo-status.md`).
> Ce document décrit donc l'intégration **PRÉVUE** — ce qui se branchera où dès que
> le login aboutit — et sera mis à jour commande par commande avec les sorties
> verbatim dès la première exécution réelle.
>
> **Règle : aucune ligne de la section « Exécutions réelles » ne sera écrite
> sans une sortie verbatim archivée dans `evidence/`.**

## 1. Inventaire vérifié du CLI (2.9.1)

Chemin : `~/.qodo/bin/qodo` (PAS dans le PATH — chemin complet obligatoire).

Commandes réelles (vérifiées via `qodo --help`, sortie verbatim dans
`evidence/qodo-help-verbatim.txt`) :

| Commande | Rôle réel | État phase 1 |
|---|---|---|
| `qodo status` / `qodo whoami` | montre le login courant (validé contre le QAR) | `not_logged_in` |
| `qodo login` | authentifie, stocke les credentials dans `~/.qodo` | **non relancé par moi** (login déjà en cours côté Onvavite) |
| `qodo setup` | first-run setup : login puis activation pour les coding agents | bloqué par le login |
| `qodo agents` | installe Qodo pour les coding agents locaux, inspecte le lifecycle | catalogue vide sans login |
| `qodo read` | passerelle read-only (`whoami`, `tools`) | bloqué par le login |
| `qodo tools` | découvre les contrats exacts des managed tools | **catalogue vide** (`no_catalog`) |
| `qodo review` | review des changements locaux non poussés (agent pre-pr-review) | bloqué par le login |
| `qodo plan-review` | review d'un plan d'implémentation avant code | bloqué par le login |
| `qodo skills` | liste / installe / met à jour les skills Qodo | **0 skill installé** |
| `qodo update` | met à jour le CLI | non utilisé (pas nécessaire) |

**Commandes qui N'EXISTENT PAS — ne pas les invoquer, ne pas les promettre :**
`qodo gen`, `qodo cover`, toute commande de génération de code ou de couverture.
La génération de code et la couverture de tests de la factory NE passent PAS par
le CLI Qodo : elles sont faites par l'agent (génération) et par la CI (tests +
couverture). Qodo intervient comme **reviewer** (review locale + review de PR)
et comme **reviewer de plan** — c'est son rôle réel dans cette factory.

Skills Qodo (aucun installé en phase 1) :
- `qodo-setup` (recommandé) — connexion du runtime.
- `qodo-codebase-wisdom` (recommandé) — compréhension code/historique/impact.
- `qodo-review` (recommandé) — review locale avant PR.
- `qodo-review-resolver` (recommandé) — audit/résolution des findings de PR.
- `qodo-get-rules`, `qodo-manage-standards` (optionnels).

## 2. Intégration PRÉVUE dans la factory TicketForge

Pipeline : ticket → implémentation → tests → **review Qodo** → quality gate → merge.

| Étape factory | Intervention Qodo prévue | Commande (à exécuter dès login OK) |
|---|---|---|
| Intake / plan | Review du plan d'implémentation avant code | `qodo plan-review --document <plan>.md --repo onvavite/ticketforge@<branche>` |
| Implémentation terminée, avant PR | Review locale des changements non poussés | `qodo review --base main --repo onvavite/ticketforge` (ou `--target <branche>`) |
| PR ouverte | Review Qodo de la PR (via l'app GitHub Qodo si connectée, sinon review locale re-jouée et jointe en commentaire de PR) | sortie `qodo review` archivée + lien PR |
| Résolution des findings | Audit et résolution des findings avec citation | skill `qodo-review-resolver` (`qodo skills install qodo-review-resolver`) |
| Quality gate | Le gate exige : review Qodo exécutée (sortie archivée), 0 finding bloquant non résolu, CI verte | verdict dans `evidence/gate-verdict.json` |

Contexte attaché à chaque review (pour la traçabilité) :
`--ticket <url de l'issue GitHub>` et `--context-file` JSON
(`{ decisions, notes, recent_work }`, ou `.qodo/session-context.json`).

## 3. Exécutions réelles

### 3.1 Vérifications de statut (read-only, sans login — les seules commandes ayant tourné)

| Date (PST) | Commande | Résultat | Preuve verbatim |
|---|---|---|---|
| 2 déc. 2026 09:09 | `~/.qodo/bin/qodo --version` | `2.9.1` | `evidence/qodo-cli-status-verbatim.txt` |
| 2 déc. 2026 09:09 | `~/.qodo/bin/qodo status` | `not_logged_in` (trace 1004395c…) | `evidence/qodo-cli-status-verbatim.txt` |
| 2 déc. 2026 09:09 | `~/.qodo/bin/qodo whoami` | `not_logged_in` (trace 2485e052…) | `evidence/qodo-cli-status-verbatim.txt` |
| 2 déc. 2026 09:10 | `~/.qodo/bin/qodo --help` | liste des commandes (voir §1) | `evidence/qodo-help-verbatim.txt` |
| 2 déc. 2026 09:10 | `~/.qodo/bin/qodo help` | workflows + safety contract | `evidence/qodo-agent-help-verbatim.txt` |
| 2 déc. 2026 09:10 | `~/.qodo/bin/qodo help workflows --json` | 4 workflows, source qodo-ai/qodo-skills | `evidence/qodo-help-workflows-verbatim.json` |
| 2 déc. 2026 09:10 | `~/.qodo/bin/qodo review --help` | options de review (voir §2) | `evidence/qodo-review-help-verbatim.txt` |
| 2 déc. 2026 09:10 | `~/.qodo/bin/qodo plan-review --help` | options de plan-review | `evidence/qodo-plan-review-help-verbatim.txt` |
| 2 déc. 2026 09:10 | `~/.qodo/bin/qodo skills list` | 0 skill installé | `evidence/qodo-skills-list-verbatim.txt` |
| 2 déc. 2026 09:10 | `~/.qodo/bin/qodo tools help --json` | erreur `no_catalog` | `evidence/qodo-tools-help-verbatim.txt` |
| 2 déc. 2026 09:10 | `~/.qodo/bin/qodo login --help` | options de login (lecture seule, pas d'exécution) | `evidence/qodo-login-help-verbatim.txt` |

### 3.2 Reviews / plan-reviews / générations Qodo

**AUCUNE.** (À compléter en phase 2, avec sorties verbatim, dès que le login aboutit.)

## 4. Plan de la phase 2 (exécution de bout en bout, après GO coordinateur)

Ticket frais : ajouter le flag `--json` à `list` de `examples/demo-app`.

1. Re-vérifier le login : `qodo status` doit afficher un principal connecté.
2. Installer le skill review : `qodo skills install qodo-review` (sortie verbatim).
3. Plan-review du plan d'implémentation du ticket (sortie verbatim).
4. Implémentation + tests (agent), puis review locale :
   `qodo review --base main --ticket <url issue> --repo onvavite/ticketforge`
   (sortie verbatim dans `evidence/`, `--async` + `qodo review status <id>` si besoin).
5. PR via API GitHub ; review Qodo de la PR ; résolution des findings
   (skill `qodo-review-resolver`) ; re-review si findings corrigés.
6. Quality gate : CI verte (ID run Actions) + review Qodo sans bloquant →
   verdict dans `evidence/gate-verdict.json`, puis merge.
7. Toutes les preuves poussées sur la branche `qodo-evidence` via `gh api`.

Si le login n'aboutit jamais avant la deadline, la phase 2 s'exécute **sans**
review Qodo : le gate le dira noir sur blanc (`qodo_review: "not_run_login_blocked"`)
et la soumission hackathon documentera honnêtement que le compte Qodo n'a pas
pu être connecté pendant le hackathon — aucune review fabriquée.

---
*Spécialiste Intégration Qodo & Preuves — TicketForge — phase 1, 2 déc. 2026.*
