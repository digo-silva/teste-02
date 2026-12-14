# Relatório HTML (template fixo)

`assets/report_template.html` é a única fonte da página. O build injeta dados e estado; nenhuma execução altera HTML, CSS ou
JS. O SHA-256 fica em `assets/report_template.sha256`.

## Direção visual

- Página branca, tipografia do sistema, números tabulares. Cor só com significado: verde para economia confirmada, as quatro
  cores de criticidade e vermelho para estouro. Sem degradê, sem cartões coloridos, sem ícones decorativos.
- Navegação lateral por tarefa: Agir, Acompanhar, Entender, Referência, Configuração. No celular vira uma faixa rolável.
- Elemento de destaque: a barra da meta de economia (confirmado sólido, aguardando listrado, marcador da meta).
- Tema claro e escuro por variáveis CSS; o escuro tem cores próprias, não é inversão.
- Todo bloco tem um "?" com a explicação (`HELP` no template). O teste no navegador falha se faltar texto para alguma chave.

## Páginas

| Página | Para quem | Conteúdo |
|---|---|---|
| Resumo | todos | frase de abertura, números do mês, meta de economia, próximo passo, mudanças desde a coleta anterior, indicadores com curva, custo por conta e por squad |
| Ações | quem executa | fila agrupada por prazo, filtros, detalhe com problema, análise, recomendação, comandos, recursos, dono, histórico do item e nota |
| Semana | reunião semanal | pauta gerada, recursos mais caros, orçamentos com previsão, variação por serviço, anomalias |
| Fechamento do mês | gestão | por produto e conta contra o orçamento, previsto contra realizado, previsão do trimestre, fechados e novos no mês, CSV |
| Histórico | todos | economia confirmada acumulada, coletas, aguardando, marcados que voltaram, confirmados, reabertos, exportar marcações |
| Custos, Alocação, Tags, Jornada | FinOps | evolução, serviços, regiões, showback com rateio, conformidade de tags, jornadas por tags |
| EKS e ECS, Compromissos, Transferência de dados, Versões e EOL | engenharia | capacidade, autoscaler, custo escondido, Savings Plans, rede, ciclo de vida |
| Well-Architected, FinOps Framework, Cobertura e método | referência | avaliações, lacunas, inventário, método |
| Orçamento e câmbio | quem administra | produtos, contas, orçamento, divisão por conta, câmbio, meta de economia, exportar `orcamento.json` |

O topo tem filtro de produto (com dois produtos ou mais), conta e squad, o seletor US$ e R$ (com câmbio configurado) e o
botão Salvar.

## Situação de um item

O template junta o histórico (`D.history.items`) e o estado do arquivo (`finops-state`):

1. Marcação local `done: true`: "Feito, aguardando a coleta".
2. Histórico `aguardando` sem desmarcação local mais nova: idem, com quem marcou.
3. Histórico com `mark_failed`: "Marcado, mas voltou".
4. Histórico com `reopened_at` depois da coleta anterior: "Reaberto".
5. `first_seen` depois da coleta anterior: "Novo".

Ações descartadas ficam fora dos totais. Ações com `in_total: false` aparecem com * e não somam.

## Estado gravado no arquivo

Bloco `<script id="finops-state" type="application/json">` com `items` (marcações e notas), `journeys` e `cfg` (ajustes de
orçamento ainda não levados ao repositório). Salvar regrava o arquivo a partir do HTML capturado na abertura (`PRISTINE`),
trocando só esse bloco: Chrome e Edge gravam no próprio arquivo, os demais baixam uma cópia. O navegador guarda uma reserva
local; ao abrir, vence o registro mais recente de cada item. Preferências (tema, moeda, squad, nome) ficam só no navegador.

## Como alterar o template com segurança

1. Edite `assets/report_template.html` (ou as partes de origem, se mantidas fora da skill).
2. Atualize o hash: `sha256sum assets/report_template.html | awk '{print $1"  report_template.html"}' > assets/report_template.sha256`.
3. Rode `python3 scripts/demo/gerar_demo.py` e `python3 tests/run_checks.py --browser`.
4. Registre a mudança em `docs/DECISIONS.md` se ela muda comportamento.
