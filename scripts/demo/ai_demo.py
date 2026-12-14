"""
ai_demo.py - SIMULA a etapa 3 (análise aprofundada) para a demo: escreve os arquivos de ai/ no formato fixo.
Numa execução real, quem escreve estes arquivos é o modelo, seguindo references/ai-output-schemas.md.
Regras de texto (as mesmas da execução real): técnico, específico (recurso, número, data, comando),
sem citar "time global" (a própria célula executa via IaC/Pipeline, GMUD ou Manual) e sem rótulos "IA".
"""
import json
import os


def _by_rule(findings, rule):
    return [f for f in findings if f["rule_id"] == rule]


def _first(findings, rule):
    x = _by_rule(findings, rule)
    return x[0]["id"] if x else None


def _f(fid, title, svc, cat, sev, region, resources, savings, desc, analysis, rec, evidence, effort="MEDIUM", risk="LOW", path="iac",
       horizon="d30_60", conf="MEDIUM", waf=(), finops=(), docs=(), steps=(), impl=(), cost=None):
    return {"id": fid, "rule_id": fid.rsplit("-", 1)[0], "title": title, "description": desc, "analysis": analysis, "service": svc,
            "category": cat, "severity": sev, "region": region, "resources": resources, "monthly_cost": cost, "monthly_savings": savings,
            "confidence": conf, "effort": effort, "change_risk": risk, "execution_path": path, "horizon": horizon,
            "recommendation": rec, "steps": list(steps), "implementation": list(impl), "evidence": evidence, "source": "ai",
            "refs": {"waf": list(waf), "finops": list(finops), "docs": list(docs)}}


def write(run_dir, alias, findings):
    ai = os.path.join(run_dir, "ai")
    os.makedirs(ai, exist_ok=True)
    fn = {"pagamentos-dev": dev, "pagamentos-hml": hml, "pagamentos-prd": prd, "pagamentos-tools": tools}[alias]
    files = fn(findings)
    for name, content in files.items():
        with open(os.path.join(ai, name), "w", encoding="utf-8") as fh:
            if name.endswith(".md"):
                fh.write(content)
            else:
                json.dump(content, fh, ensure_ascii=False, indent=1)


def _ann(findings, items):
    out = {}
    for rule, data in items:
        fid = _first(findings, rule)
        if fid:
            out[fid] = data
    return out


def _wa(notes, other):
    return {"cost": [{"id": k, "status": v[0], "notes": v[1], "findings": []} for k, v in notes.items()], "other_pillars": other}


