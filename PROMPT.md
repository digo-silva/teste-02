# Prompts para usar com a skill `aws-finops-audit`

> Troque `<PROFILE>`, `<AMBIENTE>`, `<REGIOES>`, `<PRODUTO>` e `<REPO>` (repositório privado com `config/` e `historico/`).
> A coleta é uma conta por vez; o relatório junta todas. Prompt 1 com um modelo rápido; Prompt 2 com o mais forte disponível.

## Prompt 1: coleta, regras, histórico e relatório (uma conta)

```
Use a skill aws-finops-audit para analisar a conta AWS do profile <PROFILE> (ambiente <AMBIENTE>).

Antes de tudo:
- Rode `aws sts get-caller-identity --profile <PROFILE>` e me mostre conta, ARN e o ambiente. Só continue depois que eu confirmar.
- Somente leitura: nenhum comando que crie, altere, pare ou apague recursos. Não leia segredos, objetos S3 nem itens de banco.

Use <REPO>/config/ e <REPO>/historico/. Rode coleta (regiões: <REGIOES ou "todas">, --politica-tags <REPO>/config/politica-tags.json),
regras, `ledger.py atualizar` (com --marcacoes <REPO>/historico/marcacoes/) e `build_report.py` com --config e --historico.
No fim me diga: caminho do HTML, gasto do último mês contra o orçamento, previsão do mês, economia aberta e confirmada, o que a
coleta confirmou desde a anterior, as 5 maiores ações e as permissões negadas.
```

## Prompt 2: análise aprofundada (etapa 3)

```
Use a skill aws-finops-audit para fazer a etapa 3 das execuções <finops-out/111111111111/AAAAMMDD-HHMMSS> ...

- Leia só o llm_digest.md de cada execução; consulte raw/*.json pontualmente com jq.
- Siga references/account-context.md e docs/WRITING.md.
- Investigue cada serviço de "Serviços com custo e SEM regra dedicada".
- Em EKS, use a seção de capacidade do digest; sem Container Insights, recomende ligar.
- Para cada item: analysis (o que verificou, com números), recommendation (recurso, de, para, quantidade, valor, prazo) e
  implementation (comandos e Terraform). Títulos começam com verbo. Ids de itens novos: AI-<TEMA>-<hash estável>.
- Revalide EOL em fontes oficiais e cite as URLs.
- Grave só os arquivos de ai/, rode validate_ai.py até passar e gere o relatório com --config e --historico.
Não crie HTML próprio nem edite o template.
```

## Prompt 3: parque completo

```
Use a skill aws-finops-audit no parque <PRODUTO>: profiles <dev> (DEV), <hml> (HML), <prd> (PRD) e <tools> (TOOLS).
Confirme cada conta com sts get-caller-identity antes de coletar, rode coleta e regras para cada uma, faça a etapa 3 de todas,
atualize o histórico em <REPO>/historico e gere um único relatório. Na TOOLS, avalie o descomissionamento.
```

## Prompt 4: orçamento e câmbio

```
Use a skill aws-finops-audit para criar <REPO>/config/orcamento.json a partir de assets/config-exemplo/orcamento.json:
produto <NOME> com as contas <IDS>, orçamento mensal de <VALOR> em <BRL|USD>, divisão por conta <opcional>, câmbio fixo de
<TAXA> reais por dólar (origem: <texto>), meta de economia de <VALOR> até <DATA>. Valide com o build e me mostre o resultado.
```

## Prompt 5: fechamento do mês

```
Use a skill aws-finops-audit para o fechamento de <AAAA-MM>: rode `ledger.py relatorio --mes <AAAA-MM> --csv --md` em
<REPO>/historico/ledger.json e escreva um resumo de até 200 palavras para a gestão (gasto contra orçamento, previsto contra
realizado, economia confirmada no mês, itens novos e reabertos, o que vence no próximo trimestre), seguindo docs/WRITING.md.
```

## Prompt 6: manutenção da skill (qualquer IA)

```
Leia AGENTS.md e siga o roteiro da tarefa: <adicionar a regra X | ajustar o template | corrigir Y>.
Ao terminar, rode python3 tests/run_checks.py --browser e me mostre o resultado.
```
