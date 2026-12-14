# Glossário e nomes padronizados

Use exatamente estes nomes na interface, nos textos da etapa 3 e na documentação.

## Termos proibidos

| Não use | Use | Motivo |
|---|---|---|
| "time global", "levar ao time global", "depende de outra área" | a ação + via (`iac`, `gmud`, `manual`) + comandos | a própria equipe executa as mudanças |
| "IA", "Análise da IA" em rótulos exibidos | "Análise", "Análise aprofundada" | o relatório fala do ambiente, não da ferramenta |
| "&" em nomes ("Versões & EOL") | "e" ("Versões e EOL"); nomes oficiais em inglês com "&" aparecem com "and" | padronização |
| "Quick win" como prazo | "0-30 dias" | prazos em dias |
| "Rightsizing" como categoria | "Dimensionamento" | português |

`validate_ai.py` recusa esses termos e as demais regras de `docs/WRITING.md` nos arquivos da etapa 3; `tests/run_checks.py`
procura os mesmos padrões no texto renderizado de todas as páginas.

## Páginas

Agir: Resumo, Ações. Acompanhar: Semana, Fechamento do mês, Histórico. Entender: Custos, Alocação, Tags, Jornada, EKS e ECS,
Compromissos, Transferência de dados, Versões e EOL. Referência: Well-Architected, FinOps Framework, Cobertura e método.
Configuração: Orçamento e câmbio.

## Categorias (`category`)

| Código | Rótulo |
|---|---|
| `idle` | Ociosos e órfãos |
| `rightsizing` | Dimensionamento |
| `modernization` | Modernização |
| `pricing_model` | Compromissos e Spot |
| `scheduling` | Agendamento |
| `storage` | Armazenamento e retenção |
| `data_transfer` | Transferência de dados |
| `lifecycle` | Versões e EOL |
| `governance` | Governança e alocação |
| `architecture` | Arquitetura |
| `hygiene` | Higiene |

## Criticidade, via, prazo, fonte

| Código | Rótulo |
|---|---|
| `CRITICAL` `HIGH` `MEDIUM` `LOW` `INFO` | Crítica, Alta, Média, Baixa, Informativa |
| `iac` `gmud` `manual` | IaC ou pipeline, GMUD, Manual |
| `quick_win` `d30_60` `d60_90` `backlog` | Até 30 dias, De 30 a 60 dias, De 60 a 90 dias, Sem prazo |
| `rule` `ai` `compute_optimizer` `cost_explorer` `cost_optimization_hub` `trusted_advisor` | regra automática, análise aprofundada, Compute Optimizer, Cost Explorer, Cost Optimization Hub, Trusted Advisor |
| `referencia` `tabela AWS` `cost explorer` `compute optimizer` `ia` | tabela de referência da skill, tabela de preços da AWS, Cost Explorer, Compute Optimizer, análise aprofundada |

## Situação de versões

| Código | Rótulo |
|---|---|
| `EXTENDED` | Extended Support pago |
| `DEPRECATED` / `UNSUPPORTED` | Sem suporte, depreciado / Sem suporte |
| `ENDING_SOON` | Termina em breve |
| `ANNOUNCED` | Fim anunciado |
| `STANDARD` | Suporte padrão |
| `UNKNOWN` | Sem data |

## Conceitos

- **Ação**: mudança para fazer na AWS (antes "oportunidade"). Tem análise, recomendação e comandos.
- **Ações abertas**: soma da economia mensal das ações ainda não feitas, sem dupla contagem.
- **Custo evitável**: custo que surge se nada for feito (entrada em Extended Support). Não soma com economia.
- **Feito, aguardando a coleta**: ação marcada no relatório; a próxima coleta confirma ou devolve.
- **Confirmado**: item que sumiu da coleta porque o recurso foi removido ou a configuração mudou. Entra na economia confirmada.
- **Reaberto**: item confirmado que voltou a aparecer. **Marcado, mas voltou**: marcado e desmentido pela coleta.
- **Saiu da regra**: o recurso ficou igual e só o uso mudou; fecha sem economia confirmada.
- **Descartado**: falso positivo ou "não fazer" registrado na análise aprofundada, fora dos totais.
- **Produto**: conjunto de contas com um orçamento único (`config/orcamento.json`).
- **Câmbio fixo**: taxa que a empresa combinou com a AWS, usada para a visão em reais.
- **Base estável**: recursos on-demand ligados sem interrupção há mais de 30 dias (sustenta compromissos).
- **Jornada**: conjunto gravado de pares `chave = valor` de tags que agrupa recursos de uma jornada de negócio.
- **Showback**: custo por squad ou centro de custo mostrado para quem gasta, com o compartilhado rateado. Chargeback é o
  lançamento no sistema financeiro, fora da skill; o CSV da página Alocação alimenta esse lançamento.
- **GMUD**: gestão de mudança em produção, com janela aprovada e admin temporário.
