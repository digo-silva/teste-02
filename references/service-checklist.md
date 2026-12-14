# Checklist por serviço: automático × etapa 3

Conteúdo
1. Como usar · 2. Serviços principais · 3. Rede e transferência · 4. Governança e plataforma · 5. Qualquer outro serviço

## 1. Como usar

- **Automático** = regras do `analyze.py` (o `rule_id` aparece no relatório).
- **Etapa 3** = o que a IA verifica com a AWS CLI **somente leitura**, Cost Explorer e o digest. Registre em `ai/ai_findings.json`.
- A lista abaixo é o mínimo: **todo serviço com custo** no Cost Explorer precisa ser olhado (seção 5), mesmo sem linha aqui.
- Sempre que possível, ancore a economia em dado real (usage type do Cost Explorer, métrica do CloudWatch, recomendação do
  Compute Optimizer). Use a tabela de preços de referência só quando não houver nada melhor.

## 2. Serviços principais

### EC2 / EBS / AMI
| Automático | Etapa 3 |
|---|---|
| `EC2-STOPPED-LONG`, `EC2-IDLE-CPU`, `EC2-RIGHTSIZE` (CPU 14d), `EC2-PREV-GEN`, `EC2-GRAVITON`, `EC2-SCHEDULE-NONPROD`, `EC2-DETAILED-MONITORING-NONPROD`, `EBS-UNATTACHED`, `EBS-GP2-TO-GP3`, `EBS-IO1-REVIEW`, `EBS-SNAPSHOT-OLD`, `EBS-SNAPSHOT-ORPHAN`, `AMI-UNUSED-OLD`, `EIP-UNASSOCIATED`, `IPV4-PUBLIC-USAGE`, `CO-EC2`, `CO-EBS` | Memória (CloudWatch Agent) antes de recomendar downsizing; instâncias Windows/licenças (BYOL, SQL Server); **SO/AMI fora de suporte** (AL2 EOL 30/06/2026, CentOS, Ubuntu 18/20, Windows 2012/2016) via SSM Inventory se disponível; Dedicated Hosts; instâncias em `t*` com crédito unlimited estourando (`CPUSurplusCreditsCharged`); EBS superprovisionado (IOPS/throughput gp3 acima do uso) |

Nós de Kubernetes (tags `eks:cluster-name`, `kubernetes.io/cluster/*`, Karpenter) são avaliados no nível do nodegroup (EKS).

### EC2 Auto Scaling
| Automático | Etapa 3 |
|---|---|
| `ASG-SPOT-NONPROD`, `ASG-STATIC-NONPROD`, `CO-ASG` | Políticas de scaling (target tracking × step), warm pools ociosos, mistura de famílias para Spot, instance refresh com AMIs antigas |

### EKS
| Automático | Etapa 3 |
|---|---|
| `EKS-EXTENDED-SUPPORT` (US$ 0,60/h), `EKS-STANDARD-ENDING`, `EKS-NO-COMPUTE`, `EKS-CONTROL-PLANE-LOGS-NONPROD`, `EKS-NODEGROUP-AL2`, `EKS-NODEGROUP-SPOT-NONPROD`, `EKS-NODEGROUP-GRAVITON`, `EKS-NODEGROUP-SCHEDULE-NONPROD` | Versões de **add-ons** (vpc-cni, coredns, kube-proxy, ebs-csi) vs. versão do cluster; EKS Upgrade Insights (`aws eks list-insights`); Karpenter/Cluster Autoscaler e consolidação; requests/limits superdimensionados (Container Insights/Prometheus, se houver); EKS Auto Mode × nodegroups; tráfego cross-AZ entre pods (topology-aware routing); quantidade de clusters por ambiente (consolidar DEV) |

