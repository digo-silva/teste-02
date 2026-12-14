# O que a skill cobre: regras pedidas pela equipe

Classificação dos 53 itens levantados pela equipe. "Já faz" e "Entra no scan" rodam em toda coleta. "Entra com ajuste" depende
de uma configuração fora da skill (indicada na coluna Pré-requisito). "Não tem como" não cabe numa coleta somente leitura por
conta. Use esta tabela para responder "a skill verifica X?".

## Ajustes que destravam itens

| Ajuste | O que destrava | Quem faz |
|---|---|---|
| Histórico entre coletas (`docs/LEDGER.md`) | meta de tags, economia obtida, novas oportunidades, previsto contra realizado, economia acumulada | a skill, num repositório git da equipe |
| `config/politica-tags.json` | tags obrigatórias, meta, % tagueado contra a política | a equipe preenche uma vez |
| Tags de alocação ativadas (squad, centro-custo, aplicacao) e Cost Categories | custo por aplicação, squad e centro de custo; % custo alocado | conta pagadora |
| Container Insights nos clusters | requests contra uso, cluster maior que o necessário, memória dos nós | IaC de cada cluster |
| Split Cost Allocation Data para EKS | custo por namespace e workload pela própria AWS | conta de gerenciamento |

## Visibilidade e tags

| Item | Classificação | Como fica |
|---|---|---|
| Custo por conta, serviço e região | Já faz | Resumo, Custos |
| Tags definidas pela empresa | Entra com ajuste | `politica-tags.json`; com tag policy na organização, a coleta lê a política efetiva (`organizations:DescribeEffectivePolicy`) |
| Meta de tagueamento | Entra com ajuste | meta no mesmo arquivo; página Tags com curva por coleta (histórico) |
| Quem cria recurso sem tag | Entra com ajuste | `aws:createdBy` ativada na conta pagadora; vale para recursos criados depois |
| Conformidade de tags da organização inteira | Não tem como | `tag:GetComplianceSummary` só roda na conta de gerenciamento, em us-east-1; a skill mede conta a conta |

## Alocação

| Item | Classificação | Como fica |
|---|---|---|
| Custo por aplicação, squad e centro de custo | Entra com ajuste | Cost Explorer por tag ou Cost Category; linha "sem tag" sempre à vista |
| Rateio do compartilhado (EKS, NAT, logs) | Entra no scan | `compartilhado` na política; proporcional ao custo direto |
| Showback | Entra no scan | página Alocação e CSV |
| Chargeback | Não tem como | o lançamento é do sistema financeiro; o CSV alimenta |

## EKS

| Item | Classificação | Como fica |
|---|---|---|
| Requests contra uso real | Entra com ajuste | Container Insights (`pod_cpu_reserved_capacity` contra `pod_cpu_utilization` por namespace) |
| Cluster maior que o necessário | Entra com ajuste | folga acima de 40% vira `EKS-CLUSTER-OVERSIZED` com os nós que sobram |
| Nós subutilizados e ociosos | Entra no scan | CPU das instâncias; memória pede Container Insights |
| Custo escondido | Entra no scan | Extended Support, load balancers criados por Service, volumes de PVC soltos, logs do control plane |
| Cluster Autoscaler ou Karpenter habilitado | Entra no scan | tags dos ASGs, `karpenter.sh/*` nas instâncias, EKS Auto Mode |
| Autoscaler funcionando | Entra no scan | atividades de escala de 14 dias; resultado aproximado |
| Consegue reduzir nós | Entra no scan | mínimo igual ao desejado; PodDisruptionBudget só com leitura no cluster |
| Custo por namespace e workload | Entra com ajuste | Split Cost Allocation Data; sem ele, pedido de CPU vezes o custo dos nós |

## Otimizações de resultado rápido

| Item | Classificação | Como fica |
|---|---|---|
| EC2 superdimensionadas, ociosas, geração antiga (m4, r4, c4, t2) | Já faz | EC2-RIGHTSIZE, EC2-IDLE-CPU, EC2-STOPPED-LONG, EC2-PREV-GEN |
| m5 como geração antiga | Não faz sentido como está | a AWS trata m5 como geração atual; entra como Modernização para Graviton |
| Compute Savings Plans | Já faz | COMMIT-SP com base estável e data de início |
| EC2 Instance Savings Plans | Entra no scan | comparação no item de compra: desconto maior, preso à família e à região |
| RDS com storage excessivo | Entra no scan | RDS-STORAGE-OVERALLOCATED, redução por Blue/Green |
| RDS superdimensionado ou pouco usado | Já faz | RDS-RIGHTSIZE, RDS-IDLE |
| EBS órfão ou sem uso | Já faz | EBS-UNATTACHED e EBS-INUSE-NO-IO |
| Snapshots antigos, S3 lifecycle, Glacier, Intelligent-Tiering | Já faz | regras EBS-SNAPSHOT-* e S3-* |
| Objetos antigos no S3 | Não tem como | idade de objeto exige listar objetos; use Storage Lens e Storage Class Analysis |

## Governança e rituais

| Item | Classificação | Como fica |
|---|---|---|
| Criar orçamento | Não tem como | a skill só lê; aponta a falta e entrega o Terraform |
| Alertas do Budgets, anomalias, desvios de orçamento | Já faz | Budgets e Cost Anomaly Detection |
| Rodar o processo semanal e mensal | Não tem como | a reunião é da equipe; a skill entrega a pauta em Semana e Fechamento do mês |
| Top 10 recursos mais caros | Entra com ajuste | dados por recurso no Cost Explorer (14 dias); sem eles, estimativa |
| Fechamento financeiro, forecast do trimestre | Entra no scan | Cost Explorer; prévia, sem impostos e créditos |
| Economia obtida, novas oportunidades | Entra com ajuste | histórico |

## Indicadores

| Indicador | Classificação |
|---|---|
| Custo total, custo por conta, órfãos, cobertura de Savings Plans | Já faz |
| Custo por aplicação e squad, % custo alocado | Entra com ajuste (tags de alocação) |
| Previsto contra realizado, economia acumulada | Entra com ajuste (histórico) |
| CPU e memória do ECS, % de recursos tagueados | Entra no scan |
| CPU e memória do EKS e uso dos nós, custo por namespace | Entra com ajuste (Container Insights, Split Cost Allocation Data) |
