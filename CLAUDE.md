# CLAUDE.md

Leia `AGENTS.md` primeiro: ele diz o que ler conforme a tarefa.

- Usar a skill: `SKILL.md`. Prompts prontos: `PROMPT.md`.
- Somente leitura na AWS, uma conta por coleta, nunca ler dados (segredos, objetos, itens).
- O HTML só sai de `scripts/build_report.py` com `assets/report_template.html` (SHA-256 conferido). Nunca gere HTML próprio.
- Histórico: `scripts/ledger.py atualizar` antes do build; nunca edite `historico/ledger.json` à mão (`docs/LEDGER.md`).
- Orçamento por produto, câmbio e política de tags ficam em `config/` (`docs/CONFIG.md`).
- Mudou o template? Atualize `assets/report_template.sha256`, rode `python3 scripts/demo/gerar_demo.py` e
  `python3 tests/run_checks.py --browser` (`docs/REPORT-UI.md`, `docs/TESTING.md`).
- Nova regra: `docs/RULES-ENGINE.md`. Textos: `docs/WRITING.md` e `docs/GLOSSARY.md`.
