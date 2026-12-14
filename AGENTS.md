# AGENTS.md · aws-finops-audit

Ponto de entrada para qualquer agente (Claude, Copilot, Codex, GPT, Gemini, Cursor) e para pessoas que vão **usar** ou
**manter** esta skill. Leia este arquivo inteiro antes de mexer em qualquer coisa.

## 1. O que é

Skill de análise FinOps **somente leitura** de contas AWS (DEV, HML, PRD, TOOLS). Coleta inventário, custos, métricas e tags,
aplica as regras, recebe uma análise aprofundada do modelo, mantém um **histórico** de correções entre coletas e gera **um HTML
interativo de formato fixo**. O orçamento é por **produto** (conjunto de contas), com câmbio fixo e visão em US$ ou R$.

## 2. Qual é a sua tarefa?

| Se você vai | Leia | Não faça |
|---|---|---|
| **Usar** a skill numa conta real | `SKILL.md` e `PROMPT.md` | alterar recursos na AWS; criar HTML próprio |
| Fazer a **etapa 3** | `SKILL.md` § Etapa 3, `references/ai-output-schemas.md`, `docs/WRITING.md`, `examples/ai/` | gravar arquivos fora dos 6 permitidos em `ai/` |
| Configurar **orçamento, câmbio e tags** | `docs/CONFIG.md`, `assets/config-exemplo/` | colocar a mesma conta em dois produtos |
| Montar o **histórico e a coleta agendada** | `docs/LEDGER.md`, `assets/pipeline/` | editar `ledger.json` à mão; dar escrita na AWS ao pipeline |
| **Adicionar ou ajustar uma regra** | `docs/RULES-ENGINE.md`, `references/rules-matrix.md` | regra sem `analysis` e `implementation`; contar economia duas vezes |
| Mexer no **relatório (template)** | `docs/REPORT-UI.md`, `docs/DECISIONS.md` | editar o template sem atualizar o SHA-256 e rodar os testes |
| Entender a **arquitetura** | `docs/ARCHITECTURE.md` | |
| Validar uma mudança | `docs/TESTING.md`, `python3 tests/run_checks.py --browser` | entregar sem rodar os testes |
| Escrever textos e nomes | `docs/WRITING.md`, `docs/GLOSSARY.md` | "time global", "IA" em textos exibidos, "&" em nomes, travessão |

## 3. Regras de ouro

1. **Somente leitura na AWS** (`describe`, `list`, `get`, `batch-get`, `sts get-caller-identity`). Nada de criar, alterar, parar
   ou apagar, nem em DEV. Credencial de admin temporário de GMUD não serve. Comandos de alteração existem só como texto em
   "Como aplicar".
2. **Nunca leia dados**: segredos, parâmetros criptografados, objetos S3, itens de banco. A policy da skill nega isso.
3. **Uma conta por coleta**, confirmada com `aws sts get-caller-identity`.
4. **Formato fixo**: a página só sai de `scripts/build_report.py` com `assets/report_template.html` (SHA-256 em
   `assets/report_template.sha256`). A etapa 3 produz dados, nunca HTML.
5. **Não invente** EOL, preços ou economias. Cite a fonte.
6. **Escrita**: português técnico, frases curtas, número no lugar de adjetivo (`docs/WRITING.md`).
7. **Saída sensível**: `finops-out/`, o HTML e o repositório do histórico são privados.

## 4. Contratos

- Etapa 3: `ai_findings.json`, `ai_annotations.json`, `ai_versions.json`, `well_architected.json`, `finops_maturity.json`,
  `executive_summary.md` (schemas em `schemas/`, validação em `scripts/validate_ai.py`).
- Enumerações: `severity` CRITICAL HIGH MEDIUM LOW INFO; `category` idle rightsizing modernization pricing_model scheduling
  storage data_transfer lifecycle governance architecture hygiene; `execution_path` iac gmud manual; `horizon` quick_win
  d30_60 d60_90 backlog.
- Configuração: `schemas/orcamento.schema.json`, `schemas/politica-tags.schema.json`.
- Histórico: `schemas/ledger.schema.json`. Dados da página: `schemas/report_data.schema.json` (`aws-finops-report/2`).

## 5. Sequência

```bash
python3 scripts/collect.py --profile <PROFILE> --ambiente <DEV|HML|PRD|TOOLS> --out ./finops-out --politica-tags config/politica-tags.json
python3 scripts/analyze.py finops-out/<conta>/<ts> --expected-regions sa-east-1,us-east-1
# etapa 3: ler llm_digest.md e gravar ai/
python3 scripts/validate_ai.py finops-out/<conta>/<ts>
python3 scripts/ledger.py atualizar --historico historico/ledger.json --config config/ --marcacoes historico/marcacoes/ finops-out/*/<ts>
python3 scripts/build_report.py finops-out/*/<ts> --config config/ --historico historico/ledger.json --out relatorio-finops.html
```
Sem AWS: `python3 scripts/demo/gerar_demo.py`. Testes: `python3 tests/run_checks.py --browser`.

## 6. Mapa de arquivos

```
SKILL.md, AGENTS.md, CLAUDE.md, PROMPT.md
scripts/collect.py          coletor boto3 somente leitura (uma conta)
scripts/analyze.py          motor de regras, dedupe, digest; chama os módulos abaixo
scripts/workloads.py        capacidade EKS (Container Insights, autoscaler, custo escondido), ECS, storage RDS, EBS sem I/O
scripts/cost_views.py       previsão, custo por tag, semana por serviço, recursos mais caros
scripts/resource_index.py   tags.json (com e sem tags) e resources.json (base do histórico)
scripts/playbooks.py        "Como aplicar" por regra (texto)
scripts/pricing.py          preços de referência e fatores por região
scripts/report_model.py     config, conformidade de tags, alocação e indicadores (build e histórico)
scripts/ledger.py           histórico entre coletas e relatório gerencial
scripts/validate_ai.py      contrato da etapa 3 e regras de escrita
scripts/writing_rules.py    regras de escrita compartilhadas (validação e testes)
scripts/build_report.py     injeta dados no template fixo
scripts/demo/               boto3 falso, parque fictício, etapa 3 simulada, histórico fictício
assets/report_template.html (+ .sha256), assets/config-exemplo/, assets/pipeline/
references/, docs/, schemas/, tests/run_checks.py, examples/
```
