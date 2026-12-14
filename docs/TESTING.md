# Testes

## Comando único

```bash
python3 tests/run_checks.py            # estático + pipeline completo offline
python3 tests/run_checks.py --browser  # + teste no Chrome/Chromium com Playwright (páginas, marcação, histórico, jornada, moeda, Salvar)
```

Saída: uma linha `[ok]`/`[ERRO]` por verificação e código de saída 0 só se tudo passar.

## O que é verificado

| Grupo | Verificação |
|---|---|
| Estático | `py_compile` de todos os scripts; SHA-256 do template confere; os dois placeholders existem; JS do template passa em `node --check` |
| Ajuda | toda chave de `help("...")` usada no template existe em `HELP` |
| Playbooks | toda regra de `analyze.py` tem "Como aplicar" em `playbooks.py` (regras com `impl=` próprio ficam de fora) |
| Configuração | os modelos de `assets/config-exemplo/` passam na validação; conta repetida e divisão acima do total são recusadas |
| Escrita | `validate_ai.py` recusa travessão, "time global", "IA" e tom de propaganda num texto de teste |
| Histórico | casos sintéticos: removido vira confirmado, configuração alterada vira confirmado, recurso igual em regra de uso vira `saiu_da_regra`, item que volta vira reaberto, marcação desmentida vira `mark_failed`, rodar duas vezes não duplica |
| Pipeline | `gerar_demo.py` em pasta temporária: coleta falsa, regras, etapa 3 simulada, validação, histórico, build e relatório do mês |
| Saída | achados com `analysis` e `implementation`; `execution_path` válido; `workloads.json`, `tags.json`, `resources.json` e previsão presentes |
| Build | template alterado é recusado; configuração inválida é recusada; `--carry-from` leva o estado |
| Navegador (`--browser`) | todas as páginas sem erro de console em claro, escuro e 390 px, sem rolagem horizontal; texto sem as expressões de `writing_rules.py`; marcar, ver no Histórico, criar jornada, trocar moeda, salvar ajuste de orçamento, Salvar (download) e reabrir com o estado |

## Teste manual rápido

1. `python3 scripts/demo/gerar_demo.py` e abra `examples/demo-relatorio-finops-aws.html` no Chrome.
2. Marque uma ação, veja em Histórico > Aguardando a coleta, crie uma jornada e clique em Salvar escolhendo o mesmo arquivo.
3. Troque para R$, mude a taxa em Orçamento e câmbio, salve os ajustes e exporte o `orcamento.json`.
4. Abra no Firefox: Salvar baixa uma cópia com o mesmo nome; substitua a original e reabra.
