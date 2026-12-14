# Arquitetura

## Visão de ponta a ponta

```
            (1) collect.py              (2) analyze.py                (3) análise         (4) ledger.py              (5) build_report.py
AWS (lê) ──► finops-out/<conta>/<ts>/ ──► findings.json ...   ──► llm_digest.md ──► ai/*.json ──► historico/ledger.json ──► HTML fixo
 boto3        raw/<coletor>.json          costs.json (previsão,       modelo lê só          validate_ai.py   (confirma, reabre,      template
 1 conta      meta.json                     tag, semana, top)         o digest                               lê marcações)          + dados
                                          workloads.json, tags.json                                                                   + config/
                                          resources.json, versions.json                                                               + estado
```

| Etapa | Arquivo | Entrada | Saída | Determinística |
|---|---|---|---|---|
| 1 | `scripts/collect.py` | profile, regiões, `--politica-tags` | `raw/*.json`, `meta.json` | sim |
| 2 | `scripts/analyze.py` + `workloads.py`, `cost_views.py`, `resource_index.py`, `pricing.py`, `playbooks.py` | execução | JSONs + `llm_digest.md` | sim |
| 3 | modelo | `llm_digest.md` + consultas pontuais | `ai/` (6 arquivos) | não |
| 3b | `scripts/validate_ai.py` + `writing_rules.py` | `ai/` | ok ou erros | sim |
| 4 | `scripts/ledger.py` + `report_model.py` | execuções, `config/`, marcações | `historico/ledger.json` | sim |
| 5 | `scripts/build_report.py` + `report_model.py` | execuções, `config/`, histórico, `--carry-from` | HTML autocontido | sim |

## Coletor

- `Ctx` encapsula o boto3 (`call`, `pages`, `tokens`), classifica erros (`access_denied`, `not_enabled`, `error`) e `scrub()` tira
  chaves sensíveis antes de gravar.
- Globais: S3, Route 53, CloudFront, IAM, Organizations (inclusive a política de tags efetiva), Cost Explorer, Savings Plans,
  Budgets, Trusted Advisor, Cost Optimization Hub, Health.
- Cost Explorer na v3: custo por chave de alocação (mês fechado e corrente), `aws:createdBy` dos recursos sem a primeira tag,
  Cost Categories, previsão do mês e dos próximos 3 meses, custo diário por serviço em 14 dias e custo por recurso em 14 dias
  (só quando os dados por recurso estão ligados).
- Regionais: EC2, Auto Scaling (com atividades de escala de 14 dias dos grupos de Kubernetes), ELB, EKS (com detecção do
  Container Insights por `cloudwatch:ListMetrics`), ECS, RDS, ElastiCache, OpenSearch, Lambda e os demais.
- Métricas (`GetMetricData`, 14 dias): CPU, conexões, tráfego, I/O dos volumes anexados, espaço livre do RDS, CPU e memória
  do ECS e, com Container Insights, `node_*` por cluster e `pod_*` por namespace.

## Regras

- `Engine.add(...)` cria o achado com id estável `RULE-<sha1(conta|região|regra|recursos)[:8]>`, análise, "Como aplicar",
  via, prazo e criticidade (`max(peso da economia, piso de risco)`). `dedupe_totals()` garante uma contagem por recurso.
- `workloads.py`: `EKS-CLUSTER-OVERSIZED`, `EKS-REQUESTS-ABOVE-USAGE`, `EKS-NO-CONTAINER-INSIGHTS`, `EKS-NO-AUTOSCALER`,
  `EKS-AUTOSCALER-IDLE`, `EKS-MIN-EQUALS-DESIRED`, `RDS-STORAGE-OVERALLOCATED`, `EBS-INUSE-NO-IO` e a comparação com EC2
  Instance Savings Plans no item de compra. Devolve `workloads.json` (clusters, namespaces, autoscaler, custo escondido, ECS).
- `cost_views.py` e `resource_index.py` completam `costs.json`, `tags.json` e `resources.json`.

## Histórico

`ledger.py` lê as execuções com `build_report.build()` (mesma junção de regras e etapa 3), aplica as marcações, compara com o
histórico e grava transições e indicadores. Regras de estado em `docs/LEDGER.md`. `report_model.kpi_snapshot()` é a mesma
função que o build usa para os indicadores, então as curvas e o valor atual nunca divergem.

## Build

1. Confere o SHA-256 do template; recusa template alterado.
2. Valida a etapa 3 (`validate_ai.py`) e a configuração (`report_model.load_config`).
3. `merge_run()` junta regras, `ai_findings.json` e `ai_annotations.json`; agrega custos, compromissos, workloads e tags.
4. `report_model` calcula configuração da página, conformidade de tags, alocação e indicadores atuais.
5. `history_view()` traz do histórico o estado de cada item, as coletas e os eventos recentes, e repõe itens abertos da
   análise aprofundada que não vieram nesta execução.
6. Injeta os dados (`/*__FINOPS_DATA__*/`, contrato `aws-finops-report/2`) e o estado (`/*__FINOPS_STATE__*/`).

## Relatório

Página única sem dependências externas, JavaScript sem framework. O estado do arquivo guarda marcações, notas, jornadas e
ajustes de orçamento. Detalhes em `docs/REPORT-UI.md`.

## Demo offline

`scripts/demo/fake_aws/` tem `boto3` e `botocore` falsos que despacham cada chamada para `world.World.handle()`
(`h_<serviço>__<operação>`). `world.py` descreve 4 contas fictícias, `ai_demo.py` simula a etapa 3 e `gerar_demo.py` monta um
histórico de quatro coletas, aplica a coleta atual com `ledger.py` e gera o HTML com `assets/config-exemplo/`.