### ECS / Fargate / ECR
| Automático | Etapa 3 |
|---|---|
| `ECS-FARGATE-SPOT-NONPROD`, `ECS-FARGATE-ARM64`, `ECS-TASK-RIGHTSIZE`, `ECS-SCHEDULE-NONPROD`, `ECS-EMPTY-CLUSTER`, `ECS-CONTAINER-INSIGHTS-NONPROD`, `ECS-SERVICE-DESIRED-ZERO`, `ECR-NO-LIFECYCLE`, `CO-ECS` | Capacity providers EC2 com ASG ocioso; auto scaling dos serviços; imagens grandes (pull lento via NAT); ECR pull-through cache e replicação cross-region desnecessária; versões do ECS agent/plataforma Fargate |

### ELB (ALB/NLB/CLB/GWLB)
| Automático | Etapa 3 |
|---|---|
| `ELB-NO-TARGETS` (sem listener, sem TG, TG sem targets), `ELB-IDLE-TRAFFIC`, `TG-ORPHAN` (TG sem LB), `TG-ALL-UNHEALTHY`, `CLB-NO-INSTANCES`, `CLB-LEGACY`, `ALB-CONSOLIDATE-NONPROD` | LCUs altas por regras/headers; cross-zone no NLB gerando cross-AZ; ALB por serviço no EKS (use IngressGroup); access logs sem lifecycle no S3; WAF por ALB em vez de compartilhado |

### RDS / Aurora
| Automático | Etapa 3 |
|---|---|
| `RDS-EXTENDED-SUPPORT` (por vCPU-hora; standby Multi-AZ também paga), `RDS-STANDARD-ENDING`, `RDS-STOPPED`, `RDS-IDLE`, `RDS-RIGHTSIZE`, `RDS-MULTIAZ-NONPROD`, `RDS-PREV-GEN`, `RDS-GRAVITON`, `RDS-GP2-TO-GP3`, `RDS-BACKUP-RETENTION-NONPROD`, `RDS-PI-LONG-RETENTION-NONPROD`, `RDS-SNAPSHOT-OLD`, `RDS-SNAPSHOT-ORPHAN`, `AURORA-SERVERLESS-NONPROD`, `AURORA-IO-OPTIMIZED`, `CO-RDS`, `COMMIT-RI-RDS` | Read replicas sem leitura; storage alocado muito acima do usado (`FreeStorageSpace`); IOPS provisionados io1/io2 sem uso; RDS Proxy ocioso; licença Oracle/SQL Server (License Included × BYOL); clones/Blue-Green esquecidos; backups exportados para S3 sem lifecycle |

### DocumentDB
| Automático | Etapa 3 |
|---|---|
| `DOCDB-EXTENDED-SUPPORT` (3.6), `DOCDB-REPLICAS-NONPROD`, `RDS-IDLE`/`RDS-RIGHTSIZE` (métricas AWS/DocDB) | I/O-Optimized × Standard pelo peso de I/O na fatura; Elastic Clusters; instâncias r5 → r6g/r8g; snapshots manuais de cluster |

### ElastiCache (Redis OSS / Valkey / Memcached)
| Automático | Etapa 3 |
|---|---|
| `CACHE-EXTENDED-SUPPORT` (Redis 4/5), `CACHE-STANDARD-ENDING` (Redis 6 em 31/01/2027), `CACHE-VALKEY`, `CACHE-GRAVITON`, `CACHE-IDLE`, `CACHE-REPLICAS-NONPROD` | Serverless × node-based pelo perfil de uso; data tiering (r6gd); memória usada (`DatabaseMemoryUsagePercentage`); reservas vencendo |

### OpenSearch
| Automático | Etapa 3 |
|---|---|
| `OS-EXTENDED-SUPPORT` (desde 07/11/2026 o adicional = preço da instância para versões já estendidas), `OS-GRAVITON`, `OS-GP2-TO-GP3`, `OS-DEDICATED-MASTER-NONPROD`, `OS-MULTIAZ-NONPROD`, `OS-RIGHTSIZE`, `COMMIT-RI-OPENSEARCH` | UltraWarm/Cold para índices antigos; ISM (rollover/delete); shards excessivos; OR1/OR2/OM2; OpenSearch Serverless com OCUs mínimas ociosas; logs que poderiam ir para CloudWatch Logs Insights/S3+Athena |

