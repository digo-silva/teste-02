# Formatos fixos da etapa 3 (análise aprofundada)

Arquivos permitidos em `<execução>/ai/` (qualquer outro é rejeitado por `validate_ai.py`). Todos são opcionais;
o relatório sai mesmo sem eles. Modelos prontos em `examples/ai/`. Textos em português; códigos em inglês.

## Enumerações

| Campo | Valores |
|---|---|
| `severity` | `CRITICAL` `HIGH` `MEDIUM` `LOW` `INFO` |
| `category` | `idle` (Ociosos e órfãos) · `rightsizing` (Dimensionamento) · `modernization` (Modernização) · `pricing_model` (Compromissos e Spot) · `scheduling` (Agendamento) · `storage` (Armazenamento e retenção) · `data_transfer` (Transferência de dados) · `lifecycle` (Versões e EOL) · `governance` (Governança e alocação) · `architecture` (Arquitetura) · `hygiene` (Higiene) |
| `confidence`, `effort`, `change_risk` | `HIGH` `MEDIUM` `LOW` |
| `execution_path` | `iac` (IaC/Pipeline) · `gmud` (GMUD, produção) · `manual` (console/CLI, típico de DEV e de ajustes de conta) |
| `horizon` | `quick_win` (0-30 dias) · `d30_60` · `d60_90` · `backlog` |
| `status` | `NEW` `ACCEPTED` `IN_PROGRESS` `DONE` `WONT_FIX` `FALSE_POSITIVE` |

## 1. `ai_findings.json`: novos achados (lista)

```json
[{
  "id": "AI-GLUE-FLEX-001",
  "rule_id": "AI-GLUE-FLEX",
  "title": "Mover dev-etl-conciliacao e dev-etl-relatorios para a classe Flex do Glue",
  "description": "O que está errado e por que custa (Problema).",
  "analysis": "O que foi verificado, com números: os dois jobs rodam às 02h, levam 18 e 9 min, sem SLA; Flex custa ~34% menos por DPU-hora.",
  "service": "Glue",
  "category": "pricing_model",
  "severity": "LOW",
  "region": "sa-east-1",
  "resources": [{"id": "dev-etl-conciliacao", "name": "", "detail": "G.2X, 10 workers"}],
  "monthly_cost": 140.0,
  "monthly_savings": 49.0,
  "cost_avoidance": null,
  "confidence": "MEDIUM",
  "effort": "LOW",
  "change_risk": "LOW",
  "execution_path": "iac",
  "horizon": "quick_win",
  "recommendation": "Ação técnica específica: definir execution_class = FLEX nos dois jobs e auto scaling de workers.",
  "steps": ["passo 1", "passo 2"],
  "implementation": ["resource \"aws_glue_job\" \"etl\" {\n  execution_class = \"FLEX\"\n}", "aws glue update-job ..."],
  "verify_cmd": "aws glue get-jobs --region sa-east-1 --query 'Jobs[].[Name,ExecutionClass,WorkerType]'",
  "evidence": "De onde vieram os números (Cost Explorer, CLI, métricas).",
  "refs": {"waf": ["COST07-BP01"], "finops": ["Rate Optimization"], "docs": ["https://docs.aws.amazon.com/..."]}
}]
```
Regras: `title` começa pela ação ("Reduzir X de A para B", "Contratar…", "Excluir…"); `analysis` traz o que foi
verificado (métricas, idades, custos, configuração); `recommendation` diz recurso, de → para, quantidade, valor e prazo;
`implementation` traz comandos AWS CLI e trechos de IaC para a equipe executar (a skill nunca executa). Não cite "time global":
a equipe executa tudo pela via indicada. `id` único e **estável entre execuções**, no formato `AI-<TEMA>-<sha1(conta|região|tema|ids dos recursos)[:8]>` (o histórico acompanha o item por esse id; um id novo a cada execução faz o item reaparecer como novo); `monthly_savings` exige `evidence`; `verify_cmd` só com comandos de leitura;
referências WA no formato `COSTnn-BPnn` (ou `SEC`, `REL`, `PERF`, `OPS`, `SUS`). Conta, alias e ambiente são preenchidos pelo build.

## 2. `ai_annotations.json`: ajustes em achados existentes (objeto)

