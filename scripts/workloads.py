"""
workloads.py - Regras de capacidade de EKS e indicadores de ECS (v3).

Chamado pelo analyze.py depois das regras de serviço. Usa só o que o collect.py já leu:
  - Container Insights (namespace ContainerInsights do CloudWatch), quando ligado no cluster
  - instâncias EC2 dos nós, grupos de Auto Scaling e as atividades de escala dos últimos 14 dias
  - tags dos recursos (Karpenter, volumes de PVC, load balancers criados pelo cluster)

Gera achados com Engine.add e devolve o resumo gravado em workloads.json (páginas EKS e Resumo).
"""
import math

import pricing as P

DOC_CI = "https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Container-Insights-metrics-EKS.html"
DOC_SPLIT = "https://docs.aws.amazon.com/cur/latest/userguide/split-cost-allocation-data.html"
DOC_CAS = "https://docs.aws.amazon.com/eks/latest/best-practices/cas.html"
DOC_KARP = "https://docs.aws.amazon.com/eks/latest/best-practices/karpenter.html"
HEADROOM = 0.80          # ocupação alvo dos nós depois de reduzir (20% de folga)
OVERSIZED_SLACK = 0.40   # folga acima de 40% vira achado


def _m(R, region, key, field="avg"):
    v = R.metric(region, key)
    if not v or not v.get("n"):
        return None
    return v.get(field)


def _fmt(v, dec=0):
    if v is None:
        return "n/d"
    return (("%." + str(dec) + "f") % v).replace(".", ",")


def _usd(v):
    return "US$ " + ("{:,.0f}".format(v or 0)).replace(",", ".")


def _nodes_of(ec2, name):
    out = []
    for i in ec2.get("instances", []):
        if i.get("State") != "running":
            continue
        t = i.get("Tags", {}) or {}
        if t.get("eks:cluster-name") == name or f"kubernetes.io/cluster/{name}" in t or t.get("aws:eks:cluster-name") == name \
                or t.get("karpenter.k8s.aws/cluster") == name:
            out.append(i)
    return out