### S3
| Automático | Etapa 3 |
|---|---|
| `S3-NO-TIERING` (≥100 GB Standard sem lifecycle/IT), `S3-VERSIONING-NO-EXPIRATION`, `S3-NO-MPU-ABORT`, `S3-EMPTY-BUCKET` | Storage Lens/Storage Class Analysis; custo de **requisições** (usage types `Requests-Tier1/2`) e de transição de objetos pequenos (< 128 KB); replicação (CRR/SRR) sem necessidade; buckets de logs (ALB, CloudTrail, VPC Flow Logs) sem expiração; Glacier com retrieval caro; S3 Express One Zone |

### CloudFront
| Automático | Etapa 3 |
|---|---|
| `CF-DISABLED`, `CF-IDLE`, `CF-NO-COMPRESSION`, `CF-CACHING-DISABLED`, `CF-FLAT-RATE-EVAL` | Cache hit ratio (métricas adicionais); PriceClass × audiência (público no Brasil exige `PriceClass_All`); Origin Shield; Lambda@Edge × CloudFront Functions; logs padrão × real-time logs; comparar com planos flat-rate (Free/Pro/Business/Premium) |

### SQS / SNS
| Automático | Etapa 3 |
|---|---|
| `SQS-IDLE`, `SQS-SHORT-POLLING`, `SQS-NO-DLQ`, `SNS-NO-SUBSCRIPTIONS`, `SNS-PENDING-SUBSCRIPTIONS`, `SNS-IDLE` | Mensagens > 64 KB (cada 64 KB é cobrado como uma requisição); batching (`SendMessageBatch`); FIFO desnecessária; SSE-KMS com CMK gerando custo de KMS; SNS SMS e e-mail em volume |

### Route 53
| Automático | Etapa 3 |
|---|---|
| `R53-EMPTY-ZONE`, `R53-DANGLING-ALIAS`, `R53-HEALTHCHECK-UNUSED`, `R53-RESOLVER-ENDPOINT-NONPROD` | Query logging sem filtro; zonas privadas duplicadas por conta (centralizar com RAM); health checks com intervalo rápido/HTTPS sem necessidade; DNS Firewall |

### API Gateway
| Automático | Etapa 3 |
|---|---|
| `APIGW-IDLE`, `APIGW-CACHE-NONPROD`, `APIGW-FULL-REQUEST-LOGGING`, `APIGW-REST-TO-HTTP` | Confirmar se a API usa recursos exclusivos de REST (usage plans/API keys, cache, validação, WAF) antes de sugerir HTTP API; stages abandonados; custom domains órfãos; VPC links |

### ACM / Private CA
| Automático | Etapa 3 |
|---|---|
| `ACM-EXPIRED-IN-USE` (CRITICAL), `ACM-EXPIRED`, `ACM-EXPIRING-NO-RENEWAL`, `ACM-UNUSED`, `ACM-PENDING-FAILED`, `ACM-PCA-REVIEW` (US$ 400/mês por CA) | Certificados públicos exportáveis (cobrados); CAs privadas duplicadas entre contas (centralizar via RAM); modo short-lived |

### Lambda
| Automático | Etapa 3 |
|---|---|
| `LAMBDA-DEPRECATED-RUNTIME`, `LAMBDA-RUNTIME-ENDING`, `LAMBDA-ARM64`, `LAMBDA-UNUSED`, `LAMBDA-PROVISIONED-CONCURRENCY-NONPROD`, `CO-LAMBDA` | Memória × duração (Power Tuning); timeouts longos com retries; funções invocadas em loop (anomalia); log level DEBUG em produção; SnapStart (Java); versões antigas acumulando storage |

