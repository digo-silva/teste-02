# Como escrever no relatório

Os textos do relatório seguem 13 regras tiradas do guia de sinais de texto gerado por IA dos editores da Wikipédia e de um
estudo da The Economist sobre o estilo de modelos de linguagem. `scripts/writing_rules.py` implementa as regras que dá para
checar por expressão; `validate_ai.py` recusa textos da etapa 3 que as quebrem e o teste no navegador procura as mesmas
expressões no texto de todas as páginas.

| Sinal | Exemplo ruim | Como fica |
|---|---|---|
| Importância vazia | "papel crucial", "momento decisivo" | o número: "custa US$ 1.857 por mês a partir de 28/02/2027" |
| Gerúndio de análise no fim da frase | "..., refletindo a necessidade de revisão" | cortar, ou frase própria com um fato |
| Tom de propaganda | "solução robusta", "otimização abrangente" | o que muda e quanto |
| Comentário editorial | "é importante notar", "vale destacar" | apagar a moldura, manter o fato |
| Paralelismo negativo | "não é só custo, é risco" | afirmação direta |
| Regra de três por hábito | três adjetivos em toda frase | listar só o que existe |
| Atribuição vaga | "especialistas recomendam" | citar a documentação da AWS ou cortar |
| Negrito em excesso, listas com título em negrito e dois-pontos | "**Oportunidades:** uma por linha" | negrito só no número que decide |
| Travessão como pausa | "economia, e rápida" escrita com travessão | vírgula, ponto ou parênteses |
| Resumo ao final | "Em resumo", "No geral" | terminar quando a informação termina |
| Frases longas, substantivo no lugar de verbo | "realização da redução" | frase curta, verbo direto: "reduzir" |
| Restos de conversa | "Espero ter ajudado", "Claro!" | nunca |
| Vícios de interface | Título Em Caixa Alta, RÓTULO, "a · b · c", seta no botão, emoji | frase normal, rótulo em minúscula, botão com verbo |

Mais quatro regras da equipe: sem "time global" (a própria equipe executa pela via IaC ou pipeline, GMUD ou Manual), sem a
palavra "IA" em texto exibido (use "análise" ou "análise aprofundada"), sem "&" em nomes e nomes padronizados de
`docs/GLOSSARY.md`.

## Títulos de ação

O título de uma ação começa com o verbo e cita o recurso: "Criar endpoints de S3 e DynamoDB na vpc-prd", "Tirar 4 de 12 nós
do prd-eks". O detalhe numérico vai na linha de baixo ou na análise. A etapa 3 pode reescrever títulos de regras pelo campo
`title` de `ai_annotations.json`.

## Análise e recomendação

- `analysis`: o que foi verificado e com que janela, os números (CPU, conexões, GB, dias no ar), o custo atual e de onde veio
  o preço.
- `recommendation`: recurso, de, para, quantidade, valor e prazo. "Contratar Compute Savings Plan de US$ 6,90/h por 1 ano, sem
  upfront, com início em 17/01/2027, para as 12 m5.2xlarge do ng-core ligadas há 117 dias."
- `implementation`: comandos e Terraform que a equipe roda pela via indicada. A skill nunca executa.