def eks(E):
    R = E.R
    out = []
    asgs_by_region = {r: (d.get("groups") or []) for r, d in R.reg("autoscaling")}
    tagged = {}
    for r, d in R.reg("tagging"):
        tagged[r] = d.get("resources", [])
    for r, d in R.reg("eks"):
        ec2 = dict(R.reg("ec2")).get(r, {})
        lbs = dict(R.reg("elb")).get(r, {})
        for c in d.get("clusters", []):
            name = c["Name"]
            nodes = _nodes_of(ec2, name)
            types = {}
            for i in nodes:
                types[i.get("InstanceType")] = types.get(i.get("InstanceType"), 0) + 1
            node_month = sum((P.ec2_month(t, r) or 0) * n for t, n in types.items())
            avg_node = (node_month / len(nodes)) if nodes else None
            ngs = c.get("Nodegroups", [])
            # autoscaler
            my_asgs = [g for g in asgs_by_region.get(r, []) if (g.get("Tags") or {}).get("eks:cluster-name") == name
                       or f"k8s.io/cluster-autoscaler/{name}" in (g.get("Tags") or {})
                       or f"kubernetes.io/cluster/{name}" in (g.get("Tags") or {})]
            ca = any("k8s.io/cluster-autoscaler/enabled" in (g.get("Tags") or {}) for g in my_asgs)
            karp = any(any(k.startswith("karpenter.sh/") for k in (i.get("Tags") or {})) for i in nodes)
            auto_mode = bool((c.get("ComputeConfig") or {}).get("enabled"))
            kind = "auto-mode" if auto_mode else "karpenter" if karp else "cluster-autoscaler" if ca else "nenhum"
            launch = sum((g.get("Activities14d") or {}).get("launch", 0) for g in my_asgs)
            term = sum((g.get("Activities14d") or {}).get("terminate", 0) for g in my_asgs)
            has_acts = any(g.get("Activities14d") is not None for g in my_asgs)
            min_eq = [n["Name"] for n in ngs if (n.get("Scaling") or {}).get("minSize") is not None
                      and (n.get("Scaling") or {}).get("minSize") == (n.get("Scaling") or {}).get("desiredSize")
                      and (n.get("Scaling") or {}).get("maxSize", 0) > (n.get("Scaling") or {}).get("minSize", 0)]
            # Container Insights
            ci_on = bool((c.get("ContainerInsights") or {}).get("enabled"))
            k = lambda m, st="Average": f"ci|{name}|{m}|{st}"  # noqa: E731
            cpu_res = _m(R, r, k("node_cpu_reserved_capacity"))
            mem_res = _m(R, r, k("node_memory_reserved_capacity"))
            cpu_use = _m(R, r, k("node_cpu_utilization"))
            mem_use = _m(R, r, k("node_memory_utilization"))
            node_cnt = _m(R, r, k("cluster_node_count"))
            nss = []
            for ns in (c.get("ContainerInsights") or {}).get("namespaces", []):
                kk = lambda m: f"ci|{name}/{ns}|{m}|Average"  # noqa: E731
                row = {"ns": ns, "cpu_use": _m(R, r, kk("pod_cpu_utilization")), "cpu_res": _m(R, r, kk("pod_cpu_reserved_capacity")),
                       "mem_use": _m(R, r, kk("pod_memory_utilization")), "mem_res": _m(R, r, kk("pod_memory_reserved_capacity"))}
                if any(v is not None for v in (row["cpu_use"], row["cpu_res"], row["mem_use"])):
                    nss.append({x: (round(v, 1) if isinstance(v, float) else v) for x, v in row.items()})
            nss.sort(key=lambda x: -((x.get("cpu_res") or 0) - (x.get("cpu_use") or 0)))
            n_nodes = len(nodes) or (int(round(node_cnt)) if node_cnt else 0)
            spare = 0
            spare_month = 0.0
            fids = []
            res = [{"id": name, "detail": f"{n_nodes} nós, " + ", ".join(f"{n}x {t}" for t, n in types.items())}]
            iac = True
            # cluster maior que o necessário
            if ci_on and n_nodes >= 2 and (cpu_res is not None or mem_res is not None):
                used = max(cpu_res or 0, mem_res or 0, cpu_use or 0, mem_use or 0) / 100.0
                need = max(1, math.ceil(n_nodes * used / HEADROOM))
                spare = max(0, n_nodes - need)
                if (1 - used) > OVERSIZED_SLACK and spare >= 1 and avg_node:
                    spare_month = spare * avg_node
                    f = E.add("EKS-CLUSTER-OVERSIZED", "rightsizing", "EKS", f"Tirar {spare} de {n_nodes} nós do {name}", r, res,
                              desc="A soma dos requests e do uso fica bem abaixo da capacidade dos nós. A folga paga nós que não recebem pods.",
                              rec=(f"Reduzir o {name} de {n_nodes} para {n_nodes - spare} nós: baixar desiredSize e minSize dos nodegroups "
                                   f"({', '.join(n['Name'] for n in ngs) or 'self-managed'}) ou ajustar o NodePool do Karpenter com consolidação. "
                                   "Mantenha 20% de folga sobre o maior valor entre requests e uso."),
                              analysis=(f"Container Insights, média de {R.meta.get('metric_days', 14)} dias: requests de CPU em {_fmt(cpu_res)}% e de memória em "
                                        f"{_fmt(mem_res)}% da capacidade; uso de CPU {_fmt(cpu_use)}% e de memória {_fmt(mem_use)}%. Com {n_nodes} nós "
                                        f"({', '.join(f'{n}x {t}' for t, n in types.items())}, {_usd(node_month)} por mês), {need} nós com 20% de folga "
                                        f"comportam a carga. Sobram {spare} nós, cerca de {_usd(spare_month)} por mês."),
                              impl=[f"aws eks describe-nodegroup --cluster-name {name} --nodegroup-name <NODEGROUP> --region {r} --query nodegroup.scalingConfig",
                                    "# Terraform (módulo do nodegroup)",
                                    "scaling_config {\n  min_size     = <NOVO_MIN>\n  desired_size = <NOVO_DESEJADO>\n  max_size     = <MAX_ATUAL>\n}",
                                    "kubectl get nodes -o custom-columns=NOME:.metadata.name,TIPO:.metadata.labels.node\\.kubernetes\\.io/instance-type"],
                              savings=spare_month, cost=node_month, conf="MEDIUM", effort="LOW", risk="MEDIUM", iac=iac,
                              waf=["COST06-BP03", "COST09-BP01"], finops=["Usage Optimization"], docs=[DOC_CI], pricing_source="referencia")
                    fids.append(f["id"])
            # requests acima do uso
            if ci_on and cpu_res is not None and cpu_use is not None and cpu_res >= 40 and cpu_res > 2 * max(cpu_use, 1) and avg_node:
                target = max(cpu_use * 1.3, mem_res or 0, mem_use or 0) / 100.0
                need2 = max(1, math.ceil(n_nodes * target / HEADROOM))
                extra = max(0, n_nodes - need2 - spare)
                top = [x for x in nss if (x.get("cpu_res") or 0) > (x.get("cpu_use") or 0)][:5]
                f = E.add("EKS-REQUESTS-ABOVE-USAGE", "rightsizing", "EKS", f"Baixar os requests de CPU no {name}", r, res,
                          desc="Requests reservam capacidade do nó. Quando ficam muito acima do uso, o cluster precisa de mais nós do que a carga pede.",
                          rec=("Ajustar os requests de CPU para perto do p95 de uso de cada deployment, começando pelos namespaces "
                               + (", ".join(x["ns"] for x in top) if top else "com maior diferença") +
                               ". Use o VPA em modo de recomendação para ter os valores por container. Depois, deixe o autoscaler remover os nós que sobrarem."),
                          analysis=(f"Requests de CPU somam {_fmt(cpu_res)}% da capacidade dos nós do {name} e o uso médio é {_fmt(cpu_use)}%. "
                                    + ("Namespaces com maior diferença (requests contra uso, % do nó): "
                                       + "; ".join(f"{x['ns']} {_fmt(x.get('cpu_res'))}% contra {_fmt(x.get('cpu_use'))}%" for x in top) + ". " if top else "")
                                    + (f"Com requests perto do uso, {need2} nós bastam; são {extra} nós além dos já contados no item de capacidade." if extra else
                                       "A redução de nós já está contada no item de capacidade do cluster.")),
                          impl=["kubectl top pods -A --sort-by=cpu",
                                "kubectl get deploy -A -o custom-columns=NS:.metadata.namespace,NOME:.metadata.name,CPU:.spec.template.spec.containers[*].resources.requests.cpu",
                                "# VPA em modo de recomendação (não altera pods)",
                                "apiVersion: autoscaling.k8s.io/v1\nkind: VerticalPodAutoscaler\nmetadata:\n  name: <DEPLOYMENT>-vpa\nspec:\n  targetRef: {apiVersion: apps/v1, kind: Deployment, name: <DEPLOYMENT>}\n  updatePolicy: {updateMode: \"Off\"}"],
                          savings=(extra * avg_node) if extra else None, cost=node_month, conf="MEDIUM", effort="MEDIUM", risk="MEDIUM", iac=True,
                          waf=["COST06-BP03"], finops=["Usage Optimization"], docs=[DOC_CI], pricing_source="referencia")
                fids.append(f["id"])
            if not ci_on and (ngs or nodes):
                f = E.add("EKS-NO-CONTAINER-INSIGHTS", "governance", "EKS", f"Ligar o Container Insights no {name}", r, [{"id": name, "detail": f"{n_nodes} nós"}],
                          desc="Sem Container Insights não dá para comparar requests com uso nem medir memória dos nós.",
                          rec=("Instalar o add-on amazon-cloudwatch-observability pelo IaC do cluster. Ele publica requests, uso de CPU e memória por nó e por "
                               "namespace. As métricas têm custo no CloudWatch; confira a página de preços antes de ligar em todos os ambientes."),
                          analysis=(f"Nenhuma métrica do namespace ContainerInsights encontrada para {name}. Hoje a análise de capacidade usa só a CPU "
                                    f"das instâncias EC2 dos nós ({n_nodes} nós, {_usd(node_month)} por mês)."),
                          impl=[f"aws eks describe-addon --cluster-name {name} --addon-name amazon-cloudwatch-observability --region {r}",
                                "# Terraform",
                                f"resource \"aws_eks_addon\" \"observability\" {{\n  cluster_name = \"{name}\"\n  addon_name   = \"amazon-cloudwatch-observability\"\n}}"],
                          base="LOW", conf="HIGH", effort="LOW", risk="LOW", iac=True, waf=["COST05-BP02"], finops=["Data Ingestion"], docs=[DOC_CI])
                fids.append(f["id"])
            # autoscaler
            if kind == "nenhum" and ngs:
                f = E.add("EKS-NO-AUTOSCALER", "rightsizing", "EKS", f"Instalar Karpenter ou Cluster Autoscaler no {name}", r,
                          [{"id": name, "detail": ", ".join(f"{n['Name']} min {(n.get('Scaling') or {}).get('minSize')} max {(n.get('Scaling') or {}).get('maxSize')}" for n in ngs)}],
                          desc="Sem autoscaler, o número de nós não acompanha a carga. Nós vazios continuam ligados.",
                          rec=(f"Instalar o Karpenter (recomendado para consolidar nós e usar Spot) ou o Cluster Autoscaler no {name}, pelo IaC do cluster. "
                               "Para o Cluster Autoscaler, marque os ASGs com k8s.io/cluster-autoscaler/enabled e k8s.io/cluster-autoscaler/" + name + "."),
                          analysis=(f"Nenhum ASG do {name} tem as tags do Cluster Autoscaler, nenhum nó tem tags karpenter.sh/* e o EKS Auto Mode está desligado. "
                                    f"Nodegroups: " + ", ".join(f"{n['Name']} (desejado {(n.get('Scaling') or {}).get('desiredSize')})" for n in ngs) + "."),
                          impl=[f"aws autoscaling describe-auto-scaling-groups --region {r} --query \"AutoScalingGroups[?Tags[?Key=='eks:cluster-name' && Value=='{name}']].[AutoScalingGroupName,MinSize,DesiredCapacity,MaxSize]\"",
                                "helm repo add karpenter oci://public.ecr.aws/karpenter  # instalação pelo pipeline do cluster"],
                          base="MEDIUM", conf="HIGH", effort="MEDIUM", risk="MEDIUM", iac=True, waf=["COST09-BP02"], finops=["Usage Optimization"],
                          docs=[DOC_KARP, DOC_CAS])
                fids.append(f["id"])
            elif kind == "cluster-autoscaler" and has_acts and launch + term == 0:
                f = E.add("EKS-AUTOSCALER-IDLE", "rightsizing", "EKS", f"Conferir se o Cluster Autoscaler do {name} está rodando", r,
                          [{"id": name, "detail": "sem atividade de escala em 14 dias"}],
                          desc="Os ASGs têm as tags do Cluster Autoscaler, mas não houve nenhuma subida ou descida de nós em 14 dias.",
                          rec=("Verificar o deployment cluster-autoscaler no kube-system: réplicas, logs e permissões do IRSA. Se a carga é realmente estável, "
                               "o próximo passo é rever o tamanho fixo dos nodegroups."),
                          analysis=(f"{len(my_asgs)} ASG(s) do {name} com a tag k8s.io/cluster-autoscaler/enabled e nenhuma atividade de escala de "
                                    "lançamento ou término nos últimos 14 dias (describe-scaling-activities). Resultado aproximado: a confirmação exata pede "
                                    "leitura do deployment no cluster."),
                          impl=["kubectl -n kube-system get deploy cluster-autoscaler",
                                "kubectl -n kube-system logs deploy/cluster-autoscaler --since=24h | grep -i -E 'scale-down|unneeded'",
                                f"aws autoscaling describe-scaling-activities --auto-scaling-group-name <ASG> --region {r} --max-items 20"],
                          base="LOW", conf="LOW", effort="LOW", risk="LOW", iac=True, waf=["COST09-BP02"], finops=["Usage Optimization"], docs=[DOC_CAS])
                fids.append(f["id"])
            if min_eq and kind in ("cluster-autoscaler", "nenhum"):
                f = E.add("EKS-MIN-EQUALS-DESIRED", "rightsizing", "EKS", f"Baixar o mínimo dos nodegroups do {name}", r,
                          [{"id": f"{name}/{n}", "detail": "minSize igual a desiredSize"} for n in min_eq],
                          desc="Com o mínimo igual ao desejado, o autoscaler não consegue tirar nós quando a carga cai.",
                          rec=(f"Baixar minSize de {', '.join(min_eq)} para o menor número que mantém a disponibilidade (por exemplo, um nó por zona em PRD "
                               "e zero ou um em DEV e HML). Confira PodDisruptionBudgets que impeçam esvaziar nós."),
                          analysis=("Nodegroups com minSize igual a desiredSize e maxSize maior: " + ", ".join(
                              f"{n['Name']} ({(n.get('Scaling') or {}).get('minSize')}/{(n.get('Scaling') or {}).get('desiredSize')}/{(n.get('Scaling') or {}).get('maxSize')})"
                              for n in ngs if n["Name"] in min_eq) + " (mínimo, desejado, máximo). PodDisruptionBudget só aparece com leitura no cluster."),
                          impl=["kubectl get pdb -A",
                                f"aws eks describe-nodegroup --cluster-name {name} --nodegroup-name <NODEGROUP> --region {r} --query nodegroup.scalingConfig"],
                          base="LOW", conf="MEDIUM", effort="LOW", risk="LOW", iac=True, waf=["COST09-BP01"], finops=["Usage Optimization"], docs=[DOC_CAS])
                fids.append(f["id"])
            # custo escondido
            hidden = []
            ext = next((x for x in E.findings if x["rule_id"] == "EKS-EXTENDED-SUPPORT" and x["region"] == r and x["resources"] and x["resources"][0]["id"] == name), None)
            if ext:
                hidden.append({"label": "Extended Support do Kubernetes " + str(c.get("Version")), "monthly": ext.get("monthly_savings"),
                               "note": "US$ 0,50 por hora a mais", "finding": ext["id"]})
            k8s_lbs = []
            for x in tagged.get(r, []):
                t = x.get("tags") or {}
                if ":loadbalancer/" in str(x.get("arn")) and (t.get("elbv2.k8s.aws/cluster") == name or f"kubernetes.io/cluster/{name}" in t):
                    k8s_lbs.append(x["arn"])
            if k8s_lbs:
                lbm = 0.0
                for arn in k8s_lbs:
                    typ = "network" if "/net/" in arn else "application"
                    lbm += P.lb_month(typ, r) or 0
                hidden.append({"label": f"{len(k8s_lbs)} load balancers criados por Service ou Ingress", "monthly": round(lbm, 2),
                               "note": "um por Service do tipo LoadBalancer; IngressGroup junta vários num só"})
            pvc = [v for v in ec2.get("volumes", []) if v.get("State") == "available"
                   and any(kk.startswith("kubernetes.io/created-for/pvc") or kk == "ebs.csi.aws.com/cluster" for kk in (v.get("Tags") or {}))]
            if pvc:
                pm = sum(P.ebs_month(v.get("VolumeType"), v.get("Size"), r, v.get("Iops") or 0) or 0 for v in pvc)
                hidden.append({"label": f"{len(pvc)} volumes de PVC soltos", "monthly": round(pm, 2), "note": "PersistentVolume com reclaimPolicy Retain"})
            if c.get("Logging"):
                hidden.append({"label": "Logs do control plane: " + ", ".join(c["Logging"]), "monthly": None, "note": "cobrança por GB ingerido no CloudWatch Logs"})
            out.append({"account_id": R.account, "account_alias": R.alias, "env": R.env, "region": r, "name": name,
                        "version": c.get("Version"), "support": "EXTENDED" if ext else "STANDARD",
                        "nodegroups": [{"name": n["Name"], "types": n.get("InstanceTypes"), "capacity": n.get("CapacityType"),
                                        "min": (n.get("Scaling") or {}).get("minSize"), "desired": (n.get("Scaling") or {}).get("desiredSize"),
                                        "max": (n.get("Scaling") or {}).get("maxSize")} for n in ngs],
                        "node_count": n_nodes, "node_types": types, "node_month": round(node_month, 2),
                        "ci": {"enabled": ci_on, "cpu_res": cpu_res, "mem_res": mem_res, "cpu_use": cpu_use, "mem_use": mem_use},
                        "namespaces": nss[:25],
                        "autoscaler": {"kind": kind, "launch14": launch, "terminate14": term, "has_activity_data": has_acts, "min_eq_desired": min_eq},
                        "spare_nodes": spare, "spare_month": round(spare_month, 2), "hidden": hidden, "findings": fids,
                        "split_cost": None})
    return out


