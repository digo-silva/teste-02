# Criticidade

A criticidade final é a **maior** entre (a) impacto financeiro e (b) risco.

## (a) Impacto financeiro (padrão; ajuste com `analyze.py --thresholds C,H,M`)

| Criticidade | Economia mensal **ou** custo evitável do achado |
|---|---|
| CRITICAL | ≥ US$ 1.000 |
| HIGH | ≥ US$ 300 |
| MEDIUM | ≥ US$ 50 |
| LOW | > 0 |
| INFO | sem impacto direto (higiene, inventário) |

Para produtos pequenos, use limiares menores (ex.: `--thresholds 300,100,20`) e diga isso no resumo.

## (b) Risco (piso mínimo definido pela regra)

| Situação | Piso |
|---|---|
| Certificado expirado em uso | CRITICAL |
| Fim do suporte estendido em < 60 dias (upgrade forçado) | CRITICAL |
| Pagando Extended Support (EKS, RDS, ElastiCache, DocumentDB, OpenSearch) | HIGH |
| Certificado em uso expirando em < 30 dias sem renovação automática | HIGH |
| Compromisso (SP/RI) vencendo em < 60 dias | HIGH |
| Sem acesso ao Cost Explorer / sem tags de alocação / > 50% do gasto sem tag | HIGH |
| Runtime Lambda depreciado | HIGH |
| Fim do suporte padrão em < 90-120 dias | MEDIUM (HIGH/CRITICAL pelo custo evitável) |
| Sem budget, sem monitor de anomalias, Compute Optimizer inativo | MEDIUM |
| SG aberto para a internet (porta não web), registro DNS órfão | MEDIUM (a IA pode subir com contexto) |
| Recursos em região não esperada | MEDIUM |

## Ajustes na etapa 3 (`ai_annotations.json`)

- **Subir**: exposição real (ex.: bastion público + SSH aberto), dependência crítica de negócio, prazo regulatório.
- **Baixar**: ambiente sem uso real, recurso com descomissionamento já agendado, economia superestimada.
- **Falso positivo**: a regra não enxerga o contexto (ex.: DLQ configurada fora da fila).
- Toda mudança exige `note` com a justificativa; a página mostra a criticidade original.
