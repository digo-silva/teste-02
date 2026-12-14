# Como a economia é estimada

## Ordem de preferência das fontes

1. **Fatura real (Cost Explorer)**: usage types do último mês fechado. Usada em transferência de dados, Extended Support,
   I/O do Aurora, ingestão de logs e no descomissionamento da conta Tools. `pricing_source = "cost explorer"`.
2. **Recomendações nativas**: Compute Optimizer (EC2, EBS, Lambda, ECS, ASG, RDS, ociosos), Cost Optimization Hub,
   recomendações de Savings Plans/RIs do Cost Explorer. `pricing_source = "compute optimizer"` etc.
3. **Tabela de referência** (`scripts/pricing.py`): on-demand Linux us-east-1 × fator regional (sa-east-1 ≈ 1,59 para compute,
   ≈ 1,9 para armazenamento e ≈ 2,07 para NAT). Ordem de grandeza; `pricing_source = "referencia"`.
4. **Etapa 3 (IA)**: quando a IA corrige um valor, `pricing_source = "ia"` e a nota explica a origem.

Para valores grandes (≥ US$ 1.000/mês) vindos da tabela, confirme na AWS Pricing API antes de levar à decisão:
```bash
aws pricing get-products --region us-east-1 --service-code AmazonEC2 \
  --filters Type=TERM_MATCH,Field=instanceType,Value=m7g.xlarge Type=TERM_MATCH,Field=regionCode,Value=sa-east-1 \
            Type=TERM_MATCH,Field=operatingSystem,Value=Linux Type=TERM_MATCH,Field=tenancy,Value=Shared \
            Type=TERM_MATCH,Field=preInstalledSw,Value=NA Type=TERM_MATCH,Field=capacitystatus,Value=Used
```

## Premissas usadas pelas regras

| Ação | Premissa |
|---|---|
| Agendamento (DEV/HML) | ligado 12h × 5 dias = 60 de 168 h → economia de ~64% do item |
| Spot / FARGATE_SPOT | ~65% (EC2) / 70% (Fargate) de desconto médio |
| Graviton | diferença de preço entre famílias (ex.: m5 → m7g); sem tabela, 20% |
| Rightsizing por CPU | um tamanho abaixo = 50% do item (confirme memória) |
| gp2 → gp3 | diferença de preço por GB (≈ 20%) |
| Snapshots | 1 cópia cheia + ~15% por snapshot adicional da mesma origem (snapshots são incrementais) |
| Extended Support | EKS US$ 0,50/h a mais; RDS vCPU × US$ 0,10/h (anos 1-2) ou 0,20 (ano 3) × fator regional; OpenSearch NIH × US$ 0,0065 ou preço da instância (versões já estendidas desde 07/11/2026) |
| Logs sem retenção | 70% do armazenamento atual |
| S3 sem tiering | 30% do custo Standard (padrão de acesso desconhecido) |
| NAT (fatura) | 40% do processamento com endpoints e cache |

## Economia × custo evitável

- `monthly_savings`: redução mensal recorrente se a ação for feita hoje.
- `cost_avoidance`: quanto passará a ser cobrado se nada for feito até uma data (ex.: fim do suporte padrão). Não entra na
  economia somável; aparece separado ("custo evitável").

## Sobreposição (sem dupla contagem)

- Vários achados podem atingir o mesmo recurso (rightsizing + Graviton + agendamento). Para o total, só o **maior** por
  recurso entra (achados de ociosidade têm precedência). Os demais aparecem com `in_total: false` e asterisco na página.
- Extended Support é adicional (soma com as demais ações).
- Achados de fatura (ex.: `DT-NAT-PROCESSING`) absorvem os de recurso equivalentes (`VPC-NO-GATEWAY-ENDPOINT`).
- Na conta Tools, o descomissionamento absorve os achados táticos da conta.
- Compromissos (SP/RI) são calculados sobre o uso atual: quem compra deve aplicar antes a limpeza e o rightsizing.
  O total da página é, por isso, **conservador**.

## Confiança

| Nível | Quando |
|---|---|
| HIGH | dado de fatura, recomendação nativa ou recurso inequivocamente ocioso (volume solto, EIP livre) |
| MEDIUM | tabela de referência + métrica clara |
| LOW | premissa de padrão de uso (S3 tiering, cross-AZ, consolidação de ALBs) |