def dev(F):
    return {
        "ai_findings.json": [
            _f("AI-GUARDDUTY-PROTECTION-PLANS-001", "Reduzir os planos de proteção do GuardDuty em DEV (EKS Runtime e S3 Protection)", "GuardDuty",
               "governance", "MEDIUM", "sa-east-1", [{"id": "detector sa-east-1", "detail": "EKS Runtime, S3, RDS, Malware Protection, Lambda"}], 64.0,
               "Todos os planos de proteção do GuardDuty estão ligados numa conta de desenvolvimento.",
               "O GuardDuty custa US$ 160/mês nesta conta. Os usage types EKSRuntimeMonitoring (agente nos 6 nós do dev-eks) e S3 data events "
               "(buckets dev-artefatos e dev-uploads, que recebem milhões de PUT de testes automatizados) somam ~40% do total. A detecção base "
               "(CloudTrail, VPC Flow Logs, DNS) custa pouco e deve ficar.",
               "Desligar EKS Runtime Monitoring e S3 Protection no detector de DEV mantendo a detecção base e Malware Protection; aplicar via "
               "Terraform (aws_guardduty_detector_feature) para não voltar no próximo apply. Economia estimada de US$ 64/mês.",
               "Cost Explorer: Amazon GuardDuty US$ 160/mês; usage types EKS Runtime e S3 data events ~40% do total.", path="iac",
               effort="LOW", horizon="quick_win", waf=["COST02-BP05"], finops=["Governance, Policy & Risk"],
               impl=['resource "aws_guardduty_detector_feature" "eks_runtime" {\n  detector_id = aws_guardduty_detector.this.id\n  name        = "RUNTIME_MONITORING"\n  status      = "DISABLED"\n}\n\nresource "aws_guardduty_detector_feature" "s3" {\n  detector_id = aws_guardduty_detector.this.id\n  name        = "S3_DATA_EVENTS"\n  status      = "DISABLED"\n}']),
            _f("AI-GLUE-FLEX-001", "Mover dev-etl-conciliacao e dev-etl-relatorios para a classe Flex do Glue", "Glue", "pricing_model", "LOW", "sa-east-1",
               [{"id": "dev-etl-conciliacao", "detail": "G.2X, 10 workers"}, {"id": "dev-etl-relatorios", "detail": "G.1X, 5 workers"}], 49.0,
               "Jobs de ETL de teste sem SLA usam a classe padrão de execução.",
               "Os dois jobs rodam às 02h, levam 18 e 9 minutos e não têm SLA de horário. A classe Flex usa capacidade ociosa da AWS e custa "
               "~34% menos por DPU-hora; o atraso de início (minutos) não afeta DEV.",
               "Definir execution_class = FLEX nos dois jobs e habilitar auto scaling de workers (máximo atual).",
               "Cost Explorer: AWS Glue US$ 140/mês; jobs rodam à noite, sem SLA de horário.", effort="LOW", horizon="quick_win",
               waf=["COST07-BP01"], finops=["Rate Optimization"], docs=["https://docs.aws.amazon.com/glue/latest/dg/add-job.html"],
               impl=['resource "aws_glue_job" "etl_conciliacao" {\n  # ...\n  execution_class = "FLEX"\n  worker_type     = "G.2X"\n  number_of_workers = 10\n  default_arguments = { "--enable-auto-scaling" = "true" }\n}']),
            _f("AI-ATHENA-NO-PARTITION-001", "Limitar bytes por consulta no Athena e particionar o data lake de DEV", "Athena", "architecture", "LOW", "sa-east-1",
               [{"id": "workgroup primary", "detail": "sem limite de bytes por consulta"}], 30.0,
               "O workgroup padrão não tem limite de dados por consulta e as tabelas do data lake de DEV não são particionadas.",
               "As consultas de teste varrem a tabela transacoes_raw inteira (CSV, ~1,2 TB) porque não há partição por data; a US$ 5/TB, cada "
               "consulta custa ~US$ 6. O workgroup primary não tem BytesScannedCutoffPerQuery.",
               "Criar workgroup dev-analytics com limite de 100 GB por consulta, particionar transacoes_raw por dt e converter para Parquet (CTAS).",
               "Cost Explorer: Amazon Athena US$ 65/mês para uma conta de desenvolvimento.", horizon="d30_60",
               waf=["COST06-BP02", "COST08-BP02"], finops=["Usage Optimization"],
               impl=['resource "aws_athena_workgroup" "dev_analytics" {\n  name = "dev-analytics"\n  configuration {\n    bytes_scanned_cutoff_per_query = 107374182400\n    enforce_workgroup_configuration = true\n  }\n}']),
        ],
        "ai_annotations.json": _ann(F, [
            ("ACM-EXPIRED-IN-USE", {"priority": 1, "analysis": "O certificado importado de parceiros-dev expirou e continua no listener 443 do ALB dev-alb-svc0; os testes de parceiros falham no handshake TLS. Já existe um wildcard *.dev emitido pelo ACM com validação DNS.",
                                    "recommendation": "Trocar o certificado do listener 443 de dev-alb-svc0 pelo wildcard *.dev do ACM e excluir o importado.",
                                    "implementation": ["aws elbv2 modify-listener --listener-arn <listener-443> --certificates CertificateArn=<arn-wildcard-dev>"]}),
            ("OS-EXTENDED-SUPPORT", {"priority": 2, "analysis": "Desde 07/11/2026 o adicional de Extended Support do Elasticsearch 7.4 é igual ao preço das instâncias, dobrando o custo do dev-logs. O domínio só recebe logs de aplicação de DEV com 7 dias de retenção, que o CloudWatch Logs Insights atende."}),
            ("SG-OPEN-WORLD", {"severity": "HIGH", "analysis": "SSH (22) e RDP (3389) abertos para 0.0.0.0/0 em DEV, com o bastion dev-bastion de IP público. Sobe para Alta por risco: substituir por Session Manager e remover as regras de entrada."}),
            ("EKS-EXTENDED-SUPPORT", {"priority": 3, "analysis": "Cluster 1.32 com nodegroup em AL2: não há AMI EKS AL2 para 1.33+, então a troca do nodegroup para AL2023 precisa vir antes do primeiro salto. Fazer as duas mudanças no mesmo ciclo."}),
            ("REGION-UNEXPECTED-RESOURCES", {"priority": 4, "analysis": "us-east-2 tem 2 EC2, 1 NAT e 1 RDS criados para um teste de latência em 2025, sem tags de dono e sem tráfego nos últimos 30 dias.",
                                             "recommendation": "Tirar snapshot final do RDS teste-eua-mysql, excluir RDS, EC2, NAT e EIP em us-east-2 e aplicar SCP/política de região no Terraform da conta."}),
        ]),
        "ai_versions.json": [
            {"service": "EKS", "resource": "dev-eks", "current": "1.32", "status": "EXTENDED", "end_standard": "2026-03-23", "end_extended": "2027-03-23",
             "target": "1.35", "notes": "Datas confirmadas via describe-cluster-versions e calendário da AWS.",
             "sources": ["https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html"]},
            {"service": "ElastiCache", "resource": "dev-redis", "current": "6.2.6", "status": "ENDING_SOON", "end_standard": "2027-01-31",
             "target": "Valkey 8", "notes": "Redis OSS 6 entra em Extended Support pago em 01/02/2027.",
             "sources": ["https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/extended-support-versions.html"]},
            {"service": "DocumentDB", "resource": "dev-docdb", "current": "3.6", "status": "EXTENDED", "end_standard": "2026-03-30", "end_extended": "2029-03-30",
             "target": "5.0", "notes": "Datas confirmadas na página de suporte de versões do DocumentDB.",
             "sources": ["https://docs.aws.amazon.com/documentdb/latest/developerguide/docdb-version-support-dates.html"]},
        ],
        "well_architected.json": _wa({
            "COST01": ("NOT_MEETS", "Sem budget e sem monitor de anomalias na conta; o pico de 45% em CloudWatch passou despercebido."),
            "COST02": ("PARTIAL", "Conta separada por ambiente (bom), mas recursos manuais sem TTL e regiões fora do padrão."),
            "COST03": ("NOT_MEETS", "58% do gasto sem a tag centro-custo."),
            "COST04": ("NOT_MEETS", "Muitos recursos órfãos (volumes, snapshots, LBs, DNS, filas) e nenhum processo de limpeza periódico."),
            "COST09": ("NOT_MEETS", "Nada desliga fora do horário (EC2, ECS, EKS, RDS, SageMaker)."),
            "COST11": ("PARTIAL", "Parte dos recursos via Terraform; criação manual em DEV ainda é comum."),
        }, [
            {"pillar": "Segurança", "status": "NOT_MEETS", "notes": "SGs com SSH/RDP abertos, certificado expirado em uso, chaves de acesso antigas. Rodar a skill aws-security-audit."},
            {"pillar": "Confiabilidade", "status": "PARTIAL", "notes": "Reduzir NAT para 1 e remover Multi-AZ em DEV é aceitável: o ambiente não tem SLA."},
            {"pillar": "Sustentabilidade", "status": "PARTIAL", "notes": "Agendamento e Graviton reduzem consumo de energia, além do custo."},
        ]),
        "finops_maturity.json": {"phase": "INFORM", "capabilities": [
            {"capability": "Forecasting", "maturity": "CRAWL", "notes": "Sem previsão por ambiente."},
            {"capability": "Unit Economics", "maturity": "CRAWL", "notes": "Não há custo por transação PIX/boleto."},
            {"capability": "FinOps Education & Enablement", "maturity": "CRAWL", "notes": "Desenvolvedores criam recursos sem ver o custo."},
        ]},
        "executive_summary.md": "\n".join([
            "**Situação:** a conta de desenvolvimento gasta cerca de US$ 16,5 mil/mês e concentra o maior desperdício do parque: recursos ligados 24x7, versões em Extended Support pago e muitos itens órfãos.",
            "",
            "**Principais pontos**",
            "1. Extended Support pago em 5 componentes (EKS 1.32, PostgreSQL 13, MySQL 5.7, DocumentDB 3.6, Elasticsearch 7.4): cerca de US$ 2,8 mil/mês.",
            "2. Nada é desligado fora do horário: EC2, ECS, EKS e RDS de DEV podem seguir agenda 08h-20h em dias úteis (EventBridge Scheduler e ações agendadas de ASG).",
            "3. Limpeza: volumes soltos, snapshots antigos ou órfãos, ALBs sem backend, EIPs livres, zonas DNS vazias e recursos esquecidos em us-east-2.",
            "4. Governança: sem budget, sem detecção de anomalias e 58% do gasto sem tag.",
            "5. Risco imediato: certificado expirado em uso no ALB de testes de parceiros.",
            "",
            "**Próximos passos:** em 7 dias, trocar o certificado e remover os órfãos; em 30 dias, aplicar agendamento e Spot; em 60-90 dias, fazer os upgrades de versão (EKS + AMI AL2023, PostgreSQL 16, DocumentDB 5.0).",
        ]),
    }