```json
{
  "<id do achado em findings.json ou ai_findings.json>": {
    "priority": 1,
    "severity": "HIGH",
    "analysis": "Análise técnica adicional (aparece no bloco Análise, depois da análise automática).",
    "recommendation": "Substitui a recomendação automática por uma mais precisa.",
    "implementation": ["comandos/trechos que entram primeiro em Como aplicar"],
    "steps": ["passos em ordem"],
    "note": "Justificativa (obrigatória, ou analysis, ao mudar severidade, economia ou marcar falso positivo).",
    "false_positive": false,
    "monthly_savings": 2065.0,
    "cost_avoidance": null,
    "execution_path": "gmud",
    "horizon": "d30_60",
    "status": "ACCEPTED",
    "confidence": "MEDIUM"
  }
}
```
Use `priority` 1..N para ordenar o plano de ação (1 = primeiro). `false_positive: true` tira o achado do total.
Exemplo de recomendação no nível esperado: *"Contratar Compute Savings Plan de US$ 6,90/h (70% da recomendação de US$ 9,80/h),
1 ano, sem upfront, com início no dia seguinte ao fim do sp-prd-0001 (17/01/2027), cobrindo as 12 m5.2xlarge do nodegroup
prd-eks/ng-core (117+ dias no ar) e as 3 c5.xlarge avulsas (309+ dias). Reavaliar o restante 30 dias depois da migração Graviton."*

## 3. `ai_versions.json`: ciclo de vida revalidado (lista)

```json
[{"service": "EKS", "resource": "prd-eks", "region": "sa-east-1", "component": "Kubernetes", "current": "1.33",
  "status": "EXTENDED", "end_standard": "2026-07-29", "end_extended": "2027-07-29", "target": "1.35",
  "extra_monthly_cost": 365.0, "notes": "Confirmado via describe-cluster-versions.",
  "sources": ["https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html"]}]
```
`sources` é obrigatório (URL oficial). Datas em `AAAA-MM-DD`. Quando `service` + `resource` já existem em `versions.json`,
a entrada atualiza a linha; senão, cria uma nova.

## 4. `well_architected.json`: pilar Custo e outros pilares (objeto)

```json
{
  "cost": [{"id": "COST07", "status": "NOT_MEETS", "notes": "Cobertura de SP de 38%...", "findings": ["COMMIT-SP-2cc56410"]}],
  "other_pillars": [{"pillar": "Confiabilidade", "status": "PARTIAL", "notes": "..."}]
}
```
`id`: `COST01`..`COST11`. `status`: `MEETS` `PARTIAL` `NOT_MEETS` `NOT_EVALUATED`.
`pillar`: `Excelência Operacional`, `Segurança`, `Confiabilidade`, `Eficiência de Desempenho`, `Otimização de Custos`, `Sustentabilidade`.

## 5. `finops_maturity.json`: fase e capacidades (objeto)

```json
{"phase": "OPTIMIZE",
 "capabilities": [{"capability": "Unit Economics", "maturity": "CRAWL", "notes": "Sem custo por transação."}]}
```
`phase`: `INFORM` `OPTIMIZE` `OPERATE`. `maturity`: `CRAWL` `WALK` `RUN` `NOT_EVALUATED`. Use os nomes de capacidade de
`references/finops-framework.md` para atualizar as linhas existentes.

## 6. `executive_summary.md`: resumo da conta (regras de `docs/WRITING.md`)

Markdown simples (títulos `#`, listas, **negrito**, `código`, links http/https), até ~600 palavras, sem HTML.
O resumo **consolidado** do parque vai num arquivo separado passado em `build_report.py --summary`.

## Schemas JSON

Os mesmos contratos em JSON Schema (draft 2020-12) estão em `schemas/`: `ai_findings.schema.json`,
`ai_annotations.schema.json`, `ai_versions.schema.json`, `report_state.schema.json` (progresso gravado no HTML) e
`report_data.schema.json` (dados injetados no template). `validate_ai.py` é a validação oficial; os schemas servem
para editores e outras IAs.

## Regras de escrita

Todo texto exibido (`title`, `description`, `analysis`, `recommendation`, `notes`, `steps`, `evidence` e o resumo) passa por
`scripts/writing_rules.py`. `validate_ai.py` recusa travessão, "time global", a palavra "IA", "&" em nomes, emoji, comentário
editorial ("vale destacar"), tom de propaganda ("solução robusta"), atribuição vaga ("especialistas recomendam"), gerúndio de
análise no fim da frase e resumo ao final. Explicação e exemplos em `docs/WRITING.md`. Comandos em `implementation` ficam de fora.
