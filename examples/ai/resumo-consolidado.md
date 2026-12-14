## Resumo executivo · parque Pagamentos (dados fictícios)
O parque de 4 contas gasta cerca de **US$ 82 mil/mês**. As oportunidades sem dupla contagem estão resumidas nos indicadores acima e concentradas em:
- **Compromissos e Spot** (Compute Savings Plan, RI de RDS, Spot em DEV/HML): o maior valor, comprados **depois** da limpeza e do dimensionamento para não travar compromisso em capacidade que vai sumir.
- **Versões em Extended Support** (EKS, PostgreSQL, MySQL 5.7, DocumentDB 3.6, Elasticsearch 7.4) e o PostgreSQL 14 de produção, que vence em fevereiro.
- **Desperdício em DEV/HML**: ambientes ligados 24x7, réplicas e Multi-AZ desnecessários, órfãos.
- **Rede**: NAT sem gateway endpoints e tráfego entre AZs.
- **Conta Tools**: candidata a descomissionamento.

**Riscos imediatos:** certificado expirado em uso (DEV) e certificado de parceiros que expira em 21 dias sem renovação automática (PRD).

**Sequência sugerida:** (1) limpeza e agendamento em DEV/HML; (2) GMUDs de upgrade de versão e gateway endpoints em PRD; (3) Graviton; (4) Compute Savings Plan escalonado; (5) budgets, anomalias e tags em todas as contas.