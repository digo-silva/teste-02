# Permissões

## Opção recomendada (menor privilégio)

1. Managed policy **`ViewOnlyAccess`** (lista e descreve recursos, sem ler dados).
2. Policy suplementar **`scripts/iam-policy-finops.json`**: Cost Explorer, Budgets, Savings Plans, Compute Optimizer,
   Cost Optimization Hub, Trusted Advisor, Health, Pricing, métricas do CloudWatch, configurações de bucket e
   `tag:GetResources` (tags de todos os recursos, usadas em Tags, Alocação e Jornada), `cloudwatch:ListMetrics` (descobre o
   Container Insights e os namespaces), `autoscaling:DescribeScalingActivities` (autoscaler funcionando) e
   `organizations:DescribeEffectivePolicy` (política de tags efetiva da conta).
   Ela também **nega explicitamente** leitura de dados (objetos S3, segredos, parâmetros, itens de banco, `kms:Decrypt`).

Alternativa mais simples: `ReadOnlyAccess` + a mesma suplementar (o `Deny` continua bloqueando a leitura de dados).

## Pontos que costumam exigir ajuste de configuração

| Permissão / recurso | O que fazer |
|---|---|
| `ce:*` na conta-membro | liberar o Cost Explorer para contas-membro nas preferências de Billing da conta pagadora |
| Compute Optimizer / Cost Optimization Hub | fazer o opt-in (por conta ou pela organização) e conceder leitura |
| Trusted Advisor (API) e AWS Health (API) | exigem plano Business/Enterprise Support |
| Savings Plans / RIs | a leitura de recomendações por conta usa `AccountScope=LINKED`; a compra é feita na conta indicada na recomendação |
| `tag:GetResources` | sem ela Tags, Alocação estimada e Jornada ficam vazias |
| Tags de alocação de custo | ative squad, centro-custo, aplicacao e `aws:createdBy` em Billing, Cost allocation tags, na conta pagadora |
| Dados por recurso no Cost Explorer | opcional e pago; habilita "Recursos mais caros" com valor de fatura (14 dias) |
| Container Insights | add-on `amazon-cloudwatch-observability` em cada cluster; cobra métricas no CloudWatch |
| Split Cost Allocation Data para EKS | ligado na conta de gerenciamento; custo por namespace e workload no CUR |
| Coleta agendada | role somente leitura por conta com a mesma policy; o pipeline escreve só no repositório git |

Permissões negadas não param a coleta: viram lacunas em "Cobertura e método" e, quando relevantes, achados de governança.

## Custos da própria análise

- Cost Explorer API: US$ 0,01 por requisição (cerca de 30 por conta por execução na v3; semanal dá cerca de US$ 5 por mês
  para 4 contas).
- CloudWatch `GetMetricData`: US$ 0,01 por 1.000 métricas (centavos por conta).
- Demais chamadas de leitura: sem custo.