def ecs(E):
    R = E.R
    out = []
    for r, d in R.reg("ecs"):
        tds = d.get("task_definitions", {})
        for s in d.get("services", []):
            key = f"ecs|{s['Cluster']}/{s['Name']}"
            td = tds.get(s.get("TaskDefinition") or "", {})
            out.append({"account_id": R.account, "env": R.env, "region": r, "cluster": s["Cluster"], "service": s["Name"],
                        "launch": s.get("LaunchType") or ("FARGATE" if any("FARGATE" in str(x) for x in s.get("CapacityProviderStrategy", [])) else "EC2"),
                        "desired": s.get("Desired"), "cpu": td.get("cpu"), "memory": td.get("memory"),
                        "cpu_avg": _m(R, r, f"{key}|CPUUtilization|Average"), "cpu_max": _m(R, r, f"{key}|CPUUtilization|Maximum", "max"),
                        "mem_avg": _m(R, r, f"{key}|MemoryUtilization|Average"), "mem_max": _m(R, r, f"{key}|MemoryUtilization|Maximum", "max")})
    return out


def rds_storage(E):
    """Storage alocado muito acima do usado. Reduzir storage do RDS só por Blue/Green (desde 11/2024) ou dump e restore."""
    R = E.R
    for r, d in R.reg("rds"):
        for i in d.get("instances", []):
            eng = (i.get("Engine") or "").lower()
            alloc = i.get("AllocatedStorage") or 0
            if not alloc or eng.startswith("aurora") or "docdb" in eng:
                continue
            free = _m(R, r, f"rds|{i['Id']}|FreeStorageSpace|Minimum", "min")
            if free is None:
                continue
            free_gb = free / (1024 ** 3)
            used = max(0.0, alloc - free_gb)
            if alloc < 200 or free_gb / alloc < 0.6:
                continue
            target = max(20, int(math.ceil(used * 1.4 / 10.0) * 10))
            if target >= alloc:
                continue
            gb_price = P.unit("rds_storage_gp2_gb", r, "storage")
            multi = bool(i.get("MultiAZ"))
            sav = (alloc - target) * gb_price * (2 if multi else 1)
            ver = str(i.get("EngineVersion") or "")
            try:
                major = float(".".join(ver.split(".")[:2])) if eng in ("mysql", "mariadb") else float(ver.split(".")[0])
            except ValueError:
                major = 0
            bg_ok = (eng == "postgres" and major >= 12) or (eng == "mysql" and major >= 5.7) or (eng == "mariadb" and major >= 10.4)
            how = ("por Blue/Green com storage menor no ambiente verde (suportado para PostgreSQL 12+, MySQL 5.7+ e MariaDB 10.4+ desde 11/2024)"
                   if bg_ok else "por dump e restore numa instância nova, porque esta engine e versão não aceitam redução por Blue/Green")
            E.add("RDS-STORAGE-OVERALLOCATED", "storage", "RDS", f"Reduzir o storage do {i['Id']} de {alloc} GiB para {target} GiB", r,
                  [{"id": i["Id"], "detail": f"{alloc} GiB alocados, {used:.0f} GiB usados"}],
                  desc="O RDS cobra o storage alocado, não o usado. A redução só acontece trocando a instância.",
                  rec=f"Reduzir para {target} GiB {how}. Ligue o storage autoscaling com limite máximo para não voltar a superdimensionar.",
                  analysis=(f"{i['Id']} ({i.get('Class')}, {eng} {ver}{', Multi-AZ' if multi else ''}): {alloc} GiB alocados e mínimo de "
                            f"{free_gb:.0f} GiB livres em {R.meta.get('metric_days', 14)} dias (FreeStorageSpace). Uso estimado de {used:.0f} GiB; "
                            f"{target} GiB dão 40% de folga. Diferença de {alloc - target} GiB a US$ {('%.3f' % gb_price).replace('.', ',')} por GB ao mês"
                            + (" em duas zonas." if multi else ".")),
                  impl=[f"aws rds describe-db-instances --db-instance-identifier {i['Id']} --region {r} --query 'DBInstances[0].[AllocatedStorage,MaxAllocatedStorage,StorageType]'",
                        f"aws rds create-blue-green-deployment --blue-green-deployment-name {i['Id']}-storage --source <ARN_DA_INSTANCIA> --target-allocated-storage {target} --region {r}  # executar na GMUD"
                        if bg_ok else "pg_dump/mysqldump para instância nova com o storage alvo, troca de endpoint na janela da GMUD"],
                  savings=sav, cost=alloc * gb_price * (2 if multi else 1), conf="MEDIUM", effort="MEDIUM", risk="MEDIUM",
                  iac=bool(i.get("Tags", {}).get("ManagedBy")), waf=["COST06-BP01"], finops=["Usage Optimization"],
                  docs=["https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/blue-green-deployments-overview.html"])