### IAM e segurança (higiene com impacto de custo)
| Automático | Etapa 3 |
|---|---|
| `IAM-ROLES-UNUSED`, `IAM-OLD-ACCESS-KEYS`, `IAM-POLICIES-UNATTACHED`, `ACCESS-ANALYZER-UNUSED-COST`, `SG-UNUSED`, `SG-OPEN-WORLD` | Roles cross-account de esteiras antigas (conta Tools); IAM Identity Center × usuários IAM. Para segurança completa, recomende a skill **aws-security-audit** |

### DynamoDB / EFS / Kinesis / MSK / analytics / ML
| Automático | Etapa 3 |
|---|---|
| `DDB-IDLE-PROVISIONED`, `DDB-LOW-UTILIZATION`, `DDB-STANDARD-IA`, `DDB-PITR-NONPROD`, `EFS-NO-MOUNT-TARGETS`, `EFS-NO-LIFECYCLE`, `EFS-PROVISIONED-THROUGHPUT`, `MSK-NONPROD-SIZE`, `SAGEMAKER-NOTEBOOK-RUNNING`, `SAGEMAKER-ENDPOINT-NONPROD`, `REDSHIFT-NONPROD-RUNNING`, `EMR-LONG-RUNNING-NONPROD` | DynamoDB GSIs não usados e reservas de capacidade; Kinesis on-demand × provisionado e retenção estendida; MSK com storage provisionado; Glue (Flex, auto scaling, crawlers frequentes); Athena (bytes escaneados, workgroups sem limite); Redshift (RA3, pause/resume, Serverless); Bedrock (provisioned throughput ocioso, modelo × tarefa) |

### CI/CD e conta Tools
| Automático | Etapa 3 |
|---|---|
| `CODEPIPELINE-STALE`, `CODEBUILD-LARGE-COMPUTE`, `CODECOMMIT-REPOS`, `TOOLS-ACCOUNT-DECOMMISSION` | Roles cross-account usadas pelas outras contas (CloudTrail `AssumeRole`), buckets de artefatos, CodeArtifact, chaves KMS de artefatos; plano de congelamento e fechamento (ver `account-context.md`) |

## 3. Rede e transferência de dados

| Automático | Etapa 3 |
|---|---|
| `NAT-IDLE`, `NAT-PER-AZ-NONPROD`, `VPC-NO-GATEWAY-ENDPOINT`, `VPCE-INTERFACE-MULTI-AZ-NONPROD`, `VPN-ALL-TUNNELS-DOWN`, `CLIENT-VPN-ASSOC-NONPROD`, `DT-NAT-PROCESSING`, `DT-CROSS-AZ`, `DT-INTERNET-EGRESS`, `DT-INTER-REGION`, `DT-PUBLIC-IPV4` | Maiores destinos do NAT (VPC Flow Logs, se existirem); ECR/Docker Hub via NAT (pull-through cache, endpoints); Transit Gateway: attachments ociosos e data processing; PrivateLink × peering; tráfego entre regiões de replicação/backup; IPv4 público (Public IP Insights) |

## 4. Governança, custos e plataforma

| Automático | Etapa 3 |
|---|---|
| `CE-NOT-AVAILABLE`, `GOV-NO-BUDGET`, `GOV-NO-ANOMALY-MONITOR`, `GOV-NO-COST-ALLOCATION-TAGS`, `GOV-UNTAGGED-SPEND`, `COST-MOM-SPIKE`, `CE-ANOMALY`, `CE-EXTENDED-SUPPORT-CHARGES`, `COMPUTE-OPTIMIZER-NOT-ACTIVE`, `COMMIT-SP`, `COMMIT-RI-*`, `COMMIT-EXPIRING`, `COMMIT-SP-UNDERUTILIZED`, `COMMIT-RI-UNDERUTILIZED`, `CLOUDTRAIL-DUPLICATE-MGMT`, `CLOUDTRAIL-S3-DATA-EVENTS-ALL`, `CONFIG-CONTINUOUS-NONPROD`, `WAF-ACL-UNASSOCIATED`, `SHIELD-ADVANCED-ACTIVE`, `LOGS-NO-RETENTION`, `LOGS-LONG-RETENTION-NONPROD`, `LOGS-INGESTION-HIGH`, `CW-ALARMS-INSUFFICIENT-DATA`, `CW-DASHBOARDS`, `KMS-DISABLED-KEYS`, `SECRETS-UNUSED`, `REGION-UNEXPECTED-RESOURCES` | GuardDuty/Security Hub/Inspector/Macie: planos de proteção em DEV (ajuste pelo IaC da conta, mantendo a detecção base); Config: tipos ruidosos; CloudWatch: métricas customizadas de alta cardinalidade, Logs Infrequent Access, Contributor Insights, Synthetics; Systems Manager (Advanced parameters, OpsCenter); Backup (cópias cross-region, cold storage); AWS Support plan; Marketplace |

