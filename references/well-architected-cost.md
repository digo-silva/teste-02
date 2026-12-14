# AWS Well-Architected · pilar Otimização de Custos

Referência: https://docs.aws.amazon.com/wellarchitected/latest/cost-optimization-pillar/welcome.html
Os achados citam práticas no formato `COSTnn-BPnn`. O `analyze.py` pré-avalia cada pergunta pelos achados ligados
(`wa_auto.json`); a IA revisa e escreve as notas em `ai/well_architected.json`.

## Perguntas e práticas

| Pergunta | Práticas (BP) mais usadas | Sinais na conta |
|---|---|---|
| **COST01** Gerenciamento financeiro da nuvem | BP01 dono de otimização · BP03 budgets e previsões · BP04 custo nos processos · BP05 reportar · BP06 monitorar proativamente · BP07 acompanhar lançamentos · BP08 cultura · BP09 valor de negócio | budgets, monitores de anomalia, anomalias sem dono, picos mês a mês |
| **COST02** Governança do uso | BP01 políticas · BP02 metas · BP03 estrutura de contas · BP04 grupos e roles · BP05 controles de custo · BP06 ciclo de vida de projetos | agendamento, logs/Config/CloudTrail caros em DEV, regiões inesperadas, conta Tools |
| **COST03** Monitorar custo e uso | BP01 fontes detalhadas (CUR/FOCUS) · BP02 informação organizacional · BP03 categorias de atribuição · BP04 métricas · BP05 ferramentas de billing · BP06 alocar por métrica de workload | tags de alocação, % sem tag, acesso ao Cost Explorer, Compute Optimizer |
| **COST04** Descomissionar recursos | BP01 rastrear ao longo da vida · BP02 processo de descomissionamento · BP03 descomissionar · BP04 automaticamente · BP05 retenção de dados | ociosos, órfãos, snapshots, logs sem retenção, lifecycle |
| **COST05** Avaliar custo ao escolher serviços | BP02/BP03 analisar componentes · BP04 licenças · BP05 otimizar por prioridade · BP06 custo ao longo do tempo | REST→HTTP API, Valkey, serverless, Multi-AZ fora de PRD |
| **COST06** Tipo, tamanho e quantidade | BP01 modelagem de custo · BP02 escolher por dados · BP03 automaticamente por métricas · BP04 recursos compartilhados | rightsizing, Graviton, ALBs/CAs/Resolver duplicados |
| **COST07** Modelos de preço | BP01 análise de modelo de preço · BP02 regiões por custo · BP04 modelos para todos os componentes · BP05 análise na conta pagadora | cobertura/utilização de SP/RI, Spot, Aurora I/O-Optimized, flat-rate CloudFront |
| **COST08** Transferência de dados | BP01 modelar · BP02 escolher componentes · BP03 serviços que reduzem transferência | NAT, cross-AZ, inter-região, CloudFront, endpoints, IPv4 |
| **COST09** Demanda e fornecimento | BP01 analisar demanda · BP02 buffer/throttle · BP03 fornecer dinamicamente | agendamento, auto scaling, capacidade provisionada ociosa |
| **COST10** Avaliar novos serviços | BP01 processo de revisão · BP02 revisar regularmente | versões/Extended Support, gerações antigas, gp2, Redis → Valkey |
| **COST11** Custo do esforço | BP01 automação de operações | % de recursos via IaC, upgrades manuais, limpeza manual |

## Como definir o status

- `MEETS`: há evidência da prática e nenhum achado relevante ligado.
- `PARTIAL`: a prática existe mas com lacunas (achados MEDIUM/LOW).
- `NOT_MEETS`: ausência da prática ou achados CRITICAL/HIGH ligados.
- `NOT_EVALUATED`: depende de processo não observável na conta (pergunte ao time ou deixe assim, com nota).

## Outros pilares (registre só o que afeta ou é afetado pelo custo)

| Pilar | O que observar |
|---|---|
| Segurança | SG abertos, certificados, chaves antigas, roles cross-account sem uso (recomende **aws-security-audit**) |
| Confiabilidade | o que acontece ao remover Multi-AZ/NAT por AZ/réplicas fora de PRD; compromissos sem cobrir DR |
| Eficiência de Desempenho | Graviton, gp3, Valkey, HTTP API (ganham preço e desempenho) |
| Excelência Operacional | IaC, cadência de upgrades, revisões do Well-Architected Tool paradas |
| Sustentabilidade | agendamento, Graviton, lifecycle de dados reduzem pegada |

Use os nomes de pilar em português exatamente como em `ai-output-schemas.md`.
