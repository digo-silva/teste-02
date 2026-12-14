# Decisões de arquitetura (ADRs)

Formato curto: contexto → decisão → consequências. Acrescente no fim; não reescreva decisões antigas (marque como substituída).

## ADR-001 · Template HTML fixo com SHA-256 conferido
- **Contexto**: sessões e modelos diferentes geravam páginas diferentes; comparações mês a mês e treinamento ficavam difíceis.
- **Decisão**: um único `assets/report_template.html`; o build injeta só dados e confere o hash. A etapa 3 produz apenas dados.
- **Consequências**: mudar a página exige editar o template, atualizar o hash e rodar os testes (de propósito).

## ADR-002 · Somente leitura e uma conta por coleta
- **Contexto**: PRD é somente leitura para todos; DEV tem muitos autores; credenciais de GMUD são temporárias e privilegiadas.
- **Decisão**: só APIs de leitura de metadados; confirmação de identidade antes de coletar; nenhuma leitura de dados.
  Comandos de alteração aparecem apenas como texto em "Como aplicar".
- **Consequências**: algumas verificações (conteúdo de objetos, uso real de segredos) ficam como lacuna ou heurística.

## ADR-003 · Progresso gravado dentro do próprio HTML
- **Contexto**: a equipe quer marcar o que já fez, anotar e montar jornadas sem servidor, banco ou conta extra, e enviar o
  arquivo para outra pessoa com tudo junto.
- **Decisão**: bloco `<script id="finops-state" type="application/json">` no HTML. Salvar regrava o arquivo inteiro a partir
  do `outerHTML` capturado na abertura (`PRISTINE`), trocando só esse bloco. Chrome/Edge usam a File System Access API;
  os demais baixam uma cópia. `localStorage` é reserva; JSON exportável permite mesclar trabalho de várias pessoas.
  Mesclagem por item, vence o `at` mais recente; exclusões viram lápides.
- **Consequências**: sem conflito de servidor, mas dois arquivos editados em paralelo precisam ser mesclados via JSON.
  O arquivo continua autocontido e funciona offline. `--carry-from` leva o progresso para a próxima coleta.

## ADR-004 · Ids de achado estáveis
- **Decisão**: `RULE-<sha1(conta|região|regra|ids)[:8]>`.
- **Consequências**: checkbox e notas sobrevivem a novas coletas enquanto o problema existir com os mesmos recursos; se os
  recursos mudarem, o item antigo fica em Resolvidos como histórico.

## ADR-005 · Vias de execução sem "time global"
- **Contexto**: a equipe executa as mudanças (inclusive compras de compromisso e ajustes de conta) via esteira, GMUD ou
  manualmente; textos que mandavam "levar ao time global" não ajudavam a agir.
- **Decisão**: `execution_path` ∈ {`iac`, `gmud`, `manual`}; recomendações técnicas com recurso, valor, prazo e comandos.
  `validate_ai.py` recusa "time global"; valores antigos (`manual_dev`, `global_team`) são lidos como `manual` pelo template.

## ADR-006 · Jornada por tags no cliente
- **Decisão**: o coletor traz todas as tags (`tag:GetResources`), o `analyze.py` gera `tags.json` com custo estimado; a
  montagem das jornadas acontece no navegador e fica no estado do arquivo.
- **Consequências**: recursos sem tag não aparecem nas jornadas (o indicador "Gasto sem tag" mostra o tamanho do buraco).
  Custo por jornada é estimativa por preço de referência, não valor faturado.

## ADR-007 · Visual alinhado ao relatório de segurança (substituída pela ADR-008)
- **Decisão**: mesma linguagem visual da skill aws-security-audit (cabeçalho, cards, "?", checkbox, Resolvidos, cartões em
  cadeia), para a equipe usar os dois relatórios sem reaprender a interface.

## ADR-008 · Visual v3: página branca e navegação por tarefa (substitui ADR-007)
- **Contexto**: a v2 tinha cabeçalho em degradê, cartões coloridos e 14 abas no topo. Na avaliação, design 5,5 e UX 6 de 10;
  a página parecia gerada e não dizia o que fazer primeiro.
- **Decisão**: página branca, cor só com significado, navegação lateral agrupada por tarefa, frase de abertura com números,
  próximo passo e fila por prazo. Avaliação depois do ajuste: design 8,5 e UX 8.
- **Consequências**: o relatório de segurança e este deixam de ter o mesmo visual; o vocabulário (checkbox, "?", histórico)
  continua parecido.

## ADR-009 · Histórico fora do HTML (complementa ADR-003)
- **Contexto**: o progresso só existia se alguém marcasse e salvasse o HTML. Correções feitas direto na AWS sumiam e o
  relatório gerencial não sabia o que foi corrigido.
- **Decisão**: `historico/ledger.json` num repositório git privado, atualizado por `ledger.py` a cada coleta. A coleta confirma
  sozinha o que sumiu; a marcação no HTML só adianta o que a coleta vai confirmar. O HTML tem nome fixo e pode ser regerado.
- **Consequências**: a coleta agendada precisa de escrita no repositório (nunca na AWS). Itens da análise aprofundada só
  fecham com marcação, porque a coleta agendada não roda a etapa 3. Git em vez de S3: diferença visível em cada commit,
  revisão por PR e nenhuma role com escrita fora das contas analisadas.

## ADR-010 · Orçamento por produto e câmbio fixo
- **Contexto**: o orçamento da empresa é por produto (conjunto de contas) e em reais, com a taxa combinada com a AWS.
- **Decisão**: `config/orcamento.json` com produtos, contas, orçamento em BRL ou USD, divisão opcional por conta, taxa fixa,
  meta de economia e metas dos indicadores. A página Orçamento e câmbio edita, guarda no arquivo e exporta o JSON. O seletor
  US$ e R$ converte valores do relatório; preços unitários da AWS citados nas análises ficam em dólar.
- **Consequências**: AWS Budgets continua lido só para comparação. A taxa fixa serve para acompanhamento; o fechamento
  financeiro confere com a fatura.

## ADR-011 · Regras de escrita verificadas por código
- **Contexto**: textos com sinais de geração automática (importância vazia, travessão, tom de propaganda) tiravam confiança.
- **Decisão**: `scripts/writing_rules.py` com as regras checáveis; `validate_ai.py` recusa textos da etapa 3 que as quebrem e
  o teste no navegador procura os mesmos padrões em todas as páginas.
- **Consequências**: regras novas entram no mesmo arquivo; o que não dá para checar por expressão fica em `docs/WRITING.md`.
