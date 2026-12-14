# Contexto do parque de contas

## Ambientes

| Ambiente | Quem mexe | Como mexe | Foco FinOps | Cuidado |
|---|---|---|---|---|
| **DEV** | muitos desenvolvedores | esteira ou console | ociosos e órfãos, agendamento 08h-20h em dias úteis, Spot/FARGATE_SPOT, tamanhos menores, TTL por tag, réplicas/Multi-AZ desnecessários, regiões inesperadas | recursos sem tag/sem IaC costumam não ter dono: recomende "teste do grito" (parar → aguardar 7 dias → remover) |
| **HML** | poucos devs + SRE | pipeline/IaC | agendamento, Spot, Multi-AZ só nas janelas de teste de resiliência, paridade com PRD só onde importa (testes de carga sob demanda) | HML costuma ser ensaio das GMUDs de PRD: aproveite para testar upgrades de versão |
| **PRD** | todos só leitura | esteira (IaC) ou **GMUD** com admin temporário | compromissos (SP/RI), rightsizing com evidência, Graviton, versões/Extended Support, rede (NAT, cross-AZ, CloudFront), retenção de logs, I/O do Aurora | toda recomendação precisa caber numa GMUD: passos, risco, janela, rollback. Nada de Spot em cargas críticas sem tolerância a interrupção |
| **TOOLS** | SRE/legado | CodePipeline central antigo | **descomissionamento** (a nova entrega contínua substituiu a esteira central) | mapear dependências antes: roles cross-account, buckets de artefatos, KMS |

Ambiente vem de `--ambiente` na coleta (ou do alias). Ambientes `DEV`, `HML` e `SANDBOX` são tratados como não produtivos pelas regras.

## Vias de execução (`execution_path`)

A própria equipe executa todas as mudanças. A via só diz **como** a mudança entra no ambiente:

| Código | Rótulo | Quando usar |
|---|---|---|
| `iac` | IaC/Pipeline | o recurso tem evidência de IaC (tags `aws:cloudformation:*`, `ManagedBy=terraform`, etc.) ou está em HML/TOOLS; a correção é um PR no repositório de infraestrutura e segue a esteira |
| `gmud` | GMUD | produção sem evidência de IaC, ou mudança de conta em PRD (compra de Savings Plan/RI, ajuste de CloudTrail/Config): GMUD com admin temporário. Sempre recomende trazer o recurso para IaC junto |
| `manual` | Manual | console/CLI: recurso criado à mão em DEV, limpeza de órfãos, ajustes de conta fora de produção (budgets, monitores de anomalia, opt-in do Compute Optimizer) |

A página mostra quanto da economia está em cada via (Visão geral e Plano de ação). Não escreva "levar ao time global" nem
"depende de outra área": escreva a ação, o valor, o prazo e os comandos (`implementation`).

## Como escrever recomendações de compromisso

- Diga **o quê, quanto e quando**: tipo (Compute SP, EC2 Instance SP, RI de RDS/ElastiCache/OpenSearch), valor por hora ou
  quantidade, prazo (1 ano), pagamento (sem upfront) e data de início (ex.: dia seguinte ao fim do compromisso atual).
- Diga **o que sustenta**: os grupos da base estável (nodegroup, cluster ECS, ASG, bancos) com tipo, quantidade e há quantos dias
  estão ligados on-demand (`commitments.json` → `steady`).
- Diga **o que pode mudar a conta**: migração Graviton ou dimensionamento pendentes (RIs de RDS/ElastiCache só são flexíveis
  dentro da família; Compute SP acompanha troca de família, região, Fargate e Lambda).
- Recomende comprar em etapas (ex.: 70% agora, o restante 30 dias após o dimensionamento) e meta de utilização acima de 95%.

## Playbook: descomissionar a conta Tools

1. **Inventário** (a coleta já traz): pipelines com última execução, projetos CodeBuild, repositórios CodeCommit, CodeArtifact,
   buckets de artefatos, chaves KMS, roles, NAT/EC2 remanescentes, CloudTrail/Config locais.
2. **Dependências de fora para dentro**: no CloudTrail das contas DEV/HML/PRD, procure `AssumeRole` vindos da conta Tools
   (e vice-versa) nos últimos 90 dias. Roles sem uso há 90+ dias são candidatas a remoção imediata.
3. **Migração**: mova os pipelines ainda ativos para a nova entrega contínua; artefatos ativos para o registry/bucket novo.
4. **Congelamento**: aplique uma SCP (ou política de bloqueio nas roles da conta) que negue tudo exceto leitura por 30 dias (teste do grito).
5. **Limpeza e fechamento**: lifecycle/expiração nos buckets, agendar exclusão das chaves KMS (após confirmar que nenhum dado
   depende delas), remover roles cross-account nas outras contas e fechar a conta (`aws organizations close-account` na conta de gerenciamento ou Account → Close account).
6. **Ganho**: quase todo o custo da conta (veja o achado `TOOLS-ACCOUNT-DECOMMISSION`) + redução de superfície de ataque.

## Boas práticas por ambiente (para recomendar)

- **Tags obrigatórias** (via `default_tags` no Terraform / Tags no CDK / Tag Policies): `CostCenter`, `Produto`, `Squad`,
  `Ambiente`, `Owner`, `ManagedBy`, `TTL` (DEV).
- **Budgets** por conta com alertas 80/100/120% (real e previsto) e **Cost Anomaly Detection** com alerta para o canal do time.
- **Agendamento** padrão em DEV/HML (EventBridge Scheduler, Instance Scheduler on AWS, Karpenter/HPA com escala a zero).
- **Defaults baratos nos módulos IaC**: gp3, Graviton, retenção de logs, lifecycle de S3/ECR, `AbortIncompleteMultipartUpload`,
  Multi-AZ só em PRD, Container Insights só onde preciso.
- **Cadência de upgrades**: revisão trimestral de versões (EKS, engines, runtimes) para nunca pagar Extended Support por esquecimento.