def ebs_no_io(E):
    """Volume anexado sem nenhuma leitura ou escrita na janela de métricas."""
    R = E.R
    for r, d in R.reg("ec2"):
        inst = {i["InstanceId"]: i for i in d.get("instances", [])}
        rows = []
        for v in d.get("volumes", []):
            if v.get("State") != "in-use":
                continue
            rd_ = R.metric(r, f"ebs|{v['VolumeId']}|VolumeReadOps|Sum")
            wr_ = R.metric(r, f"ebs|{v['VolumeId']}|VolumeWriteOps|Sum")
            if not rd_ or not wr_ or not rd_.get("n") or not wr_.get("n"):
                continue  # sem pontos não dá para afirmar que está parado
            if (rd_.get("sum") or 0) + (wr_.get("sum") or 0) > 0:
                continue
            att = v.get("Attachments") or []
            first = att[0] if att else None
            iid = first if isinstance(first, str) else (first or {}).get("InstanceId") if isinstance(first, dict) else None
            if iid and (inst.get(iid) or {}).get("State") == "stopped":
                continue  # já coberto pela regra de instância parada
            rows.append((v, iid, P.ebs_month(v.get("VolumeType"), v.get("Size"), r, v.get("Iops") or 0) or 0))
        if not rows:
            continue
        tot = sum(x[2] for x in rows)
        E.add("EBS-INUSE-NO-IO", "idle", "EBS", f"{len(rows)} volumes anexados sem leitura nem escrita em {R.meta.get('metric_days', 14)} dias", r,
              [{"id": v["VolumeId"], "detail": f"{v.get('Size')} GiB {v.get('VolumeType')}, anexado a {iid or '?'}"} for v, iid, _ in rows[:50]],
              desc="Volume anexado e sem nenhuma operação de disco. Costuma ser disco de dados de um teste antigo.",
              rec="Confirmar com o dono da instância, criar um snapshot final e desanexar e excluir os volumes pelo IaC ou pela GMUD.",
              analysis=("VolumeReadOps e VolumeWriteOps somam zero na janela para: "
                        + "; ".join(f"{v['VolumeId']} ({v.get('Size')} GiB {v.get('VolumeType')}, {iid})" for v, iid, _ in rows[:8])
                        + f". Custo somado: {_usd(tot)} por mês."),
              impl=[f"aws ec2 describe-volumes --volume-ids {' '.join(v['VolumeId'] for v, _, _ in rows[:5])} --region {r} --query 'Volumes[].[VolumeId,Size,Attachments[0].InstanceId,Attachments[0].Device]'",
                    f"aws ec2 create-snapshot --volume-id <VOLUME> --description 'final antes de excluir' --region {r}  # na janela de mudança"],
              savings=tot, cost=tot, conf="MEDIUM", effort="LOW", risk="MEDIUM", base="LOW",
              waf=["COST02-BP06"], finops=["Usage Optimization"])