## 5. Qualquer outro serviço (método obrigatório na etapa 3)

Para **cada** serviço em "Serviços com custo e SEM regra dedicada" do digest (e para qualquer serviço do inventário sem regra):

1. **Quanto e onde:** no digest (ou `costs.json`), pegue o gasto do último mês e os usage types do serviço. Identifique a
   dimensão que domina (horas, GB armazenados, requisições, dados processados, capacidade provisionada).
2. **O que existe:** liste os recursos com a AWS CLI somente leitura (`aws <svc> list-*/describe-*` em cada região com custo).
3. **Aplique as mesmas perguntas de sempre:**
   - Ocioso/órfão? (sem tráfego, sem dono, sem uso há 30-90 dias, região inesperada)
   - Superdimensionado? (capacidade provisionada × consumida)
   - Modelo de preço certo? (on-demand × provisionado × serverless × compromisso × Spot/Flex)
   - Ligado 24x7 fora de produção? (agendamento, auto-stop)
   - Retenção/ciclo de vida? (logs, versões, backups, snapshots)
   - Versão fora de suporte ou com Extended Support?
   - Dados atravessando AZ/região/internet sem necessidade?
   - Existe alternativa gerenciada mais barata ou recurso equivalente em outra conta (consolidar)?
4. **Registre** em `ai_findings.json` com `evidence` (números do Cost Explorer/CLI), `monthly_savings` conservador,
   `confidence` honesta e `execution_path` coerente com o ambiente.
5. Se não achar nada, registre a conclusão no `executive_summary.md` (ex.: "Glue: gasto compatível com o uso, sem ação").

## Capacidade de containers (v3)

| Verificação | Automático | Fonte |
|---|---|---|
| Cluster EKS maior que o necessário (folga acima de 40%) | sim, com Container Insights | `node_cpu_reserved_capacity`, `node_memory_reserved_capacity`, uso dos nós |
| Requests de CPU acima de duas vezes o uso | sim, com Container Insights | mesmas métricas, por namespace (`pod_*`) |
| Container Insights desligado | sim | `cloudwatch:ListMetrics` no namespace ContainerInsights |
| Sem Cluster Autoscaler, Karpenter ou Auto Mode | sim | tags dos ASGs e das instâncias, `computeConfig` do cluster |
| Autoscaler sem atividade em 14 dias | sim, aproximado | `autoscaling:DescribeScalingActivities` |
| Nodegroup com mínimo igual ao desejado | sim | `scalingConfig` do nodegroup |
| PodDisruptionBudget que trava a redução | não (etapa 3, com leitura no cluster) | `kubectl get pdb -A` |
| Custo escondido do cluster | sim | Extended Support, LBs com `elbv2.k8s.aws/cluster`, volumes de PVC soltos, logs do control plane |
| CPU e memória dos serviços ECS | sim | `AWS/ECS` CPUUtilization e MemoryUtilization (média e máxima) |
| Storage do RDS muito acima do uso | sim | `FreeStorageSpace` mínimo; redução por Blue/Green |
| Volume anexado sem leitura nem escrita | sim | `VolumeReadOps` e `VolumeWriteOps` |