def hml(F):
    return {
        "ai_annotations.json": _ann(F, [
            ("RDS-STANDARD-ENDING", {"priority": 1, "analysis": "PostgreSQL 14 entra em Extended Support em 28/02/2027. Fazer o upgrade em HML primeiro serve de ensaio cronometrado para a GMUD de produção (mesma versão, mesmo parameter group)."}),
            ("TG-ALL-UNHEALTHY", {"priority": 2, "analysis": "Ambiente de teste de carga de 2025 abandonado: o target group só tem a EC2 m5.2xlarge hml-loadtest, unhealthy há meses.",
                                  "recommendation": "Excluir o ALB, o target group e a EC2 hml-loadtest (com snapshot final do volume raiz)."}),
        ]),
        "well_architected.json": _wa({
            "COST01": ("PARTIAL", "Budget e monitor de anomalias existem; falta revisão mensal com os donos das jornadas."),
            "COST07": ("NOT_MEETS", "Nenhum uso de Spot em nodegroups ou Fargate de HML."),
            "COST09": ("NOT_MEETS", "HML ligado 24x7, embora só seja usado em horário comercial."),
        }, [{"pillar": "Confiabilidade", "status": "PARTIAL", "notes": "Multi-AZ em HML só faz sentido nas janelas de teste de resiliência: ligar sob demanda."}]),
        "finops_maturity.json": {"phase": "OPTIMIZE", "capabilities": [{"capability": "Forecasting", "maturity": "WALK", "notes": "Budget com previsão ativa."}]},
        "executive_summary.md": "**HML** custa cerca de US$ 9,4 mil/mês. Os maiores ganhos são Spot nos nodegroups e no Fargate, agendamento fora do horário e o upgrade do PostgreSQL 14 antes de 28/02/2027, que também serve de ensaio para produção.",
    }


