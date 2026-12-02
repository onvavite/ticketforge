# Ticket frais — Démo de bout en bout (phase 2)

> **TEMPLATE — à remplir lors de l'exécution réelle de la phase 2.**
> Aucune des valeurs ci-dessous n'est encore réelle.

## Ticket

- **Titre :** Ajouter le flag `--json` à la commande `list` de `examples/demo-app`
- **Issue GitHub :** _(URL à remplir — issue créée via `gh api` en phase 2)_
- **Numéro :** _(à remplir)_
- **Branche de travail :** _(à remplir, ex. `feat/list-json-flag`)_
- **Auteur de l'intake :** Spécialiste Intégration Qodo & Preuves (phase 2)

## Description (intake)

La commande `list` de `examples/demo-app` affiche aujourd'hui une sortie
texte uniquement. Ajouter un flag `--json` qui :

1. Accepte `--json` en argument de `list`.
2. Émet la même liste au format JSON valide sur stdout (un tableau JSON).
3. Ne change pas le comportement par défaut (sans flag : sortie texte inchangée).
4. Renvoie un code de sortie non nul avec un message d'erreur clair si la
   sortie JSON ne peut pas être produite.

## Critères d'acceptation

- [ ] `list` sans flag : sortie texte inchangée.
- [ ] `list --json` : JSON valide, même contenu que la sortie texte.
- [ ] Tests automatisés couvrant les deux modes (texte + JSON) et le cas d'erreur.
- [ ] CI verte sur la PR.
- [ ] Review Qodo exécutée, findings traités (ou `not_run_login_blocked`
      documenté honnêtement si le login Qodo n'a pas abouti).
- [ ] Quality gate : verdict `pass` dans `evidence/gate-verdict.json`.

## Plan d'implémentation

_(À écrire en phase 2 avant le code, puis soumis à `qodo plan-review`
si le login a abouti — sortie verbatim archivée.)_

## Preuves (liens — à remplir en phase 2)

| Preuve | Lien / fichier |
|---|---|
| Issue | _ |
| Plan-review Qodo | `evidence/` _(sortie verbatim)_ |
| PR | _ |
| Review Qodo de la PR | `evidence/` _(sortie verbatim)_ |
| Run CI (Actions) | _ (ID run) |
| Verdict du gate | `evidence/gate-verdict.json` |
| Merge (commit SHA) | _ |
