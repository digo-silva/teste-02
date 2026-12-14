# Configuração da equipe (`config/`)

Dois arquivos versionados no repositório do histórico. Modelos em `assets/config-exemplo/`. O build e o histórico validam
os dois e recusam configuração inconsistente (`report_model.validate_orcamento` e `validate_politica`).

## `orcamento.json`

```json
{
  "cambio": {"reais_por_dolar": 5.40, "origem": "taxa fixa acordada com a AWS para 2026", "vale_a_partir_de": "2026-01-01"},
  "produtos": [
    {"nome": "Produto Pagamentos",
     "contas": ["111111111111", "222222222222", "333333333333", "444444444444"],
     "orcamento_mensal": {"moeda": "BRL", "valor": 442800},
     "divisao_por_conta": {"111111111111": 81000, "222222222222": 54000, "333333333333": 297000, "444444444444": 10800}}
  ],
  "meta_economia": {"moeda": "USD", "valor_mensal": 12000, "prazo": "2027-03-31"},
  "metas": {"cobertura_sp_prd": 70, "cpu_nos_eks_prd": 50, "orfaos": 10, "idade_media_dias": 30, "desvio_previsao_pct": 5}
}
```

- Um **produto** junta as contas que dividem um orçamento. Uma conta pertence a um produto só.
- `divisao_por_conta` é opcional. Sem ela, Semana e Fechamento comparam só o total do produto. A soma não pode passar do total.
- O orçamento pode estar em BRL ou USD. A AWS informa custo em dólar; a taxa fixa converte para a visão em reais.
- `meta_economia` alimenta a barra do Resumo e a curva do Histórico. `metas` alimenta a coluna Meta dos indicadores; um
  indicador sem meta aparece como "sem meta definida".
- A página **Orçamento e câmbio** edita esses valores, guarda no próprio HTML e exporta o `orcamento.json` para o repositório.
  A coleta seguinte usa a versão do repositório.

## `politica-tags.json`

```json
{
  "chaves_obrigatorias": [
    {"chave": "centro-custo", "formato": "^[0-9]{5}$"},
    {"chave": "squad", "valores": ["squad-pix", "squad-boleto", "squad-backoffice", "squad-canais", "sre"]},
    {"chave": "ambiente", "valores": ["DEV", "HML", "PRD", "TOOLS"]}
  ],
  "meta": {"percentual": 95, "prazo": "2027-03-31"},
  "chaves_alocacao": ["squad", "centro-custo", "aplicacao"],
  "compartilhado": {"chave": "squad", "valores": ["sre"], "regra": "proporcional"},
  "tipos_ignorados": ["snapshot", "image", "network-interface", "security-group"],
  "excecoes": [{"tipo": "volume", "dispensa": ["squad"], "motivo": "volume herda a squad da instância"}]
}
```

- `chaves_obrigatorias` mede a página Tags e o indicador de conformidade. `valores` limita os valores aceitos; `formato` é uma
  expressão regular.
- `chaves_alocacao` define as dimensões da página Alocação e as chaves que o coletor pede ao Cost Explorer (`--politica-tags`).
  A primeira chave também define o dono das ações (coluna squad). A tag precisa estar ativada para alocação de custo na conta
  pagadora; sem isso, a página usa estimativa pelo preço de referência e avisa.
- `compartilhado` marca valores que são custo de plataforma. Eles são rateados entre os demais, proporcionalmente ao custo direto
  (`proporcional`) ou em partes iguais (`igual`).
- `aws:createdBy` ativada na conta pagadora habilita o bloco "Quem cria sem tag".

## Sem configuração

Sem `orcamento.json`, o relatório funciona em dólar (ou com `--brl-rate`) e sem orçamento. Sem `politica-tags.json`, a página
Tags mostra um exemplo de política e a alocação usa `squad` e `centro-custo` quando existirem.
