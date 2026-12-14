# Histórico de correções entre coletas

O relatório deixou de ser o lugar onde o progresso vive. O progresso vive em `historico/ledger.json`, num repositório git
privado da equipe, e o HTML é uma vista dele. Assim, uma correção feita direto na AWS por quem nunca abriu o relatório
aparece como confirmada na coleta seguinte.

## Estrutura do repositório da equipe

```
finops-<produto>/
  config/orcamento.json        produtos, contas, orçamento, câmbio, meta de economia, metas dos indicadores
  config/politica-tags.json    chaves obrigatórias, meta, chaves de alocação, compartilhado
  historico/ledger.json        escrito só por scripts/ledger.py
  historico/marcacoes/         HTML salvos ou JSON exportados pela página Histórico
  relatorios/relatorio-finops.html          sempre o mesmo nome, regerado a cada coleta
  relatorios/AAAA-MM/relatorio-finops.html  cópia de fechamento, uma por mês
```

Não versione `finops-out/` (dados brutos). O `.gitignore` da skill já ignora essa pasta.

## Estados

| Estado | Quando | Como sai |
|---|---|---|
| `aberto` | apareceu na coleta | some da coleta, alguém marca ou a análise descarta |
| `aguardando` | alguém marcou como feito no HTML | a coleta seguinte confirma ou devolve para `aberto` |
| `confirmado` | sumiu da coleta: recurso removido, configuração alterada ou condição deixou de existir | volta como `aberto` (reaberto) se aparecer de novo |
| `fechado_manual` | item da análise aprofundada marcado como feito | volta se reaparecer |
| `saiu_da_regra` | o recurso continua igual e só o uso mudou (ociosos, dimensionamento, agendamento) | volta se reaparecer |
| `descartado` | falso positivo ou "não fazer" registrado em `ai_annotations.json` | não volta sozinho |

Regras de confirmação, na ordem:

1. A coleta falhou no serviço e na região do item (`meta.json` → `errors`): o item fica como estava, com `unverified_at`.
2. Nenhum dos recursos do item existe mais em `resources.json`: confirmado, "recurso removido".
3. A impressão da configuração (`fp`: tipo, classe, tamanho, versão, estado) mudou: confirmado, "configuração alterada".
4. Existe um item da mesma família (regra, conta e região) com parte dos recursos: confirmado pela diferença de economia,
   "parte dos recursos corrigida".
5. Recurso igual e categoria de uso: `saiu_da_regra`, sem economia confirmada. Se alguém marcou, vira confirmado.
6. Item sem recurso indexável (conta, usage type, recomendação de compra): confirmado, "a condição deixou de existir".

Compras de compromisso entram com a economia estimada e a observação "confira a economia líquida no Cost Explorer".
Itens da análise aprofundada (`source` diferente de regra) não são reproduzidos pela coleta agendada; por isso só fecham com
marcação e continuam aparecendo no relatório (`carried`) até alguém marcar.

## Marcações

Marcar no HTML grava `f:<id>` (ou `v:<conta>|<serviço>|<recurso>` para versões) no bloco `finops-state`. O histórico lê:

- o HTML salvo (botão Salvar) colocado em `historico/marcacoes/`, ou
- o JSON do botão "Exportar marcações" (página Histórico) na mesma pasta.

Vale a marcação mais recente de cada item. Uma marcação feita antes da coleta e desmentida por ela gera `mark_failed`
("marcado, mas voltou"), que aparece na pauta da Semana.

## Idempotência e auditoria

`processed` guarda `conta|data da coleta`. Rodar `atualizar` de novo com as mesmas execuções só aplica marcações. `events`
guarda cada transição (até 8.000) e `runs` guarda os indicadores de cada coleta (até 260), usados nas curvas. O commit do
histórico é a trilha de auditoria.

## Relatório gerencial

```bash
python3 scripts/ledger.py relatorio --historico historico/ledger.json --mes 2026-11 --csv fechamento-2026-11.csv --md fechamento.md
```
O CSV tem um item por linha (aberto em, fechado em, dias, economia estimada e confirmada, quem marcou, nota). O markdown traz
fechados no mês, economia confirmada, novos, reaberturas, abertos e previsto contra realizado. A página Fechamento do mês
mostra o mesmo conteúdo.

## Coleta agendada

`assets/pipeline/` tem dois modelos. Ambos assumem uma role somente leitura por conta (`ReadOnlyAccess` mais
`scripts/iam-policy-finops.json`), rodam coleta, regras, histórico e build, e fazem commit de `historico/` e `relatorios/`.
O pipeline precisa de escrita **só no repositório**, nunca na AWS. A etapa 3 não roda no agendamento.
