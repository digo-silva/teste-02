**Produção** custa cerca de US$ 54,7 mil/mês, com boa disciplina de IaC, mas com três frentes caras: compromissos, rede e versões.

1. **Compromissos:** cobertura de SP de 38% e o sp-prd-0001 vence em 16/01/2027. Contratar Compute SP de US$ 6,90/h com início no dia seguinte e completar após a migração Graviton do ng-core.
2. **Rede:** NAT processa ~25 TB/mês. Gateway endpoints de S3/DynamoDB e interface endpoints de ECR cortam boa parte dos US$ 2,3 mil/mês.
3. **Versões:** PostgreSQL 14 entra em Extended Support em 28/02/2027 (+US$ 1,9 mil/mês) e o EKS 1.33 já paga Extended Support.
4. **Aurora I/O-Optimized** e **retenção de logs** são ganhos rápidos com baixo risco.

Tudo em produção segue GMUD ou pipeline; os itens de compromisso estão descritos com valor por hora, prazo e data de início.