def commitments_note(E):
    """Compara Compute SP com EC2 Instance SP no item de compra (página de preços: até 66% contra até 72%)."""
    grav = {f["resources"][0]["id"] for f in E.findings if f["rule_id"] in ("EKS-NODEGROUP-GRAVITON", "EC2-GRAVITON") and f["resources"]}
    for f in E.findings:
        if f["rule_id"] != "COMMIT-SP":
            continue
        st = (getattr(E, "commitments", None) or {}).get("steady", {}).get("ec2", [])
        fams = sorted({(g["type"].split(".")[0], g["region"]) for g in st})
        if grav:
            txt = (" EC2 Instance Savings Plans dão desconto maior (até 72%, contra até 66% do Compute SP, segundo a página de preços da AWS), mas ficam "
                   "presos à família e à região. Como há troca para Graviton recomendada nos mesmos recursos, o Compute SP é a escolha.")
        elif fams:
            txt = (" Alternativa: EC2 Instance Savings Plans para " + ", ".join(f"{a} em {b}" for a, b in fams[:4]) +
                   " dão desconto maior (até 72%, contra até 66% do Compute SP, segundo a página de preços da AWS). Só valem se a família e a região "
                   "não mudarem durante o prazo.")
        else:
            continue
        f["analysis"] = (f.get("analysis") or "") + txt