def prd(F):
    sp = _first(F, "COMMIT-SP")
    ann = _ann(F, [
        ("RDS-STANDARD-ENDING", {"priority": 1, "analysis": "prd-postgres-main (db.r5.2xlarge Multi-AZ, 16 vCPU contando o standby) entra em Extended Support em 28/02/2027: cerca de US$ 1,9 mil/mês a mais. A GMUD com Blue/Green precisa estar aprovada até janeiro; o ensaio em HML dá o tempo real de switchover."}),
        ("EKS-EXTENDED-SUPPORT", {"priority": 2, "analysis": "Upgrade 1.33 → 1.34 → 1.35 em duas janelas de GMUD; o nodegroup ng-core em AL2 precisa ir para AL2023 antes (não há AMI AL2 para 1.33+). Depois do upgrade, definir upgrade_policy STANDARD para não voltar a cair em Extended Support."}),
        ("ACM-EXPIRING-NO-RENEWAL", {"priority": 3, "severity": "CRITICAL", "analysis": "O certificado importado do domínio de parceiros expira em 21 dias e não renova sozinho: risco de indisponibilidade da integração com adquirentes.",
                                     "recommendation": "Emitir certificado no ACM com validação DNS (registro CNAME na zona pública) e trocar no listener 443 por GMUD; a partir daí a renovação é automática."}),
        ("SQS-NO-DLQ", {"false_positive": True, "note": "As filas usam DLQ configurada no EventBridge Pipes (fora do redrive da fila); conferido em describe-pipe."}),
    ])
    if sp:
        ann[sp] = {"priority": 5, "monthly_savings": 2065.0,
                   "analysis": "Os 12 nós m5.2xlarge do nodegroup prd-eks/ng-core estão ligados sem interrupção há 117+ dias e as 3 c5.xlarge avulsas há 309+ dias, todas on-demand. Como a migração do ng-core para m7g (Graviton) está recomendada, um EC2 Instance SP de m5 ficaria preso à família antiga; o Compute SP acompanha a troca.",
                   "recommendation": "Contratar Compute Savings Plan de US$ 6,90/h (70% da recomendação de US$ 9,80/h), 1 ano, sem upfront, com início no dia seguinte ao vencimento do sp-prd-0001 (16/01/2027). Reavaliar os 30% restantes 30 dias depois da migração Graviton, mirando utilização acima de 95%."}
    return {
        "ai_findings.json": [
            _f("AI-BACKUP-CROSS-REGION-001", "Restringir a cópia entre regiões do plano prd-diario aos recursos com requisito de DR", "AWS Backup", "storage",
               "MEDIUM", "sa-east-1", [{"id": "plano prd-diario", "detail": "cópia diária para us-east-1 de 14 recursos"}], 210.0,
               "O plano de backup de produção copia todos os recursos para us-east-1, inclusive caches e índices que podem ser reconstruídos.",
               "Dos 14 recursos no plano, só prd-postgres-main, o cluster prd-aurora-ledger e o bucket prd-comprovantes têm RPO de DR definido. "
               "Os outros 11 (volumes de nós EKS, ElastiCache, índices OpenSearch) são reconstruíveis por IaC, mas geram US$ 160/mês de "
               "transferência entre regiões e armazenamento em warm.",
               "Separar o plano em duas regras: prd-dr (3 recursos, cópia para us-east-1, cold storage após 30 dias) e prd-local (demais, sem cópia).",
               "Cost Explorer: AWS Backup US$ 760/mês; transferência entre regiões US$ 160/mês.", effort="LOW", path="gmud", horizon="d30_60",
               waf=["COST04-BP05", "COST08-BP01"], finops=["Usage Optimization"],
               impl=['resource "aws_backup_plan" "prd" {\n  name = "prd-diario"\n  rule {\n    rule_name         = "prd-dr"\n    target_vault_name = "prd"\n    schedule          = "cron(0 5 * * ? *)"\n    lifecycle { cold_storage_after = 30\n                delete_after       = 120 }\n    copy_action {\n      destination_vault_arn = "arn:aws:backup:us-east-1:<conta>:backup-vault:prd-dr"\n    }\n  }\n}']),
            _f("AI-KINESIS-ONDEMAND-001", "Trocar prd-eventos-transacoes de on-demand para provisionado com 2 shards", "Kinesis", "pricing_model", "LOW", "sa-east-1",
               [{"id": "prd-eventos-transacoes", "detail": "on-demand, ~2 MB/s estável"}], 140.0,
               "O modo on-demand cobra por stream-hora e por GB; com vazão previsível, o modo provisionado sai mais barato.",
               "IncomingBytes ficou entre 1,6 e 2,3 MB/s nas últimas 4 semanas (pico de 2,3 MB/s às 12h). Dois shards suportam 2 MB/s de "
               "entrada cada (4 MB/s no total), com folga de 70%; o on-demand cobra US$ 0,04/h pelo stream mais US$ 0,08/GB.",
               "Trocar para PROVISIONED com 2 shards, alarme de WriteProvisionedThroughputExceeded e IteratorAge, e voltar para on-demand na janela da Black Friday.",
               "Cost Explorer: Amazon Kinesis US$ 410/mês; tráfego com pouca variação nas últimas 4 semanas.", path="gmud", horizon="d30_60",
               waf=["COST07-BP01", "COST09-BP01"], finops=["Rate Optimization"],
               impl=['resource "aws_kinesis_stream" "eventos_transacoes" {\n  name        = "prd-eventos-transacoes"\n  shard_count = 2\n  stream_mode_details { stream_mode = "PROVISIONED" }\n}']),
            _f("AI-GLUE-AUTOSCALING-001", "Habilitar auto scaling de workers no job prd-etl-conciliacao", "Glue", "rightsizing", "LOW", "sa-east-1",
               [{"id": "prd-etl-conciliacao", "detail": "G.2X x20 fixo"}], 125.0,
               "Workers fixos ficam ociosos na maior parte da execução.",
               "As métricas glue.driver.ExecutorAllocationManager.executors.numberAllExecutors mostram menos de 8 executores ativos em 70% "
               "da execução de 42 minutos; os 20 workers G.2X ficam reservados o tempo todo.",
               "Habilitar --enable-auto-scaling com máximo de 20 workers (Glue 4.0) e acompanhar a duração por 2 semanas.",
               "Cost Explorer: AWS Glue US$ 520/mês; menos de 40% dos executores ativos.", path="iac", horizon="quick_win", effort="LOW",
               waf=["COST09-BP03"], finops=["Usage Optimization"],
               impl=['resource "aws_glue_job" "etl_conciliacao" {\n  # ...\n  glue_version      = "4.0"\n  worker_type       = "G.2X"\n  number_of_workers = 20\n  default_arguments = { "--enable-auto-scaling" = "true" }\n}']),
        ],
        "ai_annotations.json": ann,
        "ai_versions.json": [
            {"service": "OpenSearch", "resource": "prd-busca-transacoes", "current": "2.13", "status": "ANNOUNCED", "target": "OpenSearch 2.19 ou 3.x",
             "notes": "Versões 2.11 a 2.17 receberam datas de fim de suporte com 1 ano de Extended Support (anúncio de ago/2026). Planejar upgrade para 2.19 (3 anos de suporte estendido).",
             "sources": ["https://aws.amazon.com/about-aws/whats-new/2026/08/amazon-opensearch-service-additional-upgrade-runway-support-dates"]},
            {"service": "RDS", "resource": "prd-postgres-main", "current": "14", "status": "ENDING_SOON", "end_standard": "2027-02-28", "target": "16 ou 17",
             "notes": "Data confirmada via describe-db-major-engine-versions.", "sources": ["https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-release-calendar.html"]},
        ],
        "well_architected.json": _wa({
            "COST01": ("PARTIAL", "Budget, previsão e monitor de anomalias ativos; a anomalia de CloudWatch de novembro não teve dono."),
            "COST03": ("PARTIAL", "88% do gasto com centro-custo; falta tag de jornada/squad em parte dos recursos para showback."),
            "COST07": ("NOT_MEETS", "Só 38% do gasto elegível coberto por Savings Plans, e o SP atual vence em 35 dias."),
            "COST08": ("NOT_MEETS", "NAT processa ~25 TB/mês sem gateway endpoint de S3/DynamoDB; tráfego entre AZs de US$ 1,1 mil/mês."),
            "COST10": ("PARTIAL", "EKS 1.33 em Extended Support e PostgreSQL 14 perto do fim: falta cadência de upgrades."),
        }, [
            {"pillar": "Confiabilidade", "status": "PARTIAL", "notes": "3 NAT (1 por AZ) e Multi-AZ estão corretos. O risco é o certificado importado que expira em 21 dias."},
            {"pillar": "Excelência Operacional", "status": "PARTIAL", "notes": "Tudo via Terraform, mas as revisões do Well-Architected Tool estão paradas há mais de 1 ano (9 riscos altos abertos)."},
            {"pillar": "Eficiência de Desempenho", "status": "PARTIAL", "notes": "Graviton nos nodegroups e no Lambda melhora preço-desempenho sem mudar a arquitetura."},
        ]),
        "finops_maturity.json": {"phase": "OPTIMIZE", "capabilities": [
            {"capability": "Unit Economics", "maturity": "CRAWL", "notes": "Sugestão: custo por 1.000 transações PIX como KPI mensal, usando a tag jornada=pix."},
            {"capability": "Invoicing & Chargeback", "maturity": "WALK", "notes": "Showback por centro-custo existe; chargeback não."},
            {"capability": "Forecasting", "maturity": "WALK", "notes": "Budget com previsão; sem modelo por crescimento de transações."},
        ]},
        "executive_summary.md": "\n".join([
            "**Produção** custa cerca de US$ 54,7 mil/mês, com boa disciplina de IaC, mas com três frentes caras: compromissos, rede e versões.",
            "",
            "1. **Compromissos:** cobertura de SP de 38% e o sp-prd-0001 vence em 16/01/2027. Contratar Compute SP de US$ 6,90/h com início no dia seguinte e completar após a migração Graviton do ng-core.",
            "2. **Rede:** NAT processa ~25 TB/mês. Gateway endpoints de S3/DynamoDB e interface endpoints de ECR cortam boa parte dos US$ 2,3 mil/mês.",
            "3. **Versões:** PostgreSQL 14 entra em Extended Support em 28/02/2027 (+US$ 1,9 mil/mês) e o EKS 1.33 já paga Extended Support.",
            "4. **Aurora I/O-Optimized** e **retenção de logs** são ganhos rápidos com baixo risco.",
            "",
            "Tudo em produção segue GMUD ou pipeline; os itens de compromisso estão descritos com valor por hora, prazo e data de início.",
        ]),
    }


