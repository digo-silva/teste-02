# Ciclo de vida, EOL e Extended Support

Calendários mudam. **Prefira sempre a API** (a coleta já usa as que existem) e revalide na documentação oficial
durante a etapa 3. A tabela da seção 3 é referência de dez/2026 e serve de fallback.

## 1. Onde a informação vem da própria AWS

| Serviço | Fonte programática | Observação |
|---|---|---|
| EKS | `aws eks describe-cluster-versions` (status `STANDARD_SUPPORT`/`EXTENDED_SUPPORT`, fim do padrão e do estendido); `describe-cluster` → `upgradePolicy.supportType` | suporte padrão de 14 meses + 12 de estendido; estendido custa US$ 0,60/h por cluster (padrão US$ 0,10/h). No fim do estendido o upgrade é automático |
| RDS / Aurora (MySQL, PostgreSQL, MariaDB) | `aws rds describe-db-major-engine-versions` → `SupportedEngineLifecycles` (`open-source-rds-standard-support` / `open-source-rds-extended-support`) | Extended Support por vCPU-hora (us-east-1: US$ 0,10 nos anos 1-2 e US$ 0,20 no ano 3); cobra também o standby Multi-AZ. `EngineLifecycleSupport=open-source-rds-extended-support-disabled` impede a inscrição em criações/restores |
| ElastiCache | `describe-cache-engine-versions` + documentação de Extended Support | Redis OSS 4/5: padrão terminou 31/01/2026, estendido até 31/01/2029 (preço sobe por ano). Redis OSS 6: fim do padrão 31/01/2027 |
| DocumentDB | documentação "engine version support dates" | 3.6: padrão terminou 30/03/2026; prêmio de Extended Support cobrado desde 01/07/2026; estendido até 30/03/2029. 4.0/5.0/8.0 sem data anunciada |
| OpenSearch | `aws opensearch list-versions`, `get-compatible-versions` + documentação | ES ≤6.7, ES 7.1-7.8, OS 1.0-1.2 e 2.3-2.9: padrão terminou 07/11/2025. Extended a US$ 0,0065 por Normalized Instance Hour; **desde 07/11/2026 o adicional dessas versões passou a ser igual ao preço da instância** (exceto ES 5.6). ES 6.8/7.9/7.10, OS 1.3 e 2.11-2.19 tiveram datas anunciadas em ago/2026 |
| Lambda | `list-functions` → `Runtime`; documentação "Lambda runtimes" e eventos do AWS Health | após a depreciação não há patches; depois bloqueiam criação e, mais tarde, atualização |
| MSK | `aws kafka list-kafka-versions` (status `ACTIVE`/`DEPRECATED`) | versões depreciadas deixam de receber correções |
| EC2 (SO) | SSM Inventory (`ssm list-inventory-entries`), AMI name/description | Amazon Linux 2: fim em 30/06/2026; AMIs EKS AL2 sem suporte desde 26/11/2025 e inexistentes para Kubernetes 1.33+ |
| Qualquer serviço | AWS Health `describe-events` (`scheduledChange`/`accountNotification`, ex.: `AWS_EKS_PLANNED_LIFECYCLE_EVENT`, `AWS_RDS_PLANNED_LIFECYCLE_EVENT`, `AWS_LAMBDA_RUNTIME_DEPRECATION`) | exige Business/Enterprise Support para a API |
| Fatura | Cost Explorer, usage types contendo `ExtendedSupport` (ex.: `AmazonEKS-Hours:extendedSupport`, `ExtendedSupport:Yr1-Yr2:PostgreSQL13`) | `analyze.py` cruza esse valor real com os achados (`CE-EXTENDED-SUPPORT-CHARGES`) |

## 2. Como registrar na etapa 3 (`ai_versions.json`)

- Uma entrada por recurso (ou cluster) cuja versão você revalidou, com `sources` (URLs oficiais).
- `status`: `STANDARD`, `ENDING_SOON` (< 120 dias), `EXTENDED` (pagando), `DEPRECATED`, `UNSUPPORTED`, `ANNOUNCED`, `UNKNOWN`.
- `target`: versão alvo recomendada (a mais recente suportada que a aplicação aguenta; para EKS, uma minor por vez).
- Se a data mudou em relação à tabela, corrija e explique em `notes`.
- Para CVEs, use a skill **aws-security-audit** (esta skill olha custo e suporte).

## 3. Referência (dez/2026, confirmar antes de usar)

| Componente | Fim do padrão | Fim do estendido | Fonte |
|---|---|---|---|
| EKS 1.30 / 1.31 / 1.32 / 1.33 / 1.34 | 23/07/2025 · 26/11/2025 · 23/03/2026 · ~29/07/2026 · ~02/12/2026 | +12 meses | docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html |
| RDS MySQL 5.7 / 8.0 | 29/02/2024 · 31/07/2026 | API | docs RDS "Supported MySQL major versions" |
| RDS PostgreSQL 11 / 12 / 13 / 14 | 29/02/2024 · 28/02/2025 · 28/02/2026 · 28/02/2027 | PG11: 31/03/2027; demais via API | docs "Release calendar for Amazon RDS for PostgreSQL" |
| Aurora MySQL 2 (5.7) | 31/10/2024 | API | docs Aurora "Amazon Aurora major versions" |
| ElastiCache Redis OSS 4/5 · 6 | 31/01/2026 · 31/01/2027 | 31/01/2029 · — | docs ElastiCache "Versions with Extended Support" |
| DocumentDB 3.6 | 30/03/2026 | 30/03/2029 | docs DocumentDB "engine version support dates" |
| OpenSearch/ES (ver seção 1) | 07/11/2025 | varia | docs OpenSearch "Standard and extended support" |
| Lambda nodejs18.x · nodejs20.x · nodejs22.x | depreciação 01/09/2025 · 30/04/2026 · 30/04/2027 | — | docs.aws.amazon.com/lambda/latest/dg/lambda-runtimes.html |
| Lambda python3.9 · 3.10 · 3.11 | 15/12/2025 · 31/10/2026 · ~30/06/2027 | — | idem |
| Lambda ruby3.2 · provided.al2 · dotnet8 | 31/03/2026 · 31/07/2026 · 10/11/2026 | — | idem |
| Amazon Linux 2 | 30/06/2026 | — | aws.amazon.com/amazon-linux-2/faqs |