def tools(F):
    return {
        "ai_annotations.json": _ann(F, [
            ("TOOLS-ACCOUNT-DECOMMISSION", {"priority": 1, "analysis": "3 pipelines ainda rodaram nos últimos 30 dias (pix, boleto, portal); os outros 15 estão parados há mais de 90 dias. 25 das 35 roles cross-account não são usadas há 300 dias, o que confirma o abandono."}),
        ]),
        "ai_findings.json": [
            _f("AI-CODEARTIFACT-001", "Migrar os pacotes ativos do CodeArtifact pagamentos-legado e excluir o domínio", "CodeArtifact", "storage", "LOW", "sa-east-1",
               [{"id": "pagamentos-legado", "detail": "~650 GB de versões antigas"}], 55.0,
               "O repositório guarda todas as versões de pacotes desde 2022.",
               "O domínio tem ~650 GB; só 14 pacotes tiveram download nos últimos 90 dias (todos usados pelos 3 pipelines ainda ativos). "
               "O restante são versões de builds de 2022-2024.",
               "Publicar as últimas versões dos 14 pacotes no registry da nova esteira, apontar os 3 pipelines para ele e excluir o domínio na etapa de congelamento da conta.",
               "Cost Explorer: AWS CodeArtifact US$ 66/mês.", path="manual", horizon="d60_90",
               waf=["COST04-BP02"], finops=["Usage Optimization"],
               impl=["aws codeartifact list-packages --domain pagamentos-legado --repository main --query 'packages[].package'",
                     "aws codeartifact delete-domain --domain pagamentos-legado"]),
        ],
        "well_architected.json": _wa({"COST04": ("NOT_MEETS", "Conta sem função depois da nova esteira, ainda gerando custo e risco.")},
                                     [{"pillar": "Segurança", "status": "NOT_MEETS", "notes": "35 roles cross-account com acesso a DEV/HML/PRD, 25 sem uso há 300 dias: superfície de ataque desnecessária."}]),
        "finops_maturity.json": {"phase": "INFORM", "capabilities": []},
        "executive_summary.md": "A conta **Tools** perdeu a função com a nova esteira de entrega contínua, mas ainda custa cerca de US$ 1,5 mil/mês e mantém roles cross-account para todos os ambientes. Plano: migrar os 3 pipelines ainda ativos (pix, boleto, portal), remover as roles cross-account, congelar a conta por 30 dias e fechá-la.",
    }


SUMMARY = "\n".join([
    "## Resumo executivo · parque Pagamentos (dados fictícios)",
    "O parque de 4 contas gasta cerca de **US$ 82 mil/mês**. As oportunidades sem dupla contagem estão resumidas nos indicadores acima e concentradas em:",
    "- **Compromissos e Spot** (Compute Savings Plan, RI de RDS, Spot em DEV/HML): o maior valor, comprados **depois** da limpeza e do dimensionamento para não travar compromisso em capacidade que vai sumir.",
    "- **Versões em Extended Support** (EKS, PostgreSQL, MySQL 5.7, DocumentDB 3.6, Elasticsearch 7.4) e o PostgreSQL 14 de produção, que vence em fevereiro.",
    "- **Desperdício em DEV/HML**: ambientes ligados 24x7, réplicas e Multi-AZ desnecessários, órfãos.",
    "- **Rede**: NAT sem gateway endpoints e tráfego entre AZs.",
    "- **Conta Tools**: candidata a descomissionamento.",
    "",
    "**Riscos imediatos:** certificado expirado em uso (DEV) e certificado de parceiros que expira em 21 dias sem renovação automática (PRD).",
    "",
    "**Sequência sugerida:** (1) limpeza e agendamento em DEV/HML; (2) GMUDs de upgrade de versão e gateway endpoints em PRD; (3) Graviton; (4) Compute Savings Plan escalonado; (5) budgets, anomalias e tags em todas as contas.",
])
