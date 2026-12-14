#!/usr/bin/env python3
"""
analyze.py - Etapa 2 da skill aws-finops-audit: motor de regras FinOps deterministico.

Le <execucao>/raw/*.json + meta.json (saida do collect.py) e grava em <execucao>/:
  findings.json        achados (esquema em references/ai-output-schemas.md)
  versions.json        ciclo de vida / EOL / Extended Support
  costs.json           custos normalizados (mensal por servico, regiao, diario, usage types, transferencia, tags)
  commitments.json     Savings Plans / RIs: cobertura, utilizacao, recomendacoes, vencimentos
  inventory.json       contagem de recursos por servico/regiao
  coverage.json        conta, ambiente, ferramentas nativas disponiveis, lacunas de permissao
  wa_auto.json         pre-avaliacao Well-Architected (pilar Custo, COST01..COST11)
  finops_auto.json     pre-avaliacao de maturidade FinOps Framework
  native.json          recomendacoes nativas (Trusted Advisor, Compute Optimizer, Cost Optimization Hub)
  tags.json            recursos que aceitam tags, com e sem tags (politica de tags, Jornada, alocacao estimada)
  workloads.json       capacidade dos clusters EKS e uso dos servicos ECS
  resources.json       ids e configuracao de todos os recursos vistos (usado pelo historico para confirmar correcoes)
  llm_digest.md        resumo compacto para a etapa 3

Uso:
  python3 analyze.py <execucao> [--expected-regions sa-east-1,us-east-1] [--thresholds 1000,300,50]
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pricing as P  # noqa: E402
import playbooks  # noqa: E402
import workloads  # noqa: E402
import cost_views  # noqa: E402
import resource_index  # noqa: E402

TOOL_VERSION = "3.0.0"
SEVS = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]
CATEGORIES = {  # rótulos padronizados (docs/GLOSSARY.md)
    "idle": "Ociosos e órfãos", "rightsizing": "Dimensionamento", "modernization": "Modernização",
    "pricing_model": "Compromissos e Spot", "scheduling": "Agendamento", "storage": "Armazenamento e retenção",
    "data_transfer": "Transferência de dados", "lifecycle": "Versões e EOL", "governance": "Governança e alocação",
    "architecture": "Arquitetura", "hygiene": "Higiene",
}
PATHS = {"iac": "IaC/Pipeline", "gmud": "GMUD", "manual": "Manual"}
HORIZONS = {"quick_win": "0-30 dias", "d30_60": "30-60 dias", "d60_90": "60-90 dias", "backlog": "Backlog"}
NONPROD = {"DEV", "HML", "SANDBOX"}
IAC_TAG_KEYS = ("aws:cloudformation:stack-name", "aws:cloudformation:stack-id", "aws:cdk:path")
IAC_TAG_HINT = re.compile(r"terraform|cdk|cloudformation|pulumi|crossplane|terragrunt|argocd|flux|pipeline|iac|helm|karpenter|eks", re.I)

DOC = {
    "ec2_rightsizing": "https://docs.aws.amazon.com/cost-management/latest/userguide/ce-rightsizing.html",
    "graviton": "https://aws.amazon.com/ec2/graviton/",
    "gp3": "https://aws.amazon.com/ebs/general-purpose/",
    "eks_versions": "https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html",
    "rds_extended": "https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/extended-support.html",
    "os_versions": "https://docs.aws.amazon.com/opensearch-service/latest/developerguide/what-is.html#choosing-version",
    "cache_extended": "https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/extended-support.html",
    "docdb_extended": "https://docs.aws.amazon.com/documentdb/latest/developerguide/extended-support.html",
    "lambda_runtimes": "https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtimes.html",
    "s3_lifecycle": "https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lifecycle-mgmt.html",
    "nat": "https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-pricing.html",
    "vpce_gw": "https://docs.aws.amazon.com/vpc/latest/privatelink/gateway-endpoints.html",
    "ipv4": "https://aws.amazon.com/blogs/aws/new-aws-public-ipv4-address-charge-public-ip-insights/",
    "sp": "https://docs.aws.amazon.com/savingsplans/latest/userguide/what-is-savings-plans.html",
    "spot": "https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/using-spot-instances.html",
    "scheduler": "https://aws.amazon.com/solutions/implementations/instance-scheduler-on-aws/",
    "logs_retention": "https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/Working-with-log-groups-and-streams.html#SettingLogRetention",
    "http_api": "https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-vs-rest.html",
    "valkey": "https://aws.amazon.com/elasticache/pricing/",
    "fargate_spot": "https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-capacity-providers.html",
    "cf_flat": "https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/flat-rate-pricing-plan.html",
    "wa_cost": "https://docs.aws.amazon.com/wellarchitected/latest/cost-optimization-pillar/welcome.html",
    "budgets": "https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html",
    "anomaly": "https://docs.aws.amazon.com/cost-management/latest/userguide/manage-ad.html",
    "acm_pca": "https://aws.amazon.com/private-ca/pricing/",
    "compute_optimizer": "https://docs.aws.amazon.com/compute-optimizer/latest/ug/what-is-compute-optimizer.html",
    "ddb_ondemand": "https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/capacity-mode.html",
    "aurora_io": "https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/Aurora.Overview.StorageReliability.html#aurora-storage-type",
}

# ---------------------------------------------------------------- ciclo de vida (fallback; preferir APIs)
EKS_FALLBACK = {  # versao: (fim suporte padrao, fim suporte estendido) - datas aproximadas, confirmar com describe-cluster-versions
    "1.27": ("2024-07-24", "2025-07-24"), "1.28": ("2024-11-26", "2025-11-26"), "1.29": ("2025-03-23", "2026-03-23"),
    "1.30": ("2025-07-23", "2026-07-23"), "1.31": ("2025-11-26", "2026-11-26"), "1.32": ("2026-03-23", "2027-03-23"),
    "1.33": ("2026-07-29", "2027-07-29"), "1.34": ("2026-12-02", "2027-12-02"), "1.35": ("2027-03-27", "2028-03-27"),
    "1.36": ("2027-07-28", "2028-07-28"),
}
RDS_FALLBACK = {  # (engine, major): (fim padrao, fim estendido)
    ("mysql", "5.7"): ("2024-02-29", None), ("mysql", "8.0"): ("2026-07-31", None), ("mysql", "8.4"): (None, None),
    ("postgres", "11"): ("2024-02-29", "2027-03-31"), ("postgres", "12"): ("2025-02-28", None),
    ("postgres", "13"): ("2026-02-28", None), ("postgres", "14"): ("2027-02-28", None),
    ("aurora-mysql", "5.7"): ("2024-10-31", None), ("aurora-postgresql", "11"): ("2024-02-29", "2027-03-31"),
    ("aurora-postgresql", "12"): ("2025-02-28", None), ("aurora-postgresql", "13"): ("2026-02-28", None),
    ("aurora-postgresql", "14"): ("2027-02-28", None),
}
CACHE_LIFECYCLE = {"4": ("2026-01-31", "2029-01-31"), "5": ("2026-01-31", "2029-01-31"), "6": ("2027-01-31", None)}
DOCDB_LIFECYCLE = {"3.6": ("2026-03-30", "2029-03-30")}
OS_EXTENDED_SINCE_2025 = [("Elasticsearch", r"^(1\.|2\.|5\.[0-6]$|5\.5|6\.[0-7]$)"), ("Elasticsearch", r"^7\.[1-8]$"),
                          ("OpenSearch", r"^1\.[0-2]$"), ("OpenSearch", r"^2\.[3-9]$")]
OS_ANNOUNCED_2026 = [("Elasticsearch", r"^(6\.8|7\.9|7\.10)$"), ("OpenSearch", r"^1\.3$"), ("OpenSearch", r"^2\.1[1-9]$")]
LAMBDA_DEPRECATION = {  # runtime: data de deprecacao (doc AWS Lambda runtimes)
    "python2.7": "2021-07-15", "python3.6": "2022-07-18", "python3.7": "2023-12-04", "python3.8": "2024-10-14",
    "python3.9": "2025-12-15", "python3.10": "2026-10-31", "python3.11": "2027-06-30",
    "nodejs10.x": "2021-07-30", "nodejs12.x": "2023-03-31", "nodejs14.x": "2023-12-04", "nodejs16.x": "2024-06-12",
    "nodejs18.x": "2025-09-01", "nodejs20.x": "2026-04-30", "nodejs22.x": "2027-04-30",
    "java8": "2024-01-08", "go1.x": "2024-01-08", "provided": "2024-01-08", "provided.al2": "2026-07-31",
    "ruby2.7": "2023-12-07", "ruby3.2": "2026-03-31", "ruby3.3": "2027-03-31",
    "dotnet6": "2024-12-20", "dotnet7": "2024-05-14", "dotnet8": "2026-11-10", "dotnetcore3.1": "2023-04-03",
}
LAMBDA_TARGET = {"python": "python3.13", "nodejs": "nodejs22.x", "ruby": "ruby3.4", "dotnet": "dotnet10", "java": "java21",
                 "provided": "provided.al2023", "go1.x": "provided.al2023"}


def lambda_target(rt):
    m = re.match(r"[a-z]+", rt or "")
    fam = m.group(0) if m else ""
    if (rt or "").startswith("go1"):
        fam = "go1.x"
    return LAMBDA_TARGET.get(fam) or "versão suportada"


def parse_dt(v):
    if not v:
        return None
    if isinstance(v, (int, float)):
        try:
            return dt.datetime.fromtimestamp(float(v) / (1000 if v > 1e11 else 1), dt.timezone.utc)
        except (OverflowError, ValueError, OSError):
            return None
    s = str(v).strip()
    if s.isdigit():
        return parse_dt(int(s))
    s = s.replace("Z", "+00:00")
    m = re.match(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(\.\d+)?([+-]\d{2}:?\d{2})?", s)
    try:
        if m:
            base = m.group(1) + "T" + m.group(2) + (m.group(4) or "+00:00")
            if m.group(4) and ":" not in m.group(4):
                base = base[:-2] + ":" + base[-2:]
            return dt.datetime.fromisoformat(base)
        if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            return dt.datetime.fromisoformat(s + "T00:00:00+00:00")
    except ValueError:
        return None
    return None


def jload(path, default):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (FileNotFoundError, ValueError):
        return default


def chain_gb(items, key_src, key_size):
    """Snapshots sao incrementais: estima 1 copia cheia + ~15% por snapshot adicional da mesma origem."""
    by = {}
    for it in items:
        by.setdefault(it.get(key_src) or id(it), []).append(it.get(key_size) or 0)
    return sum(max(v) * (1 + 0.15 * (len(v) - 1)) for v in by.values())


def fmt_usd(v):
    return "n/d" if v is None else f"US$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def iac_managed(tags):
    tags = tags or {}
    if any(k in tags for k in IAC_TAG_KEYS):
        return True
    for k, v in tags.items():
        kl = str(k).lower()
        if kl in ("managedby", "managed-by", "managed_by", "iac", "provisioner", "createdby", "created-by", "created_by",
                  "tool", "deployed-by", "deployedby") and IAC_TAG_HINT.search(str(v)):
            return True
        if kl.startswith("eks:") or kl.startswith("aws:eks") or kl.startswith("karpenter") or kl == "aws:autoscaling:groupname":
            return True
    return False


def name_of(tags, default=""):
    return (tags or {}).get("Name") or default


class Run:
    def __init__(self, rd):
        self.rd = rd
        self.meta = jload(os.path.join(rd, "meta.json"), {})
        self._raw = {}
        self.account = self.meta.get("account_id", "?")
        self.alias = self.meta.get("alias", self.account)
        self.env = self.meta.get("ambiente", "DESCONHECIDO")
        self.regions = self.meta.get("regions", [])
        self.now = parse_dt(self.meta.get("finished")) or dt.datetime.now(dt.timezone.utc)

    def raw(self, name):
        if name not in self._raw:
            self._raw[name] = jload(os.path.join(self.rd, "raw", f"{name}.json"), {})
        return self._raw[name]

    def g(self, name):
        return self.raw(name).get("global") or {}

    def reg(self, name):
        """[(regiao, dados)] para coletores regionais."""
        return [(r, d or {}) for r, d in sorted(self.raw(name).items()) if r != "global"]

    def metric(self, region, key):
        return (self.raw("metrics").get(region) or {}).get(key)

    def has_metrics(self, region):
        return bool(self.raw("metrics").get(region))

    def days(self, v):
        d = parse_dt(v)
        return None if d is None else (self.now - d).total_seconds() / 86400.0

    def days_until(self, v):
        d = parse_dt(v)
        return None if d is None else (d - self.now).total_seconds() / 86400.0


class Engine:
    def __init__(self, run, thresholds):
        self.R = run
        self.th = thresholds
        self.findings = []
        self.versions = []
        self.covered_services = set()

    # ------------------------------------------------------------------ helpers
    def sev_from_savings(self, s):
        if not s or s <= 0:
            return "INFO"
        if s >= self.th[0]:
            return "CRITICAL"
        if s >= self.th[1]:
            return "HIGH"
        if s >= self.th[2]:
            return "MEDIUM"
        return "LOW"

    @staticmethod
    def max_sev(a, b):
        return a if SEVS.index(a) <= SEVS.index(b) else b

    def path(self, scope, iac):
        """Via de execução: IaC/Pipeline (recurso gerenciado por IaC), GMUD (produção) ou Manual (console/CLI)."""
        if iac and scope != "account":
            return "iac"
        if self.R.env == "PRD":
            return "gmud"
        if self.R.env in ("HML", "TOOLS") and scope != "account":
            return "iac"
        return "manual"

    @staticmethod
    def horizon(effort, risk, sev):
        if sev == "INFO":
            return "backlog"
        if effort == "LOW" and risk == "LOW":
            return "quick_win"
        if effort == "HIGH" or risk == "HIGH":
            return "d60_90"
        return "d30_60"

    def add(self, rule, cat, svc, title, region, resources, *, desc, rec, steps=(), savings=None, cost=None,
            base="LOW", conf="MEDIUM", effort="LOW", risk="LOW", scope="resource", iac=None, waf=(), finops=(),
            docs=(), ta=None, evidence=None, verify=None, source="rule", pricing_source="referencia", min_sev=None, avoid=None,
            analysis=None, impl=None):
        res = []
        for r in resources or []:
            if isinstance(r, dict):
                res.append({"id": str(r.get("id")), "name": r.get("name") or "", "detail": r.get("detail") or ""})
            else:
                res.append({"id": str(r), "name": "", "detail": ""})
        if savings is not None:
            savings = round(max(0.0, float(savings)), 2)
        if cost is not None:
            cost = round(max(0.0, float(cost)), 2)
        if avoid is not None:
            avoid = round(max(0.0, float(avoid)), 2)
        if savings is not None and savings <= 0:
            savings = None
        sev = self.max_sev(base, self.sev_from_savings(max(savings or 0, avoid or 0)))
        if min_sev:
            sev = self.max_sev(sev, min_sev)
        if iac is None:
            iac = False
        if scope == "org":
            scope = "account"
        if analysis is None:
            det = "; ".join(x["id"] + (f" ({x['detail']})" if x["detail"] else "") for x in res[:6])
            analysis = f"Recursos analisados ({len(res)}): {det}{' …' if len(res) > 6 else ''}."
            if cost:
                analysis += f" Custo atual estimado do item: {fmt_usd(cost)}/mês."
            if savings:
                analysis += f" Economia estimada com a ação: {fmt_usd(savings)}/mês (base: {pricing_source})."
        key = self.R.account + "|" + (region or "") + "|" + rule + "|" + ",".join(sorted(x["id"] for x in res))
        fid = f"{rule}-{hashlib.sha1(key.encode()).hexdigest()[:8]}"
        self.findings.append({
            "id": fid, "rule_id": rule, "title": title, "description": desc, "service": svc, "category": cat,
            "severity": sev, "account_id": self.R.account, "account_alias": self.R.alias, "env": self.R.env,
            "region": region or "global", "resources": res, "monthly_cost": cost, "monthly_savings": savings, "cost_avoidance": avoid,
            "confidence": conf, "effort": effort, "change_risk": risk,
            "execution_path": self.path(scope, iac), "horizon": self.horizon(effort, risk, sev),
            "recommendation": rec, "analysis": analysis, "steps": list(steps), "verify_cmd": verify, "evidence": evidence,
            "implementation": list(impl) if impl is not None else playbooks.get(rule, region or "global", [x["id"] for x in res],
                                                                                 {"rule_id": rule, "resources": res, "env": self.R.env}),
            "refs": {"waf": list(waf), "finops": list(finops), "docs": list(docs), "trusted_advisor": ta},
            "source": source, "pricing_source": pricing_source if (savings or avoid) else None, "in_total": True,
            "priority": None, "status": "NEW",
        })
        return self.findings[-1]

    def ver(self, svc, region, resource, component, current, status, end_std=None, end_ext=None, target=None,
            extra=None, notes="", source="regra"):
        dl = None
        ref = end_ext if status == "EXTENDED" else end_std
        if ref:
            dl = self.R.days_until(ref)
            dl = None if dl is None else int(round(dl))
        self.versions.append({"account_id": self.R.account, "account_alias": self.R.alias, "env": self.R.env,
                              "region": region, "service": svc, "resource": resource, "component": component,
                              "current": current, "status": status, "end_standard": end_std, "end_extended": end_ext,
                              "days_left": dl, "target": target, "extra_monthly_cost": None if extra is None else round(extra, 2),
                              "notes": notes, "source": source})

    def nonprod(self):
        return self.R.env in NONPROD

    # ================================================================== EC2 / EBS / AMI
    def rules_ec2(self):
        R = self.R
        co_ec2 = set()
        for r, co in R.reg("compute_optimizer"):
            for x in co.get("ec2") or []:
                co_ec2.add(str(x.get("instanceArn", "")).split("/")[-1])
        for r, d in R.reg("ec2"):
            tinfo = d.get("instance_types", {})
            vols = {v["VolumeId"]: v for v in d.get("volumes", [])}
            asg_members = set()
            for rr, a in R.reg("autoscaling"):
                if rr == r:
                    for g in a.get("groups", []):
                        asg_members.update(g.get("Instances", []))
            for i in d.get("instances", []):
                iid, itype, st, tags = i["InstanceId"], i.get("InstanceType"), i.get("State"), i.get("Tags", {})
                nm = name_of(tags)
                iac = iac_managed(tags) or iid in asg_members
                k8s_node = any(k in tags for k in ("eks:cluster-name", "aws:eks:cluster-name", "eks:nodegroup-name", "karpenter.sh/nodepool")) \
                    or any(k.startswith("kubernetes.io/cluster/") for k in tags)
                price = P.ec2_month(itype, r, i.get("PlatformDetails"))
                fam = P.family(itype)
                if st == "stopped":
                    age = None
                    m = re.search(r"\((\d{4}-\d{2}-\d{2}) ", i.get("StateTransitionReason") or "")
                    if m:
                        age = R.days(m.group(1))
                    if age is None or age >= 14:
                        ebs = sum(P.ebs_month(vols[v]["VolumeType"], vols[v]["Size"], r, vols[v].get("Iops") or 0) or 0
                                  for v in i.get("Volumes", []) if v in vols)
                        self.add("EC2-STOPPED-LONG", "idle", "EC2", f"Encerrar {nm or iid} ({itype}), parada há {int(age) if age else '?'} dias", r,
                                 [{"id": iid, "name": nm, "detail": f"{itype}, parada há {int(age) if age else '?'} dias"}],
                                 desc="Instâncias paradas não cobram compute, mas os volumes EBS anexados e IPs elásticos continuam cobrados.",
                                 rec="Confirme com o dono; se não for mais usada, gere AMI/snapshot e encerre. Se for sazonal, documente com tag de TTL.",
                                 steps=["Validar dono (tags Owner/Squad) e último uso", "Criar AMI ou snapshot final", "Encerrar a instância e remover volumes"],
                                 savings=ebs, cost=ebs, effort="LOW", risk="LOW", iac=iac, conf="HIGH",
                                 analysis=(f"{iid} ({itype}, {i.get('PlatformDetails')}) está parada desde {m.group(1) if m else '?'} ({int(age) if age else '?'} dias). "
                                           f"Volumes anexados ainda cobrados: " + ", ".join(f"{v} ({vols[v]['Size']} GiB {vols[v]['VolumeType']})" for v in i.get('Volumes', []) if v in vols)
                                           + f" = {fmt_usd(ebs)}/mês. {'Gerenciada por IaC/ASG: remova no código.' if iac else 'Sem tags de IaC: criada manualmente.'}"),
                                 waf=["COST04-BP02", "COST04-BP03"], finops=["Usage Optimization"], ta="Low Utilization Amazon EC2 Instances",
                                 verify=f"aws ec2 describe-instances --instance-ids {iid} --region {r} --query 'Reservations[].Instances[].[State.Name,StateTransitionReason]'")
                    continue
                if st != "running":
                    continue
                cpu_max = (R.metric(r, f"ec2|{iid}|CPUUtilization|Maximum") or {}).get("max")
                cpu_avg = (R.metric(r, f"ec2|{iid}|CPUUtilization|Average") or {}).get("avg")
                # ocioso por CPU
                if k8s_node:
                    continue  # nos de Kubernetes sao avaliados no nivel do nodegroup/Karpenter (regras EKS-*)
                if cpu_max is not None and cpu_max < 5 and iid not in co_ec2:
                    self.add("EC2-IDLE-CPU", "idle", "EC2", f"Desligar {nm or iid} ({itype}): CPU máxima de {cpu_max:.1f}% em {R.meta.get('metric_days', 14)} dias", r,
                             [{"id": iid, "name": nm, "detail": f"{itype}, CPU máx {cpu_max:.1f}%"}],
                             desc="CPU máxima abaixo de 5% durante toda a janela indica instância sem carga real.",
                             rec="Valide uso de rede/disco e dono. Desligue/encerre, ou consolide em instância menor ou serverless.",
                             steps=["Checar NetworkIn/Out e conexões", "Confirmar com o dono", "Parar por 7 dias (teste do grito) e então encerrar"],
                             savings=price, cost=price, effort="LOW", risk="MEDIUM", iac=iac, conf="MEDIUM",
                             analysis=(f"CloudWatch {R.meta.get('metric_days', 14)} dias: CPUUtilization máxima {cpu_max:.1f}% e média {(cpu_avg or 0):.1f}% em {iid} ({itype}). "
                                       f"Nenhum pico acima de 5% indica ausência de carga; custo on-demand {fmt_usd(price)}/mês. "
                                       f"Lançada há {int(R.days(i.get('LaunchTime')) or 0)} dias{', IP público ' + i['PublicIpAddress'] if i.get('PublicIpAddress') else ''}."),
                             waf=["COST04-BP03", "COST06-BP02"], finops=["Usage Optimization"], ta="Low Utilization Amazon EC2 Instances",
                             docs=[DOC["ec2_rightsizing"]])
                elif (cpu_max is not None and cpu_avg is not None and cpu_max < 40 and cpu_avg < 10 and iid not in co_ec2
                      and P.size(itype) not in ("nano", "micro", "small", "medium")):
                    down = {"xlarge": "large", "2xlarge": "xlarge", "4xlarge": "2xlarge", "8xlarge": "4xlarge", "12xlarge": "8xlarge", "16xlarge": "8xlarge", "large": "medium"}.get(P.size(itype), "large")
                    tgt_rs = f"{fam}.{down}"
                    self.add("EC2-RIGHTSIZE", "rightsizing", "EC2", f"Reduzir {iid} de {itype} para {tgt_rs}", r,
                             [{"id": iid, "name": nm, "detail": f"CPU máx {cpu_max:.0f}% / média {cpu_avg:.0f}% · {itype} → {tgt_rs}"}],
                             analysis=(f"Em {R.meta.get('metric_days', 14)} dias a CPU de {iid} não passou de {cpu_max:.0f}% (média {cpu_avg:.0f}%). Um tamanho abaixo ({tgt_rs}) "
                                       f"teria pico estimado de ~{min(100, cpu_max * 2):.0f}%. Confirme memória (CWAgent mem_used_percent) antes; custo atual {fmt_usd(price)}/mês."),
                             desc="Uso de CPU consistentemente baixo. Reduzir um tamanho corta ~50% do custo da instância.",
                             rec="Reduza um tamanho na mesma família (ou use a recomendação do Compute Optimizer, que considera memória).",
                             steps=["Habilitar métrica de memória (CloudWatch Agent) se não houver", "Testar tamanho menor em HML", "Aplicar via IaC"],
                             savings=(price or 0) * 0.5 if price else None, cost=price, effort="MEDIUM", risk="MEDIUM", iac=iac,
                             waf=["COST06-BP02", "COST06-BP03"], finops=["Usage Optimization"], docs=[DOC["ec2_rightsizing"]])
                # geracao anterior
                cur_gen = (tinfo.get(itype) or {}).get("current_generation")
                prev = (cur_gen is False) or (cur_gen is None and fam in P.EC2_PREVIOUS_GEN)
                if prev:
                    tgt_fam = P.CURRENT_GEN_EQUIV.get(fam)
                    tgt = f"{tgt_fam}.{P.size(itype)}" if tgt_fam else None
                    tp = P.ec2_month(tgt, r, i.get("PlatformDetails")) if tgt else None
                    sv = (price - tp) if (price and tp and tp < price) else (price * 0.10 if price else None)
                    self.add("EC2-PREV-GEN", "modernization", "EC2", f"Trocar {nm or iid} de {itype} (geração anterior) para {tgt or 'geração atual'}", r,
                             [{"id": iid, "name": nm, "detail": f"{itype} → {tgt or 'família atual'}"}],
                             desc="Gerações anteriores custam mais por desempenho e ficam sem novas features (Nitro, ENA Express).",
                             rec=f"Migre para {tgt or 'a geração atual'} (ou Graviton, se a aplicação suportar ARM).",
                             savings=sv, cost=price, effort="MEDIUM", risk="MEDIUM", iac=iac, conf="MEDIUM",
                             waf=["COST05-BP03", "COST10-BP02"], finops=["Architecting & Workload Placement"])
                # graviton
                gtarget = P.GRAVITON_EQUIV.get(fam)
                arch = i.get("Architecture") or ""
                if gtarget and arch != "arm64" and "windows" not in str(i.get("PlatformDetails", "")).lower():
                    tgt = f"{gtarget}.{P.size(itype)}"
                    tp = P.ec2_month(tgt, r)
                    sv = (price - tp) if (price and tp and tp < price) else (price * P.GRAVITON_EC2_SAVINGS if price else None)
                    self.add("EC2-GRAVITON", "modernization", "EC2", f"Migrar {nm or iid} de {itype} para {tgt} (Graviton)", r,
                             [{"id": iid, "name": nm, "detail": f"{itype} → {tgt}"}],
                             desc="Instâncias Graviton entregam até ~40% melhor preço-desempenho; o preço/hora é ~20% menor.",
                             rec=f"Valide a imagem multi-arch (containers/JVM/Python/Node costumam rodar sem mudança) e migre para {tgt}.",
                             steps=["Gerar build multi-arch (docker buildx)", "Testar em HML", "Trocar o tipo via IaC/launch template"],
                             savings=sv, cost=price, effort="MEDIUM", risk="MEDIUM", iac=iac, conf="MEDIUM",
                             waf=["COST06-BP01", "COST05-BP03"], finops=["Architecting & Workload Placement"], docs=[DOC["graviton"]])
                # agendamento em nao produtivo
                if self.nonprod() and iid not in asg_members and not any(k.lower() in ("schedule", "scheduler", "agendamento")
                                                                           for k in tags):
                    self.add("EC2-SCHEDULE-NONPROD", "scheduling", "EC2", f"Agendar {nm or iid} ({itype}) para 08h-20h em dias úteis", r,
                             [{"id": iid, "name": nm, "detail": itype}],
                             desc="Ambientes de desenvolvimento/homologação raramente precisam ficar ligados fora do horário comercial.",
                             rec="Aplique agendamento (ex.: 08h-20h, seg-sex) com Instance Scheduler, EventBridge Scheduler ou tag 'Schedule'.",
                             savings=(price or 0) * P.SCHEDULE_SAVINGS if price else None, cost=price, effort="LOW", risk="LOW", iac=iac,
                             waf=["COST09-BP03", "COST02-BP05"], finops=["Usage Optimization"], docs=[DOC["scheduler"]])
                if i.get("Monitoring") == "enabled" and self.nonprod():
                    self.add("EC2-DETAILED-MONITORING-NONPROD", "hygiene", "CloudWatch", "Monitoramento detalhado ligado em ambiente não produtivo", r,
                             [{"id": iid, "name": nm}], desc="O monitoramento detalhado (1 min) cobra métricas adicionais por instância.",
                             rec="Desative o detailed monitoring fora de produção.", savings=2.1, effort="LOW", iac=iac,
                             waf=["COST02-BP05"], finops=["Usage Optimization"])
            # EBS ------------------------------------------------------
            for v in d.get("volumes", []):
                vid, vt, sz = v["VolumeId"], v.get("VolumeType"), v.get("Size") or 0
                cost = P.ebs_month(vt, sz, r, v.get("Iops") or 0)
                iac = iac_managed(v.get("Tags"))
                if v.get("State") == "available":
                    age = R.days(v.get("CreateTime"))
                    self.add("EBS-UNATTACHED", "idle", "EBS", f"Excluir o volume solto {vid} ({sz} GiB {vt})", r,
                             [{"id": vid, "name": name_of(v.get("Tags")), "detail": f"{sz} GiB {vt}, criado há {int(age or 0)} dias"}],
                             desc="Volumes 'available' não estão em uso por nenhuma instância e seguem cobrados por GB provisionado.",
                             rec="Crie um snapshot (se precisar guardar) e exclua o volume.", savings=cost, cost=cost, conf="HIGH",
                             effort="LOW", risk="LOW", iac=iac, waf=["COST04-BP03"], finops=["Usage Optimization"],
                             ta="Underutilized Amazon EBS Volumes",
                             verify=f"aws ec2 describe-volumes --volume-ids {vid} --region {r} --query 'Volumes[].[State,Attachments]'")
                    continue
                if vt == "gp2":
                    new = P.ebs_month("gp3", sz, r)
                    self.add("EBS-GP2-TO-GP3", "modernization", "EBS", f"Migrar {vid} ({sz} GiB) de gp2 para gp3", r,
                             [{"id": vid, "name": name_of(v.get("Tags")), "detail": f"{sz} GiB"}],
                             desc="gp3 custa ~20% menos por GB que gp2 e tem 3.000 IOPS/125 MB/s de base, independentes do tamanho.",
                             rec="Altere o tipo para gp3 com Elastic Volumes (sem downtime). Ajuste IOPS/throughput se o gp2 era grande.",
                             steps=["aws ec2 modify-volume --volume-type gp3 (via IaC ou GMUD)", "Atualizar o default no módulo IaC/launch template"],
                             savings=(cost - new) if (cost and new) else None, cost=cost, conf="HIGH", effort="LOW", risk="LOW", iac=iac,
                             waf=["COST05-BP03", "COST10-BP02"], finops=["Usage Optimization"], docs=[DOC["gp3"]])
                elif vt == "io1" and (v.get("Iops") or 0) <= 16000:
                    new = P.ebs_month("gp3", sz, r) + max(0, (v.get("Iops") or 0) - 3000) * 0.005 * P.sf(r)
                    self.add("EBS-IO1-REVIEW", "modernization", "EBS", "Volume io1 com IOPS atendidos por gp3/io2", r,
                             [{"id": vid, "detail": f"{sz} GiB, {v.get('Iops')} IOPS"}],
                             desc="Até 16.000 IOPS o gp3 atende com custo bem menor; acima disso, io2 tem mais durabilidade pelo mesmo preço.",
                             rec="Avalie gp3 (IOPS provisionados) ou io2.", savings=(cost - new) if cost and new and new < cost else None,
                             cost=cost, effort="LOW", risk="MEDIUM", iac=iac, waf=["COST06-BP02"], finops=["Usage Optimization"])
            # snapshots ------------------------------------------------
            ami_snaps = {s for im in d.get("images", []) for s in im.get("Snapshots", [])}
            existing_vols = set(vols)
            old_snaps, orphan_snaps = [], []
            for s in d.get("snapshots", []):
                age = R.days(s.get("StartTime")) or 0
                if s["SnapshotId"] in ami_snaps:
                    continue
                if s.get("VolumeId") and s["VolumeId"] not in existing_vols and age > 30:
                    orphan_snaps.append((s, age))
                elif age > 180:
                    old_snaps.append((s, age))
            for lst, rule, title, cat in ((orphan_snaps, "EBS-SNAPSHOT-ORPHAN", "Snapshots EBS cujo volume de origem não existe mais", "idle"),
                                          (old_snaps, "EBS-SNAPSHOT-OLD", "Snapshots EBS com mais de 180 dias", "storage")):
                if not lst:
                    continue
                gb = chain_gb([s for s, _ in lst], "VolumeId", "VolumeSize")
                cost = P.snapshot_month(gb, r)
                self.add(rule, cat, "EBS", f"{title} ({len(lst)})", r,
                         [{"id": s["SnapshotId"], "detail": f"{s.get('VolumeSize')} GiB, {int(a)} dias"} for s, a in lst[:200]],
                         desc="Snapshots são incrementais: a estimativa considera 1 cópia cheia + ~15% por snapshot adicional do mesmo volume. Confirme no Cost Explorer (EBS:SnapshotUsage).",
                         rec="Defina política de retenção (Data Lifecycle Manager / AWS Backup). Exclua o que não tem requisito legal; arquive (Archive tier) o que precisa guardar.",
                         savings=cost * 0.6, cost=cost, conf="LOW", effort="LOW", risk="LOW",
                         waf=["COST04-BP05", "COST04-BP04"], finops=["Usage Optimization"])
            used_amis = {i.get("ImageId") for i in d.get("instances", [])} | {lt.get("ImageId") for lt in d.get("launch_templates", [])}
            old_amis = [im for im in d.get("images", []) if im["ImageId"] not in used_amis and (R.days(im.get("CreationDate")) or 0) > 180]
            if old_amis:
                snaps = {s["SnapshotId"]: s for s in d.get("snapshots", [])}
                gb = sum((snaps.get(sid) or {}).get("VolumeSize") or 0 for im in old_amis for sid in im.get("Snapshots", []))
                cost = P.snapshot_month(gb, r)
                self.add("AMI-UNUSED-OLD", "storage", "EC2", f"AMIs próprias antigas e sem uso ({len(old_amis)})", r,
                         [{"id": im["ImageId"], "name": im.get("Name"), "detail": f"{int(R.days(im.get('CreationDate')) or 0)} dias"} for im in old_amis[:200]],
                         desc="AMIs não usadas por instâncias nem launch templates mantêm snapshots cobrados.",
                         rec="Desregistre as AMIs e exclua os snapshots associados (mantenha as N últimas por pipeline de imagem).",
                         savings=cost * 0.6, cost=cost, conf="LOW", effort="LOW", waf=["COST04-BP02"], finops=["Usage Optimization"])
            # EIP / IPv4 --------------------------------------------------
            free = [a for a in d.get("addresses", []) if not a.get("AssociationId")]
            if free:
                c = len(free) * P.unit("public_ipv4_hour") * P.HOURS
                self.add("EIP-UNASSOCIATED", "idle", "VPC", f"Elastic IPs não associados ({len(free)})", r,
                         [{"id": a.get("AllocationId") or a.get("PublicIp"), "detail": a.get("PublicIp")} for a in free],
                         desc="Cada IPv4 público custa US$ 0,005/h (~US$ 3,65/mês), associado ou não.",
                         rec="Libere os EIPs sem uso (confirme que não há allowlist de parceiros dependente do IP).",
                         savings=c, cost=c, conf="HIGH", effort="LOW", waf=["COST04-BP03"], finops=["Usage Optimization"],
                         ta="Unassociated Elastic IP Addresses", docs=[DOC["ipv4"]])
            pub = [e for e in d.get("enis", []) if e.get("PublicIp") and e.get("IpOwnerId") != "amazon"]
            pub_amz = [e for e in d.get("enis", []) if e.get("PublicIp")]
            if len(pub_amz) >= 10:
                c = len(pub_amz) * P.unit("public_ipv4_hour") * P.HOURS
                self.add("IPV4-PUBLIC-USAGE", "data_transfer", "VPC", f"{len(pub_amz)} IPv4 públicos em uso", r,
                         [{"id": e["NetworkInterfaceId"], "detail": e.get("PublicIp")} for e in pub_amz[:100]],
                         desc="Desde fev/2024 todo IPv4 público é cobrado. Instâncias com IP público direto, NAT e LBs somam.",
                         rec="Remova IP público de instâncias atrás de LB/NAT, use EC2 Instance Connect Endpoint/SSM no lugar de bastion público e avalie IPv6.",
                         savings=c * 0.3, cost=c, conf="LOW", effort="MEDIUM", risk="MEDIUM",
                         waf=["COST08-BP02", "COST05-BP02"], finops=["Architecting & Workload Placement"], docs=[DOC["ipv4"]])
            # NAT --------------------------------------------------------
            subnets = {s["SubnetId"]: s for s in d.get("subnets", [])}
            nats = [n for n in d.get("nat_gateways", []) if n.get("State") == "available"]
            by_vpc = {}
            for n in nats:
                by_vpc.setdefault(n.get("VpcId"), []).append(n)
                b = sum(((R.metric(r, f"nat|{n['NatGatewayId']}|{m}|Sum") or {}).get("sum") or 0)
                        for m in ("BytesInFromSource", "BytesInFromDestination"))
                if R.has_metrics(r) and b < 1e8:
                    c = P.nat_month(r)
                    self.add("NAT-IDLE", "idle", "VPC", f"Remover o NAT Gateway {n['NatGatewayId']} sem tráfego", r,
                             [{"id": n["NatGatewayId"], "name": name_of(n.get("Tags")), "detail": f"{b/1e9:.2f} GB em {R.meta.get('metric_days', 14)} dias"}],
                             desc="NAT Gateway cobra por hora mesmo sem tráfego.", rec="Remova o NAT (e a rota 0.0.0.0/0) se nenhuma sub-rede privada precisar de saída.",
                             savings=c, cost=c, conf="HIGH", effort="LOW", risk="MEDIUM", iac=iac_managed(n.get("Tags")),
                             waf=["COST04-BP03"], finops=["Usage Optimization"], ta="Inactive NAT Gateways")
            vpce_by_vpc = {}
            for e in d.get("vpc_endpoints", []):
                vpce_by_vpc.setdefault(e.get("VpcId"), []).append(e)
            for vpc, lst in by_vpc.items():
                if self.nonprod() and len(lst) > 1:
                    c = (len(lst) - 1) * P.nat_month(r)
                    self.add("NAT-PER-AZ-NONPROD", "architecture", "VPC", f"Reduzir de {len(lst)} para 1 NAT Gateway na {vpc} ({R.env})", r,
                             [{"id": n["NatGatewayId"], "detail": (subnets.get(n.get("SubnetId")) or {}).get("AvailabilityZone", "")} for n in lst],
                             desc="Um NAT por AZ é a prática de alta disponibilidade em produção; em DEV/HML um único NAT costuma bastar.",
                             rec="Use um NAT compartilhado em DEV/HML (aceitando o risco de AZ) ou NAT instance/fck-nat para cargas leves.",
                             savings=c, cost=len(lst) * P.nat_month(r), effort="MEDIUM", risk="MEDIUM",
                             waf=["COST08-BP02", "REL10-BP01"], finops=["Architecting & Workload Placement"], docs=[DOC["nat"]])
                svcs = {e.get("ServiceName", "").split(".")[-1] for e in vpce_by_vpc.get(vpc, []) if e.get("VpcEndpointType") == "Gateway"}
                missing = [x for x in ("s3", "dynamodb") if x not in svcs]
                if missing:
                    gb = sum(((R.metric(r, f"nat|{n['NatGatewayId']}|{m}|Sum") or {}).get("sum") or 0)
                             for n in lst for m in ("BytesInFromSource", "BytesInFromDestination")) / 1e9
                    gb_month = gb * 30.0 / max(1, R.meta.get("metric_days", 14))
                    sv = gb_month * P.unit("nat_gb", r, "network") * 0.3 if gb_month else None
                    self.add("VPC-NO-GATEWAY-ENDPOINT", "data_transfer", "VPC", f"VPC com NAT e sem gateway endpoint para {', '.join(missing).upper()}", r,
                             [{"id": vpc, "detail": f"NAT processou ~{gb_month:,.0f} GB/mês"}],
                             desc="Tráfego para S3/DynamoDB que sai pelo NAT paga processamento (US$/GB). Gateway endpoints são gratuitos.",
                             rec="Crie gateway endpoints de S3 e DynamoDB e associe às route tables privadas. Para ECR/STS/Logs, avalie interface endpoints (cobrados) conforme volume.",
                             savings=sv, conf="LOW", effort="LOW", risk="LOW", waf=["COST08-BP03"], finops=["Usage Optimization"], docs=[DOC["vpce_gw"]])
            ifaces = [e for e in d.get("vpc_endpoints", []) if e.get("VpcEndpointType") == "Interface"]
            if self.nonprod() and ifaces:
                azs = sum(max(1, len(e.get("SubnetIds", []))) for e in ifaces)
                c = azs * P.unit("vpce_interface_az_hour", r) * P.HOURS
                multi = [e for e in ifaces if len(e.get("SubnetIds", [])) > 1]
                if multi and c > 20:
                    sv = sum(len(e["SubnetIds"]) - 1 for e in multi) * P.unit("vpce_interface_az_hour", r) * P.HOURS
                    self.add("VPCE-INTERFACE-MULTI-AZ-NONPROD", "architecture", "VPC", f"Interface endpoints em várias AZs fora de produção ({len(multi)})", r,
                             [{"id": e["VpcEndpointId"], "detail": f"{e.get('ServiceName','').split('.')[-1]} em {len(e['SubnetIds'])} AZs"} for e in multi],
                             desc="Cada AZ de um interface endpoint cobra por hora.", rec="Em DEV/HML, mantenha os endpoints em uma única AZ ou centralize-os numa VPC compartilhada.",
                             savings=sv, cost=c, effort="LOW", risk="MEDIUM", waf=["COST08-BP02"], finops=["Architecting & Workload Placement"])
            for v in d.get("vpn", []):
                if v.get("State") == "available" and v.get("Tunnels") and all(t == "DOWN" for t in v["Tunnels"]):
                    c = P.unit("vpn_hour", r) * P.HOURS
                    self.add("VPN-ALL-TUNNELS-DOWN", "idle", "VPC", "Site-to-Site VPN com todos os túneis DOWN", r, [v["VpnConnectionId"]],
                             desc="A conexão VPN cobra por hora mesmo sem túnel ativo.", rec="Confirme se o parceiro ainda usa; caso contrário, remova.",
                             savings=c, cost=c, effort="LOW", waf=["COST04-BP03"], finops=["Usage Optimization"])
            for e in d.get("client_vpn", []):
                if e.get("Associations") and self.nonprod():
                    c = e["Associations"] * P.unit("client_vpn_assoc_hour", r) * P.HOURS
                    self.add("CLIENT-VPN-ASSOC-NONPROD", "scheduling", "VPC", "Client VPN com subnets associadas 24x7", r,
                             [{"id": e["Id"], "detail": f"{e['Associations']} associações"}],
                             desc="Cada associação de subnet do Client VPN cobra por hora (~US$ 73/mês).",
                             rec="Desassocie fora do horário de uso ou avalie alternativas (SSM, Verified Access).",
                             savings=c * P.SCHEDULE_SAVINGS, cost=c, effort="MEDIUM", waf=["COST09-BP03"], finops=["Usage Optimization"])
            attached = {g for e in d.get("enis", []) for g in e.get("Groups", [])}
            unused = [g for g in d.get("security_groups", []) if g["GroupId"] not in attached and g.get("GroupName") != "default"]
            if unused:
                self.add("SG-UNUSED", "hygiene", "Security Group", f"Security groups sem uso ({len(unused)})", r,
                         [{"id": g["GroupId"], "name": g.get("GroupName")} for g in unused[:300]],
                         desc="SGs não associados a nenhuma ENI não geram custo, mas poluem o inventário e confundem auditorias.",
                         rec="Remova os SGs órfãos (confirme referências cruzadas em outras regras de SG).", base="INFO", effort="LOW",
                         waf=["COST04-BP01", "SEC05-BP01"], finops=["Governance, Policy & Risk"])
            risky = []
            for g in d.get("security_groups", []):
                for p in g.get("Ingress", []):
                    if any(c in ("0.0.0.0/0", "::/0") for c in p.get("Cidrs", [])) and p.get("From") not in (80, 443):
                        risky.append((g, p))
                        break
            if risky:
                self.add("SG-OPEN-WORLD", "architecture", "Security Group", f"Security groups abertos para a internet em portas não web ({len(risky)})", r,
                         [{"id": g["GroupId"], "name": g.get("GroupName"), "detail": f"{p.get('Proto')} {p.get('From')}-{p.get('To')}"} for g, p in risky[:100]],
                         desc="Fora do escopo de custo, mas é risco do pilar Segurança (WA SEC05). Recomenda-se rodar a skill aws-security-audit.",
                         rec="Restrinja a origem (CIDR corporativo, prefix list ou SG) ou remova a regra.", base="MEDIUM", effort="LOW",
                         waf=["SEC05-BP02"], finops=["Governance, Policy & Risk"])

    # ================================================================== ASG
    def rules_asg(self):
        if not self.nonprod():
            return
        for r, a in self.R.reg("autoscaling"):
            ec2 = dict(self.R.reg("ec2")).get(r, {})
            types = {i["InstanceId"]: i for i in ec2.get("instances", [])}
            for g in a.get("groups", []):
                if g.get("Tags", {}).get("eks:cluster-name") or any(k.startswith("k8s.io/cluster-autoscaler") for k in g.get("Tags", {})):
                    continue
                inst = [types[i] for i in g.get("Instances", []) if i in types]
                ondemand = [i for i in inst if i.get("InstanceLifecycle") != "spot"]
                if not ondemand:
                    continue
                c = sum(P.ec2_month(i.get("InstanceType"), r) or 0 for i in ondemand)
                if g.get("OnDemandPct") in (None, 100):
                    self.add("ASG-SPOT-NONPROD", "pricing_model", "EC2 Auto Scaling", "Auto Scaling Group não produtivo 100% on-demand", r,
                             [{"id": g["Name"], "detail": f"{len(ondemand)} instâncias on-demand"}],
                             desc="Spot oferece até 90% de desconto (média ~65%) e é ideal para DEV/HML stateless.",
                             rec="Use MixedInstancesPolicy com várias famílias e capacity-optimized; mantenha base on-demand mínima se necessário.",
                             savings=c * P.SPOT_SAVINGS, cost=c, effort="MEDIUM", risk="MEDIUM", iac=True,
                             waf=["COST07-BP01", "COST07-BP04"], finops=["Rate Optimization"], docs=[DOC["spot"]])
                if g.get("Min", 0) > 0 and g.get("Min") == g.get("Max"):
                    self.add("ASG-STATIC-NONPROD", "scheduling", "EC2 Auto Scaling", "ASG não produtivo com capacidade fixa 24x7", r,
                             [{"id": g["Name"], "detail": f"min=max={g.get('Min')}"}],
                             desc="Capacidade fixa não acompanha a demanda e não desliga à noite.",
                             rec="Crie scheduled actions (desired=0 fora do horário) e políticas de target tracking.",
                             savings=c * P.SCHEDULE_SAVINGS, cost=c, effort="LOW", risk="LOW", iac=True,
                             waf=["COST09-BP03"], finops=["Usage Optimization"])

    # ================================================================== ELB
    def rules_elb(self):
        R = self.R
        for r, d in R.reg("elb"):
            tg_by_lb = {}
            for tg in d.get("target_groups", []):
                for arn in tg.get("LoadBalancerArns", []):
                    tg_by_lb.setdefault(arn, []).append(tg)
            for lb in d.get("load_balancers", []):
                c = P.lb_month(lb.get("Type"), r)
                tgs = tg_by_lb.get(lb["Arn"], [])
                targets = sum(t.get("Targets", 0) for t in tgs)
                key = "RequestCount" if lb.get("Type") == "application" else "NewFlowCount"
                m = R.metric(r, f"elb|{lb['Name']}|{key}|Sum")
                if lb.get("Listeners", 0) == 0 or not tgs or targets == 0:
                    why = "sem listeners" if lb.get("Listeners", 0) == 0 else ("sem target groups" if not tgs else "target groups sem targets")
                    self.add("ELB-NO-TARGETS", "idle", "ELB", f"Excluir o load balancer {lb['Name']} ({why})", r,
                             [{"id": lb["Name"], "detail": f"{lb.get('Type')}, {why}"}],
                             desc="Load balancers cobram por hora (+LCU) mesmo sem backends.", rec="Remova o LB (e o registro DNS) ou reconecte-o ao serviço correto.",
                             savings=c, cost=c, conf="HIGH", effort="LOW", risk="LOW", waf=["COST04-BP03"], finops=["Usage Optimization"],
                             ta="Idle Load Balancers")
                elif m is not None and R.has_metrics(r) and (m.get("sum") or 0) < 100:
                    self.add("ELB-IDLE-TRAFFIC", "idle", "ELB", f"Excluir ou consolidar o load balancer {lb['Name']} (sem tráfego)", r,
                             [{"id": lb["Name"], "detail": f"{lb.get('Type')}, {int(m.get('sum') or 0)} {key} em {R.meta.get('metric_days', 14)} dias"}],
                             desc="Sem requisições na janela analisada.", rec="Confirme o uso; remova ou consolide com outro ALB via regras de host/path.",
                             savings=c, cost=c, effort="LOW", risk="MEDIUM", waf=["COST04-BP03"], finops=["Usage Optimization"], ta="Idle Load Balancers")
            orphan = [t for t in d.get("target_groups", []) if not t.get("LoadBalancerArns")]
            if orphan:
                self.add("TG-ORPHAN", "hygiene", "ELB", f"Target groups não associados a load balancer ({len(orphan)})", r,
                         [{"id": t["Name"], "detail": f"{t.get('Targets')} targets"} for t in orphan[:200]],
                         desc="Target groups soltos não cobram, mas indicam sobra de deploys antigos.", rec="Remova os target groups órfãos.",
                         base="INFO", waf=["COST04-BP02"], finops=["Governance, Policy & Risk"])
            unhealthy = [t for t in d.get("target_groups", []) if t.get("LoadBalancerArns") and t.get("Targets", 0) > 0 and t.get("Healthy", 0) == 0]
            if unhealthy:
                self.add("TG-ALL-UNHEALTHY", "hygiene", "ELB", f"Target groups com todos os targets unhealthy ({len(unhealthy)})", r,
                         [{"id": t["Name"], "detail": f"0/{t.get('Targets')} healthy"} for t in unhealthy],
                         desc="Backends pagos sem atender tráfego (ou aplicação quebrada).", rec="Corrija o health check ou remova o serviço abandonado.",
                         base="MEDIUM", waf=["REL06-BP01", "COST04-BP01"], finops=["Usage Optimization"])
            for lb in d.get("classic", []):
                c = P.lb_month("classic", r)
                if lb.get("Instances", 0) == 0:
                    self.add("CLB-NO-INSTANCES", "idle", "ELB", "Classic Load Balancer sem instâncias", r, [lb["Name"]],
                             desc="CLB sem backends cobra por hora.", rec="Remova o CLB.", savings=c, cost=c, conf="HIGH",
                             waf=["COST04-BP03"], finops=["Usage Optimization"], ta="Idle Load Balancers")
                else:
                    self.add("CLB-LEGACY", "modernization", "ELB", "Classic Load Balancer (legado)", r, [lb["Name"]],
                             desc="O CLB é a geração anterior; ALB/NLB têm melhor preço por capacidade e recursos atuais.",
                             rec="Migre para ALB (HTTP/HTTPS) ou NLB (TCP) usando a ferramenta de migração do console.",
                             savings=c * 0.1, cost=c, effort="MEDIUM", risk="MEDIUM", waf=["COST10-BP02"], finops=["Architecting & Workload Placement"])
            albs = [lb for lb in d.get("load_balancers", []) if lb.get("Type") == "application"]
            if self.nonprod() and len(albs) >= 6:
                keep = max(1, len(albs) // 4)
                c = (len(albs) - keep) * P.lb_month("application", r)
                self.add("ALB-CONSOLIDATE-NONPROD", "architecture", "ELB", f"{len(albs)} ALBs em ambiente não produtivo", r,
                         [{"id": lb["Name"]} for lb in albs],
                         desc="Cada ALB tem custo fixo por hora. Em DEV/HML vários serviços podem compartilhar um ALB com regras de host/path (ou um Ingress compartilhado no EKS).",
                         rec="Consolide ALBs por ambiente/domínio (ex.: IngressGroup do AWS Load Balancer Controller).",
                         savings=c, cost=len(albs) * P.lb_month("application", r), conf="LOW", effort="MEDIUM", risk="MEDIUM",
                         waf=["COST06-BP04"], finops=["Architecting & Workload Placement"])

    # ================================================================== EKS
    def rules_eks(self):
        R = self.R
        for r, d in R.reg("eks"):
            api = {v.get("clusterVersion"): v for v in (d.get("cluster_versions") or [])}
            ec2 = dict(R.reg("ec2")).get(r, {})
            for c in d.get("clusters", []):
                name, ver = c["Name"], c.get("Version")
                v = api.get(ver) or {}
                end_std = (v.get("endOfStandardSupportDate") or "")[:10] or (EKS_FALLBACK.get(ver) or (None, None))[0]
                end_ext = (v.get("endOfExtendedSupportDate") or "")[:10] or (EKS_FALLBACK.get(ver) or (None, None))[1]
                src = "api" if v else "tabela"
                status = (v.get("versionStatus") or v.get("status") or "").upper()
                dstd = R.days_until(end_std)
                in_ext = status == "EXTENDED_SUPPORT" or (not status and dstd is not None and dstd < 0)
                extra = (P.unit("eks_extended_hour") - P.unit("eks_standard_hour")) * P.HOURS
                tags = c.get("Tags", {})
                std_av = sorted([k for k, x in api.items() if "STANDARD" in str(x.get("versionStatus") or x.get("status") or "").upper()],
                                key=lambda v: [int(p) for p in v.split(".")])
                tgt_ver = std_av[-1] if std_av else None
                try:
                    hops = [f"1.{m}" for m in range(int(ver.split(".")[1]) + 1, int(tgt_ver.split(".")[1]) + 1)] if tgt_ver else []
                except (ValueError, AttributeError, IndexError):
                    hops = []
                al2 = [n["Name"] for n in c.get("Nodegroups", []) if str(n.get("AmiType", "")).startswith("AL2_")]
                eks_rec = (f"Subir {name} de {ver} para {tgt_ver or 'a última versão em suporte padrão'}" + (f" em {len(hops)} janela(s) ({ver} → {' → '.join(hops)})" if hops else "")
                           + ", atualizando os add-ons (" + (", ".join(a["Name"] for a in c.get("Addons", [])) or "vpc-cni, coredns, kube-proxy") + ") a cada salto"
                           + (f" e trocando o(s) nodegroup(s) {', '.join(al2)} de AL2 para AL2023 antes (não há AMI AL2 para 1.33+)" if al2 else "")
                           + ". Rode o EKS Upgrade Insights antes de cada salto e defina upgrade_policy STANDARD para não voltar a pagar Extended Support.")
                if in_ext:
                    dext = R.days_until(end_ext)
                    self.ver("EKS", r, name, "Kubernetes", ver, "EXTENDED", end_std, end_ext, target="última em suporte padrão", extra=extra,
                             notes="Cobrança de US$ 0,60/h por cluster (6x o padrão).", source=src)
                    self.add("EKS-EXTENDED-SUPPORT", "lifecycle", "EKS", f"Atualizar o EKS {name} de {ver} (Extended Support, US$ 0,60/h)", r,
                             [{"id": name, "detail": f"v{ver}, fim do suporte estendido {end_ext or '?'}"}],
                             desc="Versões fora do suporte padrão custam US$ 0,60/h por cluster em vez de US$ 0,10/h (~US$ 365/mês a mais). No fim do estendido, o upgrade é automático.",
                             rec=eks_rec,
                             steps=["Rodar EKS Upgrade Insights e checar APIs depreciadas", "Atualizar add-ons (vpc-cni, coredns, kube-proxy)", "Upgrade do control plane via IaC", "Rolar nodegroups/Karpenter"],
                             savings=extra, cost=P.unit("eks_extended_hour") * P.HOURS, conf="HIGH", effort="HIGH", risk="MEDIUM",
                             analysis=(f"{name} roda Kubernetes {ver}; suporte padrão terminou em {end_std} e o estendido vai até {end_ext} (fonte: {src}). "
                                       f"Cobrança atual de control plane: US$ 0,60/h = {fmt_usd(P.unit('eks_extended_hour') * P.HOURS)}/mês (padrão seria {fmt_usd(P.unit('eks_standard_hour') * P.HOURS)}). "
                                       f"Nodegroups: " + (", ".join(f"{n['Name']} ({n.get('AmiType')}, v{n.get('Version')})" for n in c.get('Nodegroups', [])) or "nenhum") +
                                       f". Add-ons: " + (", ".join(f"{a['Name']} {a.get('Version')}" for a in c.get('Addons', [])) or "n/d") + "."),
                             iac=iac_managed(tags), min_sev="CRITICAL" if (dext is not None and dext < 60) else "HIGH",
                             waf=["COST10-BP02", "OPS05-BP10"], finops=["Usage Optimization"], docs=[DOC["eks_versions"]],
                             pricing_source="tabela AWS", verify=f"aws eks describe-cluster --name {name} --region {r} --query cluster.version")
                elif dstd is not None and dstd < 90:
                    self.ver("EKS", r, name, "Kubernetes", ver, "ENDING_SOON", end_std, end_ext, extra=extra, source=src)
                    self.add("EKS-STANDARD-ENDING", "lifecycle", "EKS", f"Suporte padrão do EKS {ver} termina em {int(dstd)} dias", r,
                             [{"id": name, "detail": f"fim do padrão {end_std}"}],
                             desc="Ao entrar em Extended Support o cluster passa a custar US$ 0,60/h.", rec=eks_rec,
                             avoid=extra, conf="HIGH", effort="HIGH", risk="MEDIUM", iac=iac_managed(tags), min_sev="MEDIUM",
                             waf=["COST10-BP02"], finops=["Usage Optimization"], docs=[DOC["eks_versions"]], pricing_source="tabela AWS")
                else:
                    self.ver("EKS", r, name, "Kubernetes", ver, "STANDARD" if end_std else "UNKNOWN", end_std, end_ext, source=src)
                ngs = c.get("Nodegroups", [])
                nodes = [i for i in ec2.get("instances", []) if i.get("State") == "running" and (
                    i.get("Tags", {}).get("eks:cluster-name") == name or f"kubernetes.io/cluster/{name}" in i.get("Tags", {})
                    or i.get("Tags", {}).get("aws:eks:cluster-name") == name)]
                auto_mode = bool((c.get("ComputeConfig") or {}).get("enabled"))
                if not ngs and not c.get("FargateProfiles") and not nodes and not auto_mode:
                    cc = P.unit("eks_standard_hour") * P.HOURS if not in_ext else P.unit("eks_extended_hour") * P.HOURS
                    self.add("EKS-NO-COMPUTE", "idle", "EKS", "Cluster EKS sem nós, Fargate ou Auto Mode", r, [name],
                             desc="Control plane cobrado sem nenhuma capacidade de computação visível (verifique nós self-managed/Karpenter em outras contas).",
                             rec="Se o cluster foi abandonado, remova-o via IaC.", savings=cc, cost=cc, conf="MEDIUM", effort="LOW",
                             risk="MEDIUM", iac=iac_managed(tags), waf=["COST04-BP03"], finops=["Usage Optimization"])
                if len(c.get("Logging", [])) >= 4 and self.nonprod():
                    self.add("EKS-CONTROL-PLANE-LOGS-NONPROD", "storage", "EKS", "Todos os logs do control plane ligados em não produção", r,
                             [{"id": name, "detail": ", ".join(c["Logging"])}],
                             desc="Logs de audit/api/authenticator geram alto volume no CloudWatch Logs (US$ 0,50/GB ingerido).",
                             rec="Em DEV/HML mantenha só 'audit' (ou nenhum) e defina retenção curta.", savings=None, conf="LOW",
                             effort="LOW", iac=iac_managed(tags), waf=["COST02-BP05"], finops=["Usage Optimization"], base="LOW")
                for ng in ngs:
                    sc = ng.get("Scaling") or {}
                    types = ng.get("InstanceTypes") or []
                    it = types[0] if types else None
                    unit_cost = P.ec2_month(it, r) if it else None
                    total = (unit_cost or 0) * (sc.get("desiredSize") or 0) if unit_cost else None
                    res = [{"id": f"{name}/{ng['Name']}", "detail": f"{', '.join(types)} x{sc.get('desiredSize')}"}]
                    if str(ng.get("AmiType", "")).startswith("AL2_"):
                        self.ver("EKS", r, f"{name}/{ng['Name']}", "AMI do nodegroup", ng.get("AmiType"), "DEPRECATED", "2025-11-26",
                                 target="AL2023 ou Bottlerocket", notes="AMIs EKS AL2 sem suporte desde 26/11/2025; AL2 EOL 30/06/2026.")
                        self.add("EKS-NODEGROUP-AL2", "lifecycle", "EKS", "Nodegroup com AMI Amazon Linux 2 (sem suporte)", r, res,
                                 desc="As AMIs otimizadas EKS AL2 deixaram de receber atualizações em 26/11/2025 e não existem para Kubernetes 1.33+.",
                                 rec="Migre para AL2023 ou Bottlerocket (bloqueia upgrades futuros do cluster).", base="MEDIUM",
                                 effort="MEDIUM", risk="MEDIUM", iac=True, waf=["OPS05-BP10", "COST10-BP02"], finops=["Architecting & Workload Placement"])
                    if self.nonprod() and ng.get("CapacityType") == "ON_DEMAND" and total:
                        self.add("EKS-NODEGROUP-SPOT-NONPROD", "pricing_model", "EKS", f"Converter o nodegroup {name}/{ng['Name']} para Spot ({R.env})", r, res,
                                 analysis=f"Nodegroup {name}/{ng['Name']}: capacityType ON_DEMAND, {', '.join(types)}, desired {sc.get('desiredSize')} (min {sc.get('minSize')}, max {sc.get('maxSize')}) = {fmt_usd(total)}/mês. Desconto Spot médio considerado: {int(P.SPOT_SAVINGS * 100)}%.",
                                 desc="Workloads de DEV/HML no Kubernetes toleram bem interrupções Spot.",
                                 rec="Crie nodegroups SPOT com várias famílias (ou Karpenter com capacity-type spot) e mova os workloads stateless.",
                                 savings=total * P.SPOT_SAVINGS, cost=total, effort="MEDIUM", risk="MEDIUM", iac=True,
                                 waf=["COST07-BP01", "COST07-BP04"], finops=["Rate Optimization"], docs=[DOC["spot"]])
                    fam = P.family(it) if it else None
                    if fam in P.GRAVITON_EQUIV and total and "ARM" not in str(ng.get("AmiType", "")):
                        tgt = f"{P.GRAVITON_EQUIV[fam]}.{P.size(it)}"
                        tp = (P.ec2_month(tgt, r) or 0) * (sc.get("desiredSize") or 0)
                        self.add("EKS-NODEGROUP-GRAVITON", "modernization", "EKS", "Nodegroup x86 candidato a Graviton", r, res,
                                 desc="Imagens multi-arch permitem nodegroups ARM ~20% mais baratos.", rec=f"Crie nodegroup {tgt} e migre por nodeSelector/affinity.",
                                 savings=(total - tp) if tp and tp < total else total * 0.2, cost=total, effort="MEDIUM", risk="MEDIUM", iac=True,
                                 waf=["COST06-BP01"], finops=["Architecting & Workload Placement"], docs=[DOC["graviton"]])
                    if self.nonprod() and (sc.get("minSize") or 0) > 0 and total:
                        self.add("EKS-NODEGROUP-SCHEDULE-NONPROD", "scheduling", "EKS", "Nodegroup não produtivo sem escala para zero fora do horário", r, res,
                                 desc="DEV/HML podem escalar nodegroups para 0 à noite e nos fins de semana.",
                                 rec="Use scheduled scaling (EventBridge Scheduler + UpdateNodegroupConfig) ou Karpenter com consolidação e disruption budgets.",
                                 savings=total * P.SCHEDULE_SAVINGS * 0.8, cost=total, effort="MEDIUM", risk="LOW", iac=True,
                                 waf=["COST09-BP03"], finops=["Usage Optimization"])

    # ================================================================== ECS
    def rules_ecs(self):
        R = self.R
        for r, d in R.reg("ecs"):
            tds = d.get("task_definitions", {})
            by_cluster = {}
            for s in d.get("services", []):
                by_cluster.setdefault(s["Cluster"], []).append(s)
                td = tds.get(s.get("TaskDefinition") or "", {})
                fargate = s.get("LaunchType") == "FARGATE" or any(p.get("capacityProvider", "").startswith("FARGATE") for p in s.get("CapacityProviderStrategy", []))
                if not fargate or not s.get("Desired"):
                    continue
                try:
                    vcpu = float(td.get("cpu") or 256) / 1024.0
                    mem = float(td.get("memory") or 512) / 1024.0
                except ValueError:
                    vcpu, mem = 0.25, 0.5
                arm = str((td.get("RuntimePlatform") or {}).get("cpuArchitecture", "X86_64")).upper() == "ARM64"
                spot = any(p.get("capacityProvider") == "FARGATE_SPOT" and (p.get("weight") or 0) > 0 for p in s.get("CapacityProviderStrategy", []))
                cost = P.fargate_month(vcpu, mem, r, arm, s.get("Desired"))
                res = [{"id": f"{s['Cluster']}/{s['Name']}", "detail": f"{vcpu:g} vCPU / {mem:g} GB x{s.get('Desired')}"}]
                if self.nonprod() and not spot:
                    self.add("ECS-FARGATE-SPOT-NONPROD", "pricing_model", "ECS", f"Mover {s['Name']} para FARGATE_SPOT ({R.env})", r, res,
                             analysis=f"Serviço {s['Cluster']}/{s['Name']}: {s.get('Desired')} tasks de {vcpu:g} vCPU/{mem:g} GB em FARGATE on-demand ({'ARM64' if arm else 'X86_64'}) = {fmt_usd(cost)}/mês. Sem capacity provider FARGATE_SPOT na estratégia.",
                             desc="FARGATE_SPOT custa até 70% menos e é adequado para DEV/HML.", rec="Defina capacity provider strategy com FARGATE_SPOT (peso alto) e FARGATE base=1 se necessário.",
                             savings=cost * P.UNIT["fargate_spot_discount"], cost=cost, effort="LOW", risk="LOW", iac=True,
                             waf=["COST07-BP01"], finops=["Rate Optimization"], docs=[DOC["fargate_spot"]])
                if not arm:
                    self.add("ECS-FARGATE-ARM64", "modernization", "ECS", f"Migrar {s['Name']} para Fargate ARM64 (Graviton)", r, res,
                             desc="Fargate ARM64 custa ~20% menos por vCPU/GB.", rec="Publique imagem multi-arch e defina runtimePlatform.cpuArchitecture=ARM64.",
                             savings=cost - P.fargate_month(vcpu, mem, r, True, s.get("Desired")), cost=cost, effort="MEDIUM", risk="MEDIUM", iac=True,
                             waf=["COST06-BP01"], finops=["Architecting & Workload Placement"], docs=[DOC["graviton"]])
                cpu = (R.metric(r, f"ecs|{s['Cluster']}/{s['Name']}|CPUUtilization|Maximum") or {}).get("max")
                memu = (R.metric(r, f"ecs|{s['Cluster']}/{s['Name']}|MemoryUtilization|Maximum") or {}).get("max")
                if cpu is not None and memu is not None and cpu < 30 and memu < 40 and vcpu >= 0.5:
                    self.add("ECS-TASK-RIGHTSIZE", "rightsizing", "ECS", f"Reduzir a task de {s['Name']} de {vcpu:g} vCPU/{mem:g} GB para {vcpu/2:g} vCPU/{mem/2:g} GB", r,
                             [{"id": res[0]["id"], "detail": f"{res[0]['detail']}; CPU máx {cpu:.0f}%, memória máx {memu:.0f}%"}],
                             desc="Pico de CPU < 30% e memória < 40% na janela.", rec="Reduza cpu/memory da task definition pela metade e monitore.",
                             savings=cost * 0.45, cost=cost, effort="LOW", risk="MEDIUM", iac=True,
                             waf=["COST06-BP02", "COST06-BP03"], finops=["Usage Optimization"])
                if self.nonprod():
                    self.add("ECS-SCHEDULE-NONPROD", "scheduling", "ECS", f"Agendar {s['Name']} para desiredCount 0 fora do horário", r, res,
                             desc="Serviços de DEV/HML podem ir a desiredCount=0 fora do horário.",
                             rec="Application Auto Scaling scheduled actions (min/max=0 à noite).", savings=cost * P.SCHEDULE_SAVINGS * (0.3 if not spot else 1),
                             cost=cost, effort="LOW", risk="LOW", iac=True, waf=["COST09-BP03"], finops=["Usage Optimization"])
            for cl in d.get("clusters", []):
                if not by_cluster.get(cl["Name"]) and not cl.get("RunningTasks"):
                    base = "LOW" if cl.get("ContainerInstances") else "INFO"
                    self.add("ECS-EMPTY-CLUSTER", "idle" if cl.get("ContainerInstances") else "hygiene", "ECS", "Cluster ECS sem serviços nem tasks", r,
                             [{"id": cl["Name"], "detail": f"{cl.get('ContainerInstances', 0)} container instances"}],
                             desc="Clusters vazios só custam se houver container instances (EC2) registradas.", rec="Remova o cluster e as instâncias/ASG associados.",
                             base=base, waf=["COST04-BP03"], finops=["Usage Optimization"])
                if self.nonprod() and str(cl.get("Settings", {}).get("containerInsights", "")).lower() in ("enabled", "enhanced"):
                    self.add("ECS-CONTAINER-INSIGHTS-NONPROD", "storage", "CloudWatch", "Container Insights ligado em não produção", r, [cl["Name"]],
                             desc="Container Insights gera métricas customizadas e logs de performance cobrados.", rec="Desligue em DEV ou use só em clusters sob investigação.",
                             base="LOW", effort="LOW", iac=True, waf=["COST02-BP05"], finops=["Usage Optimization"])
            zero = [s for s in d.get("services", []) if s.get("Desired") == 0 and (R.days(s.get("CreatedAt")) or 0) > 30]
            if zero:
                self.add("ECS-SERVICE-DESIRED-ZERO", "hygiene", "ECS", f"Serviços ECS com desiredCount=0 ({len(zero)})", r,
                         [{"id": f"{s['Cluster']}/{s['Name']}"} for s in zero], desc="Serviços parados há tempo costumam deixar ALB/target groups/logs para trás.",
                         rec="Remova os serviços abandonados e os recursos ligados.", base="INFO", waf=["COST04-BP02"], finops=["Usage Optimization"])

    # ================================================================== ECR
    def rules_ecr(self):
        for r, d in self.R.reg("ecr"):
            repos = [x for x in d.get("repositories", []) if not x.get("HasLifecycle")]
            if not repos:
                continue
            gb = sum(x.get("SizeBytes", 0) for x in repos) / 1e9
            cost = gb * P.unit("ecr_storage_gb", r)
            self.add("ECR-NO-LIFECYCLE", "storage", "ECR", f"Repositórios ECR sem lifecycle policy ({len(repos)})", r,
                     [{"id": x["Name"], "detail": f"{x.get('Images')} imagens, {x.get('SizeBytes', 0)/1e9:.1f} GB, {x.get('Untagged', 0)} sem tag"} for x in repos[:200]],
                     desc="Sem lifecycle as imagens se acumulam indefinidamente (US$ 0,10/GB-mês).",
                     rec="Expire imagens sem tag após 7-14 dias e mantenha as últimas N tags por repositório.",
                     savings=cost * 0.6, cost=cost, conf="MEDIUM", effort="LOW", iac=True, waf=["COST04-BP05"], finops=["Usage Optimization"],
                     ta="Amazon ECR Repository Without Lifecycle Policy")

    # ================================================================== RDS / Aurora / DocumentDB
    def _rds_lifecycle(self, engine, version, majors):
        eng = (engine or "").lower()
        parts = (version or "").split(".")
        if eng in ("mysql", "aurora-mysql"):
            major = ".".join(parts[:2])
            if eng == "aurora-mysql":
                m = re.search(r"mysql_aurora\.(\d)", version or "")
                major = {"2": "5.7", "3": "8.0"}.get(m.group(1), major) if m else ("5.7" if (version or "").startswith("5.7") else "8.0")
        elif eng in ("postgres", "aurora-postgresql"):
            major = parts[0]
        else:
            major = ".".join(parts[:2])
        for m in majors or []:
            if m.get("Engine") == eng and str(m.get("MajorEngineVersion")) == str(major):
                std = ext = None
                for lc in m.get("SupportedEngineLifecycles", []):
                    if lc.get("LifecycleSupportName") == "open-source-rds-standard-support":
                        std = str(lc.get("LifecycleSupportEndDate"))[:10]
                    elif lc.get("LifecycleSupportName") == "open-source-rds-extended-support":
                        ext = str(lc.get("LifecycleSupportEndDate"))[:10]
                return major, std, ext, "api"
        std, ext = RDS_FALLBACK.get((eng, major), (None, None))
        return major, std, ext, "tabela"

    @staticmethod
    def _vcpu(cls):
        sz = P.size(cls) or "large"
        if sz in ("micro", "small", "medium"):
            return 2
        return int(P.SIZE_FACTOR.get(sz, 1.0) * 2)

    def rules_rds(self):
        R = self.R
        co = set()
        for r, c in R.reg("compute_optimizer"):
            for x in c.get("rds") or []:
                co.add(str(x.get("resourceArn", "")).split(":")[-1])
        for r, d in R.reg("rds"):
            majors = d.get("major_versions")
            inst_ids = {i["Id"] for i in d.get("instances", [])}
            cl_ids = {c["Id"] for c in d.get("clusters", [])}
            clusters = {c["Id"]: c for c in d.get("clusters", [])}
            seen_cluster_ver = set()
            for i in d.get("instances", []):
                iid, cls, eng = i["Id"], i.get("Class"), (i.get("Engine") or "").lower()
                tags = i.get("Tags", {})
                iac = iac_managed(tags)
                is_docdb = "docdb" in eng
                svc = "DocumentDB" if is_docdb else ("Aurora" if eng.startswith("aurora") else "RDS")
                multi = bool(i.get("MultiAZ")) and not eng.startswith("aurora") and not is_docdb
                cost = P.rds_month(cls, r, multi, eng)
                res = [{"id": iid, "detail": f"{cls} {eng} {i.get('EngineVersion')}{' Multi-AZ' if multi else ''}"}]
                # ciclo de vida
                if is_docdb:
                    major = ".".join((i.get("EngineVersion") or "").split(".")[:2])
                    std, ext = DOCDB_LIFECYCLE.get(major, (None, None))
                    key = (i.get("Cluster"), major)
                    if key not in seen_cluster_ver:
                        seen_cluster_ver.add(key)
                        if std and R.days_until(std) is not None and R.days_until(std) < 0:
                            self.ver("DocumentDB", r, i.get("Cluster") or iid, "engine", major, "EXTENDED", std, ext, target="5.0 ou 8.0",
                                     notes="Prêmio de Extended Support cobrado desde 01/07/2026.")
                            self.add("DOCDB-EXTENDED-SUPPORT", "lifecycle", "DocumentDB", f"Atualizar o DocumentDB {i.get('Cluster') or iid} de {major} para 5.0 (Extended Support pago)", r,
                                     [{"id": i.get("Cluster") or iid, "detail": f"engine {i.get('EngineVersion')}"}],
                                     desc="A versão 3.6 saiu do suporte padrão em 30/03/2026 e o prêmio de Extended Support é cobrado desde 01/07/2026.",
                                     rec="Atualize para DocumentDB 5.0/8.0 (teste compatibilidade de drivers e índices).", base="HIGH",
                                     effort="HIGH", risk="MEDIUM", iac=iac, conf="HIGH", waf=["COST10-BP02"], finops=["Usage Optimization"],
                                     docs=[DOC["docdb_extended"]])
                        else:
                            self.ver("DocumentDB", r, i.get("Cluster") or iid, "engine", major, "STANDARD", std, ext)
                else:
                    major, std, ext, src = self._rds_lifecycle(eng, i.get("EngineVersion"), majors)
                    key = (i.get("Cluster") or iid, major)
                    dstd = R.days_until(std)
                    if key not in seen_cluster_ver:
                        seen_cluster_ver.add(key)
                        members = [x for x in d.get("instances", []) if i.get("Cluster") and x.get("Cluster") == i.get("Cluster")] or [i]
                        vcpus = sum(self._vcpu(x.get("Class")) * (2 if (x.get("MultiAZ") and not eng.startswith("aurora")) else 1) for x in members)
                        yr3 = std and R.days_until(std) is not None and R.days_until(std) < -730
                        rate = P.unit("rds_extended_vcpu_hour_y3" if yr3 else "rds_extended_vcpu_hour_y12", r)
                        extra = vcpus * rate * P.HOURS
                        target = {"mysql": "8.4", "aurora-mysql": "Aurora MySQL 3 (8.0) mais recente", "postgres": "16 ou 17",
                                  "aurora-postgresql": "16 ou 17"}.get(eng)
                        rid = i.get("Cluster") or iid
                        if dstd is not None and dstd < 0 and i.get("EngineLifecycleSupport") != "open-source-rds-extended-support-disabled":
                            self.ver(svc, r, rid, eng, major, "EXTENDED", std, ext, target=target, extra=extra, source=src,
                                     notes="%d vCPU x US$ %s/h (Ano %s)." % (vcpus, ("%.3f" % rate).replace(".", ","), "3" if yr3 else "1-2"))
                            self.add("RDS-EXTENDED-SUPPORT", "lifecycle", svc, f"Atualizar {rid} de {eng} {major} para {target} (Extended Support, {fmt_usd(extra)}/mês)", r,
                                     [{"id": rid, "detail": f"{i.get('EngineVersion')}, {vcpus} vCPU"}],
                                     desc="Versões após o fim do suporte padrão são inscritas automaticamente no RDS Extended Support, cobrado por vCPU-hora (inclusive standby Multi-AZ). No 3º ano o preço dobra.",
                                     rec=f"Upgrade de {rid} de {eng} {major} para {target} via RDS Blue/Green Deployment (switchover em ~1 min), ensaiado antes em HML a partir de snapshot; atualizar parameter group da família nova e validar extensões/drivers.",
                                     analysis=f"{rid} roda {eng} {i.get('EngineVersion')}; o suporte padrão terminou em {std} e a AWS inscreveu o banco no RDS Extended Support. Cobrança: {vcpus} vCPU x US$ {('%.3f' % rate).replace('.', ',')}/vCPU-h x 730 h = {fmt_usd(extra)}/mês" + (" (Multi-AZ conta o standby)" if any(x.get('MultiAZ') for x in members) else "") + (f"; fim do Extended Support em {ext}." if ext else "."),
                                     steps=["Rodar pre-upgrade checks e testar em HML (snapshot restaurado)", "Usar RDS Blue/Green Deployment", "Atualizar parameter groups e drivers"],
                                     savings=extra, cost=extra, conf="HIGH" if src == "api" else "MEDIUM", effort="HIGH", risk="MEDIUM",
                                     iac=iac, min_sev="HIGH", waf=["COST10-BP02", "OPS05-BP10"], finops=["Usage Optimization"],
                                     docs=[DOC["rds_extended"]], pricing_source="tabela AWS")
                        elif dstd is not None and dstd < 120:
                            self.ver(svc, r, rid, eng, major, "ENDING_SOON", std, ext, target=target, extra=extra, source=src)
                            self.add("RDS-STANDARD-ENDING", "lifecycle", svc, f"Atualizar {rid} de {eng} {major} antes de {std} (Extended Support em {int(dstd)} dias)", r,
                                     [{"id": rid}], desc="Após a data, o banco entra em Extended Support pago automaticamente.",
                                     rec=f"Agendar GMUD de upgrade de {rid} para {target} via Blue/Green Deployment antes de {std}; ensaiar em HML primeiro.",
                                     analysis=f"{rid} ({eng} {i.get('EngineVersion')}, {vcpus} vCPU contando standby) entra em Extended Support em {std}. Se não for atualizado, passa a pagar {fmt_usd(extra)}/mês a mais.", avoid=extra, conf="MEDIUM", effort="HIGH", risk="MEDIUM",
                                     iac=iac, min_sev="MEDIUM", waf=["COST10-BP02"], finops=["Usage Optimization"], docs=[DOC["rds_extended"]])
                        else:
                            self.ver(svc, r, rid, eng, major, "STANDARD" if std else "UNKNOWN", std, ext, target=target, source=src)
                if i.get("Status") == "stopped":
                    st = (i.get("AllocatedStorage") or 0) * P.unit("rds_storage_gp2_gb", r, "storage")
                    self.add("RDS-STOPPED", "idle", svc, "Banco parado (storage cobrado; religa sozinho após 7 dias)", r, res,
                             desc="Instâncias RDS paradas continuam pagando storage/backup e voltam a ligar automaticamente após 7 dias.",
                             rec="Se não for usado, gere snapshot final e exclua; se for usado esporadicamente, avalie Aurora Serverless v2 com escala a zero.",
                             savings=st, cost=st, effort="LOW", risk="LOW", iac=iac, waf=["COST04-BP03"], finops=["Usage Optimization"])
                    continue
                if i.get("Status") != "available":
                    continue
                conn = (R.metric(r, f"rds|{iid}|DatabaseConnections|Maximum") or {})
                cpu = (R.metric(r, f"rds|{iid}|CPUUtilization|Maximum") or {}).get("max")
                if R.has_metrics(r) and conn and (conn.get("max") or 0) == 0 and not i.get("ReadReplicaSource"):
                    self.add("RDS-IDLE", "idle", svc, f"Banco {iid} sem nenhuma conexão em {R.meta.get('metric_days', 14)} dias", r, res,
                             analysis=f"DatabaseConnections máximo = 0 durante toda a janela; CPU máx {cpu if cpu is not None else 0:.1f}%. {iid} ({cls}, {eng} {i.get('EngineVersion')}, {i.get('AllocatedStorage')} GiB {i.get('StorageType')}) custa {fmt_usd(cost)}/mês sem uso.",
                             desc="Zero conexões durante toda a janela de métricas.", rec="Confirme com o dono; snapshot final e exclusão (ou parar, em DEV).",
                             savings=cost, cost=cost, conf="MEDIUM", effort="LOW", risk="MEDIUM", iac=iac,
                             waf=["COST04-BP03"], finops=["Usage Optimization"], ta="Amazon RDS Idle DB Instances")
                elif cpu is not None and cpu < 30 and iid not in co and P.size(cls) not in ("micro", "small", "medium"):
                    self.add("RDS-RIGHTSIZE", "rightsizing", svc, f"Reduzir {iid} ({cls}): CPU máxima de {cpu:.0f}%", r,
                             [{"id": iid, "detail": f"{cls}, CPU máx {cpu:.0f}%"}],
                             desc="Pico de CPU baixo em toda a janela. Confira memória (FreeableMemory) e IOPS antes de reduzir.",
                             rec="Reduza uma classe (ex.: 2xlarge → xlarge) na próxima janela de manutenção.",
                             savings=(cost or 0) * 0.5 if cost else None, cost=cost, effort="MEDIUM", risk="MEDIUM", iac=iac,
                             waf=["COST06-BP02"], finops=["Usage Optimization"])
                if multi and self.nonprod():
                    self.add("RDS-MULTIAZ-NONPROD", "architecture", "RDS", f"Desligar Multi-AZ de {iid} ({cls}) em {R.env}", r, res,
                             analysis=f"{iid} ({cls}, {eng} {i.get('EngineVersion')}) mantém um standby síncrono em outra AZ: o custo de instância dobra ({fmt_usd(cost)}/mês no total) e o Extended Support, quando houver, também cobra o standby. Backups automáticos ({i.get('BackupRetention')} dias) seguem cobrindo recuperação em DEV/HML.",
                             desc="Multi-AZ dobra o custo de instância (e de Extended Support).", rec="Desative Multi-AZ em DEV/HML (mantenha backups).",
                             savings=(cost or 0) / 2 if cost else None, cost=cost, conf="HIGH", effort="LOW", risk="LOW", iac=iac,
                             waf=["COST05-BP05", "COST02-BP05"], finops=["Usage Optimization"])
                fam = P.family(cls)
                if fam in P.RDS_PREVIOUS_GEN:
                    self.add("RDS-PREV-GEN", "modernization", svc, "Classe de instância de geração anterior", r, res,
                             desc="Classes antigas custam mais por desempenho e podem ser descontinuadas.", rec="Migre para m7g/r7g/t4g (Graviton) ou m6i/r6i.",
                             savings=(cost or 0) * 0.15 if cost else None, cost=cost, effort="MEDIUM", risk="MEDIUM", iac=iac,
                             waf=["COST10-BP02"], finops=["Architecting & Workload Placement"])
                elif fam in P.RDS_GRAVITON_EQUIV and not is_docdb:
                    tgt = f"{P.RDS_GRAVITON_EQUIV[fam]}.{P.size(cls)}"
                    tp = P.rds_month(tgt, r, multi, eng)
                    self.add("RDS-GRAVITON", "modernization", svc, f"Trocar {iid} de {cls} para {tgt} (Graviton)", r,
                             [{"id": iid, "detail": f"{cls} → {tgt}"}], desc="Classes Graviton custam menos e entregam mais desempenho; a troca não exige mudança de aplicação.",
                             rec=f"Altere a classe para {tgt} numa janela de manutenção.",
                             savings=(cost - tp) if (cost and tp and tp < cost) else (cost or 0) * 0.1, cost=cost, effort="LOW", risk="LOW", iac=iac,
                             waf=["COST06-BP01"], finops=["Architecting & Workload Placement"], docs=[DOC["graviton"]])
                if i.get("StorageType") == "gp2" and (i.get("AllocatedStorage") or 0) >= 400:
                    self.add("RDS-GP2-TO-GP3", "modernization", svc, "Storage gp2 → gp3 (desempenho base maior pelo mesmo preço)", r,
                             [{"id": iid, "detail": f"{i.get('AllocatedStorage')} GiB gp2"}],
                             desc="No RDS o GB de gp3 custa o mesmo que gp2, mas inclui 12.000 IOPS/500 MiB/s base acima de 400 GiB: evita superprovisionar disco para ganhar IOPS.",
                             rec="Migre para gp3 e reavalie se o tamanho alocado era só para IOPS.", base="LOW", effort="LOW", iac=iac,
                             waf=["COST06-BP02"], finops=["Usage Optimization"])
                if self.nonprod() and (i.get("BackupRetention") or 0) > 7:
                    self.add("RDS-BACKUP-RETENTION-NONPROD", "storage", svc, "Retenção de backup longa em não produção", r,
                             [{"id": iid, "detail": f"{i.get('BackupRetention')} dias"}], desc="Backups além do tamanho do banco são cobrados.",
                             rec="Use 1-7 dias em DEV/HML.", base="LOW", iac=iac, waf=["COST04-BP05"], finops=["Usage Optimization"])
                if self.nonprod() and i.get("PerformanceInsights") and (i.get("PIRetention") or 7) > 7:
                    self.add("RDS-PI-LONG-RETENTION-NONPROD", "storage", svc, "Performance Insights com retenção paga em não produção", r,
                             [{"id": iid, "detail": f"{i.get('PIRetention')} dias"}], desc="Retenção além de 7 dias é cobrada por vCPU.",
                             rec="Volte para o nível gratuito (7 dias) fora de produção.", base="LOW", iac=iac, waf=["COST02-BP05"], finops=["Usage Optimization"])
                if self.nonprod() and eng.startswith("aurora") and not (clusters.get(i.get("Cluster") or "") or {}).get("Serverless") and cpu is not None and cpu < 20:
                    self.add("AURORA-SERVERLESS-NONPROD", "architecture", "Aurora", "Aurora provisionado ocioso em não produção", r, res,
                             desc="Aurora Serverless v2 escala até 0 ACU quando ocioso, ideal para DEV/HML intermitentes.",
                             rec="Migre a instância para db.serverless com mínimo 0 (ou 0,5) ACU.", savings=(cost or 0) * 0.5 if cost else None,
                             cost=cost, conf="LOW", effort="MEDIUM", risk="MEDIUM", iac=iac, waf=["COST09-BP03", "COST05-BP03"],
                             finops=["Architecting & Workload Placement"])
            # DocDB em nao prod com varias instancias
            if self.nonprod():
                for c in d.get("clusters", []):
                    if "docdb" in (c.get("Engine") or "") and len(c.get("Members", [])) > 1:
                        mem = [x for x in d.get("instances", []) if x["Id"] in c["Members"]]
                        cc = sum(P.rds_month(x.get("Class"), r, False, "docdb") or 0 for x in mem)
                        per = cc / max(1, len(mem))
                        self.add("DOCDB-REPLICAS-NONPROD", "architecture", "DocumentDB", f"DocumentDB não produtivo com {len(mem)} instâncias", r,
                                 [{"id": c["Id"], "detail": ", ".join(x.get("Class", "") for x in mem)}],
                                 desc="Réplicas servem HA/leitura; em DEV/HML uma instância costuma bastar.", rec="Remova as réplicas fora de produção.",
                                 savings=per * (len(mem) - 1), cost=cc, effort="LOW", risk="LOW", iac=iac_managed(c.get("Tags")),
                                 waf=["COST05-BP05"], finops=["Usage Optimization"])
            # snapshots manuais
            for kind, lst, ids, ref in (("instância", d.get("snapshots", []), inst_ids, "Instance"), ("cluster", d.get("cluster_snapshots", []), cl_ids, "Cluster")):
                old = [s for s in lst if (R.days(s.get("Created")) or 0) > 180]
                orphan = [s for s in lst if s.get(ref) not in ids and (R.days(s.get("Created")) or 0) > 30]
                if orphan:
                    gb = chain_gb(orphan, ref, "SizeGB")
                    c = gb * P.unit("rds_snapshot_gb", r, "storage")
                    self.add("RDS-SNAPSHOT-ORPHAN", "idle", "RDS", f"Snapshots manuais de {kind} que não existe mais ({len(orphan)})", r,
                             [{"id": s["Id"], "detail": f"{s.get('SizeGB')} GiB, {int(R.days(s.get('Created')) or 0)} dias, origem {s.get(ref)}"} for s in orphan[:200]],
                             desc="Snapshots manuais nunca expiram e são cobrados por GB (fora da cota gratuita do backup automático).",
                             rec="Exclua os que não têm requisito de retenção; para guarda longa, exporte para S3 (Parquet) ou use AWS Backup com cold storage.",
                             savings=c, cost=c, conf="MEDIUM", effort="LOW", waf=["COST04-BP05"], finops=["Usage Optimization"])
                rest = [s for s in old if s not in orphan]
                if rest:
                    gb = chain_gb(rest, ref, "SizeGB")
                    c = gb * P.unit("rds_snapshot_gb", r, "storage")
                    self.add("RDS-SNAPSHOT-OLD", "storage", "RDS", f"Snapshots manuais de {kind} com mais de 180 dias ({len(rest)})", r,
                             [{"id": s["Id"], "detail": f"{s.get('SizeGB')} GiB, {int(R.days(s.get('Created')) or 0)} dias"} for s in rest[:200]],
                             desc="Snapshots antigos sem política de retenção.", rec="Aplique política de retenção (AWS Backup) e exclua o excedente.",
                             savings=c * 0.7, cost=c, conf="LOW", effort="LOW", waf=["COST04-BP05"], finops=["Usage Optimization"])

    # ================================================================== ElastiCache
    def rules_elasticache(self):
        R = self.R
        for r, d in R.reg("elasticache"):
            rg_nodes = {}
            for cc in d.get("cache_clusters", []):
                rg_nodes.setdefault(cc.get("ReplicationGroupId") or cc["Id"], []).append(cc)
            seen = set()
            for gid, nodes in rg_nodes.items():
                n0 = nodes[0]
                eng, ver, nt = n0.get("Engine"), n0.get("EngineVersion") or "", n0.get("NodeType")
                count = sum(x.get("Nodes") or 1 for x in nodes)
                cost = P.cache_month(nt, r, count)
                res = [{"id": gid, "detail": f"{eng} {ver}, {nt} x{count}"}]
                major = ver.split(".")[0]
                if eng == "redis" and gid not in seen:
                    seen.add(gid)
                    std, ext = CACHE_LIFECYCLE.get(major, (None, None))
                    dstd = R.days_until(std)
                    if std and dstd is not None and dstd < 0:
                        self.ver("ElastiCache", r, gid, "Redis OSS", ver, "EXTENDED", std, ext, target="Valkey 8 (ou Redis OSS 7)",
                                 notes="Extended Support cobrado desde 01/02/2026; o valor aumenta a cada ano.")
                        self.add("CACHE-EXTENDED-SUPPORT", "lifecycle", "ElastiCache", f"Migrar {gid} de Redis OSS {ver} para Valkey 8 (Extended Support pago)", r, res,
                                 desc="Redis OSS 4 e 5 saíram do suporte padrão em 31/01/2026; o ElastiCache cobra Extended Support desde 01/02/2026 (preço sobe a cada ano até 2029).",
                                 rec="Atualize para Valkey (mais barato) ou Redis OSS 7. O upgrade in-place é suportado.",
                                 savings=None, cost=cost, conf="HIGH", effort="MEDIUM", risk="MEDIUM", min_sev="HIGH",
                                 waf=["COST10-BP02"], finops=["Usage Optimization"], docs=[DOC["cache_extended"]])
                    elif std and dstd is not None and dstd < 120:
                        self.ver("ElastiCache", r, gid, "Redis OSS", ver, "ENDING_SOON", std, ext, target="Valkey 8 (ou Redis OSS 7)")
                        self.add("CACHE-STANDARD-ENDING", "lifecycle", "ElastiCache", f"Migrar {gid} de Redis OSS {ver} para Valkey antes de {std} ({int(dstd)} dias)", r, res,
                                 desc="Após a data a AWS inscreve o cache em Extended Support pago.", rec="Atualize para Valkey ou Redis OSS 7 antes da data.",
                                 conf="HIGH", effort="MEDIUM", risk="MEDIUM", min_sev="HIGH" if dstd < 60 else "MEDIUM",
                                 waf=["COST10-BP02"], finops=["Usage Optimization"], docs=[DOC["cache_extended"]])
                    else:
                        self.ver("ElastiCache", r, gid, "Redis OSS", ver, "STANDARD" if std or major in ("7",) else "UNKNOWN", std, ext)
                elif eng == "valkey":
                    self.ver("ElastiCache", r, gid, "Valkey", ver, "STANDARD")
                if eng == "redis" and cost:
                    self.add("CACHE-VALKEY", "modernization", "ElastiCache", f"Migrar {gid} de Redis OSS {ver} para Valkey 8 (~20% mais barato)", r, res,
                             desc="ElastiCache for Valkey é compatível com Redis OSS e custa ~20% menos (node-based) / ~33% menos (serverless).",
                             rec="Faça upgrade in-place do engine para Valkey (sem troca de endpoint).", savings=cost * P.VALKEY_DISCOUNT_NODE,
                             cost=cost, effort="LOW", risk="MEDIUM", waf=["COST05-BP03", "COST10-BP02"], finops=["Rate Optimization"], docs=[DOC["valkey"]])
                fam = P.family(nt)
                if fam in P.CACHE_GRAVITON_EQUIV and cost:
                    tgt = f"{P.CACHE_GRAVITON_EQUIV[fam]}.{P.size(nt)}"
                    tp = P.cache_month(tgt, r, count)
                    self.add("CACHE-GRAVITON", "modernization", "ElastiCache", f"Trocar os nós de {gid} de {nt} para {tgt}", r,
                             [{"id": gid, "detail": f"{nt} → {tgt}"}], desc="Nós Graviton (m7g/r7g/t4g) custam menos com melhor desempenho.",
                             rec=f"Altere o node type para {tgt}.", savings=(cost - tp) if tp and tp < cost else cost * 0.08, cost=cost,
                             effort="LOW", risk="LOW", waf=["COST06-BP01"], finops=["Architecting & Workload Placement"])
                conns = [(R.metric(r, f"cache|{x['Id']}|CurrConnections|Maximum") or {}).get("max") for x in nodes]
                if R.has_metrics(r) and conns and all(c is not None and c <= 1 for c in conns) and cost:
                    self.add("CACHE-IDLE", "idle", "ElastiCache", "Cache sem conexões de clientes", r, res,
                             desc="No máximo 1 conexão (monitoramento) na janela.", rec="Confirme e remova o cluster.", savings=cost, cost=cost,
                             conf="MEDIUM", effort="LOW", risk="MEDIUM", waf=["COST04-BP03"], finops=["Usage Optimization"])
                if self.nonprod() and len(nodes) > 1 and cost:
                    self.add("CACHE-REPLICAS-NONPROD", "architecture", "ElastiCache", f"Cache não produtivo com {len(nodes)} nós/réplicas", r, res,
                             desc="Réplicas e Multi-AZ raramente são necessárias em DEV/HML.", rec="Reduza para 1 nó (ou ElastiCache Serverless).",
                             savings=cost * (len(nodes) - 1) / len(nodes), cost=cost, effort="LOW", risk="LOW",
                             waf=["COST05-BP05"], finops=["Usage Optimization"])

    # ================================================================== OpenSearch
    def rules_opensearch(self):
        R = self.R
        surcharge_full = R.now >= dt.datetime(2026, 11, 7, tzinfo=dt.timezone.utc)
        for r, d in R.reg("opensearch"):
            for dm in d.get("domains", []):
                if dm.get("Deleted"):
                    continue
                ev = dm.get("EngineVersion") or ""
                kind, num = (ev.split("_", 1) + [""])[:2] if "_" in ev else ("OpenSearch", ev)
                it, n = dm.get("InstanceType"), dm.get("InstanceCount") or 1
                data_cost = P.os_month(it, r, n) or 0
                master_cost = P.os_month(dm.get("MasterType"), r, dm.get("MasterCount") or 0) if dm.get("DedicatedMaster") else 0
                cost = data_cost + (master_cost or 0)
                res = [{"id": dm["Name"], "detail": f"{ev}, {it} x{n}"}]
                ext = any(k == kind and re.match(rx, num) for k, rx in OS_EXTENDED_SINCE_2025)
                ann = any(k == kind and re.match(rx, num) for k, rx in OS_ANNOUNCED_2026)
                if ext:
                    if surcharge_full and not (kind == "Elasticsearch" and num == "5.6"):
                        extra = cost
                        note = "Desde 07/11/2026 o adicional de Extended Support é igual ao preço das instâncias."
                    else:
                        nih = P.os_nih(it) * n + (P.os_nih(dm.get("MasterType")) * (dm.get("MasterCount") or 0) if dm.get("DedicatedMaster") else 0)
                        extra = nih * P.OS_EXTENDED_PER_NIH * P.HOURS
                        note = "US$ 0,0065 por Normalized Instance Hour."
                    self.ver("OpenSearch", r, dm["Name"], kind, num, "EXTENDED", "2025-11-07", None, target="OpenSearch 2.19 ou 3.x", extra=extra, notes=note)
                    self.add("OS-EXTENDED-SUPPORT", "lifecycle", "OpenSearch", f"Atualizar o domínio {dm['Name']} de {kind} {num} (Extended Support)", r, res,
                             analysis=(f"{dm['Name']}: {kind} {num}, {n}× {it}" + (f" + {dm.get('MasterCount')}× {dm.get('MasterType')} (masters)" if dm.get('DedicatedMaster') else "")
                                       + f", EBS {dm.get('EBSType')} {dm.get('EBSSize')} GiB por nó. Instâncias ~{fmt_usd(cost)}/mês; adicional de Extended Support ~{fmt_usd(extra)}/mês. {note}"),
                             desc="O suporte padrão terminou em 07/11/2025. " + note, rec="Faça upgrade in-place (ou blue/green por snapshot) para OpenSearch 2.19+/3.x.",
                             savings=extra, cost=cost + extra, conf="HIGH", effort="HIGH", risk="MEDIUM", min_sev="HIGH",
                             waf=["COST10-BP02"], finops=["Usage Optimization"], docs=[DOC["os_versions"]], pricing_source="tabela AWS")
                elif ann:
                    self.ver("OpenSearch", r, dm["Name"], kind, num, "ANNOUNCED", None, None, target="OpenSearch 2.19 ou 3.x",
                             notes="Datas de fim de suporte anunciadas em ago/2026: confirme na documentação.")
                else:
                    self.ver("OpenSearch", r, dm["Name"], kind, num, "STANDARD")
                fam = P.family(f"{it}") if it else None
                if fam in P.OS_GRAVITON_EQUIV and data_cost:
                    tgt = f"{P.OS_GRAVITON_EQUIV[fam]}.{P.size(it)}.search"
                    tp = P.os_month(tgt, r, n) or 0
                    self.add("OS-GRAVITON", "modernization", "OpenSearch", "Domínio com instâncias x86/antigas (Graviton disponível)", r,
                             [{"id": dm["Name"], "detail": f"{it} → {tgt}"}], desc="Instâncias Graviton (r7g/m7g/c7g) e OR1/OR2 custam menos por desempenho.",
                             rec=f"Troque o tipo para {tgt} (blue/green automático do serviço).", savings=(data_cost - tp) if tp and tp < data_cost else data_cost * 0.1,
                             cost=data_cost, effort="LOW", risk="LOW", waf=["COST06-BP01"], finops=["Architecting & Workload Placement"])
                if dm.get("EBSType") == "gp2":
                    gb = (dm.get("EBSSize") or 0) * n
                    self.add("OS-GP2-TO-GP3", "modernization", "OpenSearch", "Volumes gp2 no OpenSearch (gp3 é ~10% mais barato)", r,
                             [{"id": dm["Name"], "detail": f"{gb} GiB gp2"}], desc="gp3 é mais barato por GB e tem IOPS/throughput base maiores.",
                             rec="Altere o EBS para gp3 na configuração do domínio.", savings=gb * 0.135 * 0.096 * P.sf(r), effort="LOW",
                             waf=["COST10-BP02"], finops=["Usage Optimization"])
                if self.nonprod() and dm.get("DedicatedMaster") and master_cost:
                    self.add("OS-DEDICATED-MASTER-NONPROD", "architecture", "OpenSearch", "Master dedicado em domínio não produtivo", r, res,
                             desc="Masters dedicados são recomendados para produção; em DEV/HML pequenos são custo extra.", rec="Remova os masters dedicados em DEV/HML.",
                             savings=master_cost, cost=master_cost, effort="LOW", risk="LOW", waf=["COST05-BP05"], finops=["Usage Optimization"])
                if self.nonprod() and (dm.get("MultiAZWithStandby") or (dm.get("ZoneAwareness") and n > 1)):
                    self.add("OS-MULTIAZ-NONPROD", "architecture", "OpenSearch", "Domínio não produtivo com Multi-AZ/zone awareness", r, res,
                             desc="Multi-AZ com standby reserva capacidade ociosa.", rec="Use 1 AZ e menos nós em DEV/HML.",
                             savings=data_cost * 0.4 if data_cost else None, cost=data_cost, conf="LOW", effort="LOW",
                             waf=["COST05-BP05"], finops=["Usage Optimization"])
                cpu = (R.metric(r, f"os|{dm['Name']}|CPUUtilization|Maximum") or {}).get("max")
                if cpu is not None and cpu < 15 and data_cost and n > 1:
                    self.add("OS-RIGHTSIZE", "rightsizing", "OpenSearch", "Domínio OpenSearch superdimensionado", r,
                             [{"id": dm["Name"], "detail": f"CPU máx {cpu:.0f}%, {n} nós"}], desc="CPU máxima baixa durante a janela.",
                             rec="Reduza nós ou tamanho (cheque JVM pressure e storage livre antes).", savings=data_cost * 0.3, cost=data_cost,
                             effort="MEDIUM", risk="MEDIUM", waf=["COST06-BP02"], finops=["Usage Optimization"])

    # ================================================================== S3
    def rules_s3(self):
        R = self.R
        for b in R.g("s3").get("buckets", []):
            r = b.get("Region", "us-east-1")
            name = b["Name"]
            sizes = {}
            for st in ("StandardStorage", "StandardIAStorage", "IntelligentTieringFAStorage", "IntelligentTieringIAStorage",
                       "IntelligentTieringAIAStorage", "GlacierInstantRetrievalStorage", "GlacierStorage", "DeepArchiveStorage"):
                m = R.metric(r, f"s3|{name}|BucketSizeBytes:{st}|Average")
                if m and m.get("last") is not None:
                    sizes[st] = m["last"]
            objs = (R.metric(r, f"s3|{name}|NumberOfObjects|Average") or {}).get("last")
            std_gb = sizes.get("StandardStorage", 0) / 1e9
            total_gb = sum(sizes.values()) / 1e9
            rules = b.get("LifecycleRules") or []
            enabled = [x for x in rules if x.get("Status") == "Enabled"]
            iac = iac_managed(b.get("Tags"))
            has_trans = any(x.get("Transitions") for x in enabled) or b.get("IntelligentTieringConfigs")
            std_cost = std_gb * P.unit("s3_standard_gb", r, "storage")
            res = [{"id": name, "detail": f"{total_gb:,.0f} GB ({std_gb:,.0f} GB Standard), {int(objs or 0):,} objetos"}]
            if std_gb >= 100 and not has_trans:
                self.add("S3-NO-TIERING", "storage", "S3", f"Ativar Intelligent-Tiering em {name} ({std_gb:,.0f} GB em Standard)", r, res,
                         desc="Dados acessados raramente pagam preço de Standard. Intelligent-Tiering move automaticamente objetos frios (≥128 KB) com economia de até ~40-68%.",
                         rec="Ative Intelligent-Tiering (lifecycle de transição) ou transições para Standard-IA/Glacier IR conforme o padrão de acesso (use Storage Lens/Storage Class Analysis).",
                         savings=std_cost * 0.3, cost=std_cost, conf="LOW", effort="LOW", risk="LOW", iac=iac,
                         waf=["COST04-BP05", "COST06-BP02"], finops=["Usage Optimization"], docs=[DOC["s3_lifecycle"]])
            if b.get("Versioning") == "Enabled" and not any(x.get("NoncurrentVersionExpiration") or x.get("NoncurrentVersionTransitions") for x in enabled):
                self.add("S3-VERSIONING-NO-EXPIRATION", "storage", "S3", "Versionamento ativo sem expiração de versões antigas", r, res,
                         desc="Cada sobrescrita/exclusão mantém a versão anterior cobrada para sempre.",
                         rec="Adicione NoncurrentVersionExpiration (ex.: 30-90 dias) e limpeza de delete markers expirados.",
                         savings=std_cost * 0.15 if std_cost else None, cost=None, conf="LOW", effort="LOW", base="LOW", iac=iac,
                         waf=["COST04-BP05"], finops=["Usage Optimization"], docs=[DOC["s3_lifecycle"]])
            if not any(x.get("AbortIncompleteMultipartUpload") for x in enabled) and total_gb >= 1:
                self.add("S3-NO-MPU-ABORT", "storage", "S3", "Sem regra para abortar multipart uploads incompletos", r, res,
                         desc="Partes de uploads interrompidos ficam invisíveis na listagem e são cobradas.",
                         rec="Adicione AbortIncompleteMultipartUpload (7 dias) em todos os buckets (política padrão no módulo IaC).",
                         base="LOW", effort="LOW", iac=iac, waf=["COST04-BP05"], finops=["Usage Optimization"],
                         ta="Amazon S3 Incomplete Multipart Upload Abort Configuration")
            if objs is not None and objs == 0 and (R.days(b.get("CreationDate")) or 0) > 30:
                self.add("S3-EMPTY-BUCKET", "hygiene", "S3", "Bucket vazio", r, [name], desc="Bucket sem objetos há mais de 30 dias.",
                         rec="Remova se não tiver uso (cuidado com nomes reservados por integrações).", base="INFO", iac=iac,
                         waf=["COST04-BP02"], finops=["Governance, Policy & Risk"])

    # ================================================================== CloudFront
    def rules_cloudfront(self):
        R = self.R
        dists = R.g("cloudfront").get("distributions", [])
        for d in dists:
            res = [{"id": d["Id"], "name": ", ".join(d.get("Aliases") or [])[:80], "detail": d.get("DomainName")}]
            if d.get("Enabled") is False:
                self.add("CF-DISABLED", "hygiene", "CloudFront", "Distribuição CloudFront desabilitada", "global", res,
                         desc="Distribuições desabilitadas não cobram tráfego, mas mantêm configuração e certificados.", rec="Exclua se não houver plano de reativar.",
                         base="INFO", waf=["COST04-BP02"], finops=["Governance, Policy & Risk"])
                continue
            req = R.metric("us-east-1", f"cf|{d['Id']}|Requests|Sum")
            if req is not None and R.has_metrics("us-east-1") and (req.get("sum") or 0) < 100:
                self.add("CF-IDLE", "idle", "CloudFront", "Distribuição sem requisições no período", "global", res,
                         desc="Sem tráfego relevante na janela.", rec="Desabilite e exclua (remova também o registro DNS).", base="LOW",
                         waf=["COST04-BP03"], finops=["Usage Optimization"])
            if d.get("Compress") is False:
                gb = ((R.metric("us-east-1", f"cf|{d['Id']}|BytesDownloaded|Sum") or {}).get("sum") or 0) / 1e9
                gb_m = gb * 30 / max(1, R.meta.get("metric_days", 14))
                self.add("CF-NO-COMPRESSION", "data_transfer", "CloudFront", "Compressão automática desligada", "global",
                         [{"id": d["Id"], "detail": f"~{gb_m:,.0f} GB/mês servidos"}],
                         desc="Gzip/Brotli reduz 60-80% do volume de texto (HTML/JS/CSS/JSON) e, com isso, o custo de transferência.",
                         rec="Ative 'Compress objects automatically' e use cache policy com suporte a Brotli/Gzip.",
                         savings=gb_m * 0.085 * 0.3 if gb_m else None, conf="LOW", effort="LOW", base="LOW",
                         waf=["COST08-BP02"], finops=["Usage Optimization"])
            if d.get("CachePolicyId") == "4135ea2d-6df8-44a3-9df3-4b5a84be39ad":
                self.add("CF-CACHING-DISABLED", "architecture", "CloudFront", "Comportamento padrão com CachingDisabled", "global", res,
                         desc="Sem cache, todas as requisições vão à origem (mais custo de origem e latência).",
                         rec="Use CachingOptimized para estáticos e cache por path/headers mínimos para APIs.", base="LOW",
                         waf=["COST08-BP03", "PERF03-BP01"], finops=["Architecting & Workload Placement"])
        if dists:
            self.add("CF-FLAT-RATE-EVAL", "pricing_model", "CloudFront", f"Avaliar planos flat-rate do CloudFront ({len(dists)} distribuições)", "global",
                     [{"id": d["Id"]} for d in dists[:50]],
                     desc="Desde nov/2025 o CloudFront tem planos mensais sem cobrança excedente (Free, Pro US$ 15, Business US$ 200, Premium US$ 1.000) que incluem WAF, DDoS, Route 53 e logs.",
                     rec="Compare o gasto atual de CloudFront+WAF+Route 53 por distribuição com o plano equivalente (o console mostra o histórico vs. franquias).",
                     base="INFO", effort="LOW", waf=["COST07-BP01"], finops=["Rate Optimization"], docs=[DOC["cf_flat"]])

    # ================================================================== SQS / SNS
    def rules_messaging(self):
        R = self.R
        for r, d in R.reg("sqs"):
            idle, shortp, nodlq = [], [], []
            for q in d.get("queues", []):
                sent = (R.metric(r, f"sqs|{q['Name']}|NumberOfMessagesSent|Sum") or {}).get("sum")
                empty = (R.metric(r, f"sqs|{q['Name']}|NumberOfEmptyReceives|Sum") or {}).get("sum") or 0
                if R.has_metrics(r) and (sent or 0) == 0 and q.get("Messages", 0) == 0 and not q.get("IsDLQ"):
                    idle.append((q, empty))
                if q.get("WaitTime", 0) == 0 and empty > 1e5:
                    shortp.append((q, empty))
                if not q.get("RedrivePolicy") and not q.get("IsDLQ"):
                    nodlq.append(q)
            if idle:
                self.add("SQS-IDLE", "hygiene", "SQS", f"Filas SQS sem mensagens no período ({len(idle)})", r,
                         [{"id": q["Name"], "detail": f"{int(e):,} receives vazios"} for q, e in idle[:200]],
                         desc="Filas sem envio não custam por si, mas consumidores fazendo polling geram cobrança por requisição.",
                         rec="Remova filas abandonadas e seus consumidores.", base="INFO", waf=["COST04-BP02"], finops=["Usage Optimization"])
            if shortp:
                reqs = sum(e for _, e in shortp) * 30 / max(1, R.meta.get("metric_days", 14))
                self.add("SQS-SHORT-POLLING", "rightsizing", "SQS", f"Filas com short polling e muitos receives vazios ({len(shortp)})", r,
                         [{"id": q["Name"], "detail": f"{int(e):,} receives vazios"} for q, e in shortp],
                         desc="Short polling (WaitTimeSeconds=0) gera chamadas vazias cobradas.", rec="Configure ReceiveMessageWaitTimeSeconds=20 (long polling).",
                         savings=reqs / 1e6 * 0.40 * 0.9, conf="MEDIUM", effort="LOW", waf=["COST06-BP02"], finops=["Usage Optimization"])
            if nodlq:
                self.add("SQS-NO-DLQ", "architecture", "SQS", f"Filas sem DLQ ({len(nodlq)})", r, [q["Name"] for q in nodlq[:200]],
                         desc="Sem DLQ, mensagens venenosas são reprocessadas indefinidamente (custo de requisições e de compute).",
                         rec="Configure redrive policy com maxReceiveCount e alarme na DLQ.", base="INFO",
                         waf=["REL05-BP02", "COST06-BP02"], finops=["Architecting & Workload Placement"])
        for r, d in R.reg("sns"):
            nosub = [t for t in d.get("topics", []) if t.get("Confirmed", 0) == 0]
            pend = [t for t in d.get("topics", []) if t.get("Pending", 0) > 0]
            idle = [t for t in d.get("topics", []) if R.has_metrics(r) and ((R.metric(r, f"sns|{t['Name']}|NumberOfMessagesPublished|Sum") or {}).get("sum") or 0) == 0]
            if nosub:
                self.add("SNS-NO-SUBSCRIPTIONS", "hygiene", "SNS", f"Tópicos SNS sem assinaturas confirmadas ({len(nosub)})", r,
                         [t["Name"] for t in nosub[:200]], desc="Mensagens publicadas nesses tópicos não chegam a ninguém.",
                         rec="Remova os tópicos órfãos ou corrija as assinaturas.", base="INFO", waf=["COST04-BP02"], finops=["Usage Optimization"])
            if pend:
                self.add("SNS-PENDING-SUBSCRIPTIONS", "hygiene", "SNS", f"Assinaturas SNS pendentes de confirmação ({len(pend)})", r,
                         [{"id": t["Name"], "detail": f"{t['Pending']} pendentes"} for t in pend], desc="Alertas que ninguém recebe.",
                         rec="Confirme ou remova as assinaturas.", base="INFO", waf=["OPS08-BP04"], finops=["Governance, Policy & Risk"])
            idle = [t for t in idle if t not in nosub]
            if idle:
                self.add("SNS-IDLE", "hygiene", "SNS", f"Tópicos SNS sem publicações no período ({len(idle)})", r,
                         [t["Name"] for t in idle[:200]], desc="Tópicos sem uso.", rec="Revise e remova os abandonados.", base="INFO",
                         waf=["COST04-BP02"], finops=["Usage Optimization"])

    # ================================================================== Route 53
    def rules_route53(self):
        R = self.R
        g = R.g("route53")
        lb_dns = set()
        for r, d in R.reg("elb"):
            lb_dns |= {(lb.get("DNSName") or "").lower().rstrip(".") for lb in d.get("load_balancers", [])}
            lb_dns |= {(lb.get("DNSName") or "").lower().rstrip(".") for lb in d.get("classic", [])}
        cf_dns = {(d.get("DomainName") or "").lower() for d in R.g("cloudfront").get("distributions", [])}
        used_hc = set()
        empty, dangling = [], []
        for z in g.get("zones", []):
            recs = z.get("Records", [])
            used_hc |= {x.get("HealthCheckId") for x in recs if x.get("HealthCheckId")}
            if (z.get("ResourceRecordSetCount") or len(recs)) <= 2:
                empty.append(z)
            for x in recs:
                tgt = (x.get("AliasTarget") or "").lower().rstrip(".")
                tgt = re.sub(r"^dualstack\.", "", tgt)
                if tgt.endswith(".elb.amazonaws.com") and lb_dns and tgt not in lb_dns:
                    dangling.append((z, x, tgt))
                elif tgt.endswith(".cloudfront.net") and cf_dns and tgt not in cf_dns:
                    dangling.append((z, x, tgt))
        if empty:
            c = len(empty) * P.unit("r53_zone")
            self.add("R53-EMPTY-ZONE", "idle", "Route 53", f"Hosted zones sem registros além de NS/SOA ({len(empty)})", "global",
                     [{"id": z["Id"], "name": z.get("Name"), "detail": "privada" if z.get("Private") else "pública"} for z in empty],
                     desc="Cada hosted zone custa US$ 0,50/mês.", rec="Exclua zonas sem uso.", savings=c, cost=c, conf="HIGH",
                     waf=["COST04-BP03"], finops=["Usage Optimization"])
        if dangling:
            self.add("R53-DANGLING-ALIAS", "hygiene", "Route 53", f"Registros alias apontando para LB/CloudFront inexistentes nesta conta ({len(dangling)})", "global",
                     [{"id": f"{x.get('Name')} ({x.get('Type')})", "detail": t} for z, x, t in dangling[:200]],
                     desc="Pode ser recurso de outra conta (verifique). Se o destino foi removido, o registro é lixo e pode virar risco de subdomain takeover.",
                     rec="Confirme o dono do destino e remova registros órfãos.", base="MEDIUM", conf="LOW",
                     waf=["SEC06-BP01", "COST04-BP02"], finops=["Governance, Policy & Risk"])
        hcs = [h for h in g.get("health_checks", []) if h.get("Id") not in used_hc]
        if hcs:
            c = len(hcs) * P.unit("r53_health_check")
            self.add("R53-HEALTHCHECK-UNUSED", "idle", "Route 53", f"Health checks não referenciados por registros ({len(hcs)})", "global",
                     [h.get("Id") for h in hcs[:200]], desc="Health checks são cobrados mensalmente (mais caros para endpoints fora da AWS).",
                     rec="Remova os que não alimentam failover nem alarmes.", savings=c, cost=c, conf="MEDIUM",
                     waf=["COST04-BP03"], finops=["Usage Optimization"])
        for r, d in R.reg("governance"):
            for e in d.get("resolver_endpoints", []):
                c = (e.get("IpCount") or 2) * P.unit("r53_resolver_eni_hour", r) * P.HOURS
                if self.nonprod():
                    self.add("R53-RESOLVER-ENDPOINT-NONPROD", "architecture", "Route 53", "Route 53 Resolver endpoint em ambiente não produtivo", r,
                             [{"id": e["Id"], "detail": f"{e.get('Direction')}, {e.get('IpCount')} ENIs"}],
                             desc="Cada ENI de Resolver endpoint custa US$ 0,125/h (~US$ 91/mês).",
                             rec="Centralize endpoints numa conta de rede (compartilhados via RAM) em vez de um por conta/ambiente.",
                             savings=c * 0.5, cost=c, conf="LOW", effort="MEDIUM", risk="MEDIUM", scope="org",
                             waf=["COST06-BP04"], finops=["Architecting & Workload Placement"])

    # ================================================================== API Gateway
    def rules_apigw(self):
        R = self.R
        for r, d in R.reg("apigateway"):
            for a in d.get("rest_apis", []):
                cnt = (R.metric(r, f"apigw|{a['Id']}|Count|Sum") or {}).get("sum")
                res = [{"id": a["Id"], "name": a.get("Name")}]
                if R.has_metrics(r) and (cnt or 0) == 0 and (R.days(a.get("CreatedDate")) or 99) > 30:
                    self.add("APIGW-IDLE", "hygiene", "API Gateway", "API REST sem chamadas no período", r, res,
                             desc="Sem requisições na janela.", rec="Remova APIs/stages abandonados.", base="INFO",
                             waf=["COST04-BP02"], finops=["Usage Optimization"])
                for s in a.get("Stages", []):
                    if s.get("CacheEnabled"):
                        c = P.APIGW_CACHE_HOUR.get(str(s.get("CacheSize")), 0.02) * P.HOURS * P.rf(r)
                        if self.nonprod():
                            self.add("APIGW-CACHE-NONPROD", "idle", "API Gateway", "Cache de API Gateway ligado em não produção", r,
                                     [{"id": f"{a['Id']}/{s.get('Name')}", "name": a.get("Name"), "detail": f"{s.get('CacheSize')} GB"}],
                                     desc="O cache do API Gateway REST é cobrado por hora conforme o tamanho.", rec="Desligue o cache fora de produção.",
                                     savings=c, cost=c, conf="HIGH", effort="LOW", waf=["COST02-BP05"], finops=["Usage Optimization"])
                    for lg in s.get("Logging", []):
                        if lg.get("dataTrace") and R.env == "PRD":
                            self.add("APIGW-FULL-REQUEST-LOGGING", "storage", "API Gateway", "Logs completos de request/response em produção", r,
                                     [{"id": f"{a['Id']}/{s.get('Name')}", "name": a.get("Name")}],
                                     desc="dataTraceEnabled grava payloads completos no CloudWatch Logs (custo de ingestão e risco de dados sensíveis).",
                                     rec="Use access logs estruturados e desligue data trace em produção.", base="LOW",
                                     waf=["COST02-BP05", "SEC08-BP01"], finops=["Usage Optimization"])
                            break
                if cnt and cnt > 0:
                    monthly_req = cnt * 30 / max(1, R.meta.get("metric_days", 14))
                    sv = monthly_req / 1e6 * (P.unit("apigw_rest_per_million") - P.unit("apigw_http_per_million")) * P.rf(r)
                    if sv >= 20:
                        self.add("APIGW-REST-TO-HTTP", "modernization", "API Gateway", "API REST candidata a HTTP API (até ~70% mais barata)", r,
                                 [{"id": a["Id"], "name": a.get("Name"), "detail": f"~{monthly_req/1e6:,.1f} M req/mês"}],
                                 desc="HTTP APIs custam US$ 1,00/milhão vs US$ 3,50 das REST APIs, mas não têm todos os recursos (API keys/usage plans, cache, WAF direto, validação de request).",
                                 rec="Verifique se a API usa recursos exclusivos de REST; se não, migre para HTTP API.",
                                 savings=sv, conf="LOW", effort="HIGH", risk="MEDIUM", waf=["COST05-BP03"], finops=["Architecting & Workload Placement"],
                                 docs=[DOC["http_api"]])

    # ================================================================== ACM
    def rules_acm(self):
        R = self.R
        for r, d in R.reg("acm"):
            for c in d.get("certificates", []):
                res = [{"id": c["Arn"].split("/")[-1], "name": c.get("Domain"), "detail": f"{c.get('Status')}, expira {str(c.get('NotAfter') or '')[:10]}"}]
                left = R.days_until(c.get("NotAfter"))
                inuse = bool(c.get("InUseBy"))
                if c.get("Status") == "EXPIRED" or (left is not None and left < 0):
                    if inuse:
                        self.add("ACM-EXPIRED-IN-USE", "hygiene", "ACM", f"Substituir o certificado expirado de {c.get('Domain')} em uso", r, res,
                                 desc="Clientes recebem erro de TLS. Risco imediato de indisponibilidade.", rec="Emita/importe um certificado válido e troque nos recursos agora.",
                                 base="CRITICAL", effort="LOW", conf="HIGH", waf=["REL01-BP01", "SEC09-BP01"], finops=["Governance, Policy & Risk"])
                    else:
                        self.add("ACM-EXPIRED", "hygiene", "ACM", "Certificado expirado sem uso", r, res, desc="Lixo de inventário.",
                                 rec="Exclua o certificado.", base="INFO", waf=["COST04-BP02"], finops=["Governance, Policy & Risk"])
                elif left is not None and left < 30 and (c.get("Type") == "IMPORTED" or c.get("RenewalEligibility") == "INELIGIBLE") and inuse:
                    self.add("ACM-EXPIRING-NO-RENEWAL", "hygiene", "ACM", f"Renovar o certificado de {c.get('Domain')}: expira em {int(left)} dias sem renovação automática", r, res,
                             desc="Certificados importados (ou com validação quebrada) não renovam sozinhos.", rec="Renove/reimporte e automatize (DNS validation).",
                             base="HIGH", effort="LOW", waf=["REL01-BP01"], finops=["Governance, Policy & Risk"])
                elif c.get("Status") == "ISSUED" and not inuse and (R.days(c.get("CreatedAt")) or 99) > 30:
                    self.add("ACM-UNUSED", "hygiene", "ACM", "Certificado emitido e não usado", r, res, desc="Sem custo (públicos), mas polui o inventário.",
                             rec="Exclua se não houver plano de uso.", base="INFO", waf=["COST04-BP02"], finops=["Governance, Policy & Risk"])
                elif c.get("Status") in ("PENDING_VALIDATION", "FAILED", "VALIDATION_TIMED_OUT") and (R.days(c.get("CreatedAt")) or 99) > 7:
                    self.add("ACM-PENDING-FAILED", "hygiene", "ACM", f"Certificado {c.get('Status')}", r, res, desc="Solicitação abandonada.",
                             rec="Exclua ou conclua a validação DNS.", base="INFO", waf=["COST04-BP02"], finops=["Governance, Policy & Risk"])
            for ca in d.get("private_cas", []):
                if ca.get("Status") in ("DELETED",):
                    continue
                c = P.unit("acm_pca_short_lived" if ca.get("UsageMode") == "SHORT_LIVED_CERTIFICATE" else "acm_pca_general")
                if self.nonprod() or ca.get("Status") in ("DISABLED", "PENDING_CERTIFICATE", "FAILED"):
                    self.add("ACM-PCA-REVIEW", "idle", "ACM Private CA", f"CA privada ({str(ca.get('Status')).lower()}) em conta {self.R.env}: US$ {int(c)}/mês", r,
                             [{"id": ca["Arn"].split("/")[-1], "detail": f"{ca.get('Type')}, {ca.get('UsageMode')}"}],
                             desc="Cada CA privada custa US$ 400/mês (modo geral) mesmo desabilitada; o modo short-lived custa US$ 50.",
                             rec="Centralize CAs numa conta de segurança e compartilhe via RAM; exclua as desabilitadas; avalie modo short-lived.",
                             savings=c, cost=c, conf="MEDIUM", effort="MEDIUM", risk="MEDIUM", scope="org",
                             waf=["COST06-BP04"], finops=["Architecting & Workload Placement"], docs=[DOC["acm_pca"]])

    # ================================================================== Lambda
    def rules_lambda(self):
        R = self.R
        for r, d in R.reg("lambda"):
            dep, soon = [], []
            for f in d.get("functions", []):
                rt = f.get("Runtime")
                if not rt:
                    continue
                dd = LAMBDA_DEPRECATION.get(rt)
                left = R.days_until(dd) if dd else None
                target = lambda_target(rt)
                if left is not None and left < 0:
                    dep.append(f)
                    self.ver("Lambda", r, f["Name"], "runtime", rt, "DEPRECATED", dd, None, target=target, notes="Sem patches de segurança; bloqueio de criação/atualização em seguida.")
                elif left is not None and left < 180:
                    soon.append(f)
                    self.ver("Lambda", r, f["Name"], "runtime", rt, "ENDING_SOON", dd, None, target=target)
            for lst, rule, title, sev in ((dep, "LAMBDA-DEPRECATED-RUNTIME", "Funções Lambda com runtime depreciado", "HIGH"),
                                          (soon, "LAMBDA-RUNTIME-ENDING", "Funções Lambda com runtime perto da depreciação (< 180 dias)", "MEDIUM")):
                if lst:
                    self.add(rule, "lifecycle", "Lambda", f"{title} ({len(lst)})", r,
                             [{"id": f["Name"], "detail": "%s → %s" % (f.get("Runtime"), lambda_target(f.get("Runtime")))} for f in lst[:300]],
                             desc="Runtimes depreciados deixam de receber patches; depois a AWS bloqueia criação e atualização das funções.",
                             rec="Atualize o runtime (AWS Transform custom ajuda em Python/Node/Java) e rode os testes da função.",
                             base=sev, effort="MEDIUM", risk="MEDIUM", iac=True, waf=["OPS05-BP10", "COST10-BP02"], finops=["Usage Optimization"],
                             docs=[DOC["lambda_runtimes"]])
            x86, unused = [], []
            gb_s_total = 0.0
            for f in d.get("functions", []):
                inv = (R.metric(r, f"lambda|{f['Name']}|Invocations|Sum") or {}).get("sum") or 0
                dur = (R.metric(r, f"lambda|{f['Name']}|Duration|Sum") or {}).get("sum") or 0
                gbs = (dur / 1000.0) * ((f.get("MemorySize") or 128) / 1024.0) * 30 / max(1, R.meta.get("metric_days", 14))
                if "arm64" not in (f.get("Architectures") or []) and f.get("PackageType") != "Image" and gbs > 0:
                    x86.append((f, gbs))
                    gb_s_total += gbs
                if R.has_metrics(r) and inv == 0 and (R.days(f.get("LastModified")) or 0) > 90:
                    unused.append(f)
            if x86:
                cost = P.lambda_month(gb_s_total, r)
                sv = cost - P.lambda_month(gb_s_total, r, arm=True)
                if sv >= 1:
                    self.add("LAMBDA-ARM64", "modernization", "Lambda", f"Funções x86_64 candidatas a arm64 ({len(x86)})", r,
                             [{"id": f["Name"], "detail": f"{f.get('MemorySize')} MB, ~{g:,.0f} GB-s/mês"} for f, g in sorted(x86, key=lambda t: -t[1])[:100]],
                             desc="Lambda arm64 (Graviton) custa 20% menos por GB-s; Python/Node/Java puros normalmente rodam sem mudança.",
                             rec="Troque a arquitetura para arm64 (atenção a dependências nativas/camadas) começando pelas de maior GB-s.",
                             savings=sv, cost=cost, conf="MEDIUM", effort="LOW", risk="MEDIUM", iac=True,
                             waf=["COST06-BP01"], finops=["Architecting & Workload Placement"], docs=[DOC["graviton"]])
            if unused:
                self.add("LAMBDA-UNUSED", "hygiene", "Lambda", f"Funções sem invocações no período e sem alteração há 90+ dias ({len(unused)})", r,
                         [f["Name"] for f in unused[:300]], desc="Funções paradas não custam compute, mas acumulam versões, camadas e permissões.",
                         rec="Remova as abandonadas.", base="INFO", waf=["COST04-BP02"], finops=["Usage Optimization"])
            for pc in d.get("provisioned_concurrency", []):
                f = next((x for x in d.get("functions", []) if x["Name"] == pc["Function"]), {})
                gb = (f.get("MemorySize") or 128) / 1024.0 * (pc.get("Allocated") or 0)
                c = gb * P.unit("lambda_pc_gb_s", r) * 2_628_000
                if self.nonprod() and c > 5:
                    self.add("LAMBDA-PROVISIONED-CONCURRENCY-NONPROD", "idle", "Lambda", "Provisioned Concurrency em ambiente não produtivo", r,
                             [{"id": f"{pc['Function']}:{pc.get('Qualifier')}", "detail": f"{pc.get('Allocated')} execuções x {f.get('MemorySize')} MB"}],
                             desc="Provisioned Concurrency é cobrado 24x7, com ou sem tráfego.", rec="Remova em DEV/HML ou agende via Application Auto Scaling.",
                             savings=c, cost=c, conf="MEDIUM", effort="LOW", iac=True, waf=["COST09-BP03"], finops=["Usage Optimization"])

    # ================================================================== CloudWatch / KMS / Secrets
    def rules_observability(self):
        R = self.R
        for r, d in R.reg("cloudwatch"):
            never = [g for g in d.get("log_groups", []) if not g.get("Retention") and (g.get("StoredBytes") or 0) > 1e9]
            if never:
                gb = sum(g["StoredBytes"] for g in never) / 1e9
                c = gb * P.unit("logs_storage_gb", r)
                self.add("LOGS-NO-RETENTION", "storage", "CloudWatch", f"Definir retenção em {len(never)} log groups sem expiração ({gb:,.0f} GB)", r,
                         [{"id": g["Name"], "detail": f"{g['StoredBytes']/1e9:,.1f} GB"} for g in sorted(never, key=lambda x: -x["StoredBytes"])[:200]],
                         desc="Logs sem retenção acumulam para sempre (US$ 0,03/GB-mês armazenado).",
                         rec=f"Defina retenção padrão ({'7-14' if self.nonprod() else '30-90'} dias) via IaC/política e exporte para S3 o que for de auditoria.",
                         savings=c * 0.7, cost=c, conf="MEDIUM", effort="LOW", iac=True, waf=["COST04-BP05"], finops=["Usage Optimization"],
                         docs=[DOC["logs_retention"]])
            long = [g for g in d.get("log_groups", []) if (g.get("Retention") or 0) > 365 and self.nonprod()]
            if long:
                self.add("LOGS-LONG-RETENTION-NONPROD", "storage", "CloudWatch", f"Log groups não produtivos com retenção > 1 ano ({len(long)})", r,
                         [{"id": g["Name"], "detail": f"{g['Retention']} dias"} for g in long[:200]], desc="Retenção longa fora de produção raramente é exigida.",
                         rec="Reduza para 7-30 dias.", base="LOW", iac=True, waf=["COST04-BP05"], finops=["Usage Optimization"])
            insuf = [a for a in d.get("alarms", []) if a.get("State") == "INSUFFICIENT_DATA" and (R.days(a.get("Updated")) or 0) > 30]
            if insuf:
                c = len(insuf) * P.unit("cw_alarm")
                self.add("CW-ALARMS-INSUFFICIENT-DATA", "hygiene", "CloudWatch", f"Alarmes em INSUFFICIENT_DATA há 30+ dias ({len(insuf)})", r,
                         [a["Name"] for a in insuf[:300]], desc="Normalmente apontam para recursos que não existem mais (US$ 0,10/alarme-mês).",
                         rec="Remova os alarmes órfãos.", savings=c, cost=c, conf="MEDIUM", waf=["COST04-BP02"], finops=["Usage Optimization"])
            if d.get("dashboards", 0) > 3:
                c = (d["dashboards"] - 3) * P.unit("cw_dashboard")
                self.add("CW-DASHBOARDS", "hygiene", "CloudWatch", f"{d['dashboards']} dashboards CloudWatch (3 gratuitos por conta)", r,
                         [{"id": f"{d['dashboards']} dashboards"}], desc="Cada dashboard além de 3 custa US$ 3/mês.",
                         rec="Remova dashboards sem acesso recente.", savings=c * 0.5, cost=c, conf="LOW", base="INFO",
                         waf=["COST04-BP02"], finops=["Reporting & Analytics"])
        for r, d in R.reg("kms_secrets"):
            dis = [k for k in d.get("keys", []) if k.get("State") == "Disabled"]
            if dis:
                c = len(dis) * P.unit("kms_key")
                self.add("KMS-DISABLED-KEYS", "hygiene", "KMS", f"Chaves KMS desabilitadas (continuam cobradas) ({len(dis)})", r,
                         [{"id": k["KeyId"], "detail": k.get("Description")} for k in dis], desc="Chaves desabilitadas seguem cobrando US$ 1/mês.",
                         rec="Confirme que nenhum dado depende delas e agende a exclusão (período de espera de 7-30 dias).", savings=c, cost=c,
                         conf="MEDIUM", risk="HIGH", waf=["COST04-BP02"], finops=["Usage Optimization"])
            old = [s for s in d.get("secret_list", []) if s.get("LastAccessed") and (R.days(s.get("LastAccessed")) or 0) > 90]
            if old:
                c = len(old) * P.unit("secret")
                self.add("SECRETS-UNUSED", "hygiene", "Secrets Manager", f"Segredos sem acesso há 90+ dias ({len(old)})", r,
                         [{"id": s["Name"], "detail": f"último acesso há {int(R.days(s['LastAccessed']))} dias"} for s in old[:300]],
                         desc="Cada segredo custa US$ 0,40/mês; sem acesso, provavelmente está abandonado.", rec="Remova após confirmar com o dono.",
                         savings=c, cost=c, conf="MEDIUM", risk="MEDIUM", waf=["COST04-BP02"], finops=["Usage Optimization"])

    # ================================================================== DynamoDB / EFS / Streams / ML
    def rules_data(self):
        R = self.R
        days = max(1, R.meta.get("metric_days", 14))
        for r, d in R.reg("dynamodb"):
            for t in d.get("tables", []):
                res = [{"id": t["Name"], "detail": f"{t.get('Billing')}, RCU {t.get('RCU')}/WCU {t.get('WCU')}, {t.get('SizeBytes', 0)/1e9:,.1f} GB"}]
                if t.get("Billing") == "PROVISIONED":
                    rcu_c = (R.metric(r, f"ddb|{t['Name']}|ConsumedReadCapacityUnits|Sum") or {}).get("sum") or 0
                    wcu_c = (R.metric(r, f"ddb|{t['Name']}|ConsumedWriteCapacityUnits|Sum") or {}).get("sum") or 0
                    rcu_p = t.get("RCU", 0) + sum(g.get("RCU", 0) for g in t.get("GSIs", []))
                    wcu_p = t.get("WCU", 0) + sum(g.get("WCU", 0) for g in t.get("GSIs", []))
                    cost = (rcu_p * P.unit("ddb_rcu_hour", r) + wcu_p * P.unit("ddb_wcu_hour", r)) * P.HOURS
                    secs = days * 86400.0
                    util = max(rcu_c / max(1, rcu_p * secs), wcu_c / max(1, wcu_p * secs))
                    if R.has_metrics(r) and rcu_c == 0 and wcu_c == 0 and cost > 1:
                        self.add("DDB-IDLE-PROVISIONED", "idle", "DynamoDB", "Tabela provisionada sem leituras/escritas", r, res,
                                 desc="Capacidade provisionada é cobrada por hora mesmo sem uso.", rec="Troque para on-demand (custo zero sem tráfego) ou exclua.",
                                 savings=cost, cost=cost, conf="HIGH", effort="LOW", waf=["COST04-BP03"], finops=["Usage Optimization"])
                    elif R.has_metrics(r) and util < 0.2 and cost > 10:
                        od = (rcu_c * 0.125 / 1e6 * 4 + wcu_c * 0.625 / 1e6) * 30 / days * P.rf(r)
                        sv = max(cost - od, cost * 0.5)
                        self.add("DDB-LOW-UTILIZATION", "rightsizing", "DynamoDB", f"Capacidade provisionada subutilizada ({util*100:.0f}%)", r, res,
                                 desc="Menos de 20% da capacidade provisionada consumida. Desde nov/2024 o on-demand ficou 50% mais barato.",
                                 rec="Migre para on-demand ou habilite auto scaling com target 70%.", savings=sv, cost=cost, conf="MEDIUM",
                                 effort="LOW", waf=["COST06-BP03", "COST09-BP03"], finops=["Usage Optimization"], docs=[DOC["ddb_ondemand"]])
                gb = t.get("SizeBytes", 0) / 1e9
                if gb >= 100 and t.get("TableClass") == "STANDARD":
                    sc = gb * P.unit("ddb_storage_gb", r)
                    self.add("DDB-STANDARD-IA", "storage", "DynamoDB", "Tabela grande candidata a Standard-IA", r, res,
                             desc="Standard-IA reduz ~60% do custo de armazenamento (com throughput ~25% mais caro). Vale quando storage domina o custo.",
                             rec="Compare storage vs throughput no Cost Explorer e troque a table class se storage > 50%.",
                             savings=sc * 0.6 * 0.5, cost=sc, conf="LOW", waf=["COST06-BP02"], finops=["Usage Optimization"])
                if self.nonprod() and t.get("PITR") == "ENABLED" and gb > 10:
                    self.add("DDB-PITR-NONPROD", "storage", "DynamoDB", "PITR ligado em tabela não produtiva", r, res,
                             desc="Point-in-time recovery cobra por GB-mês.", rec="Desative em DEV/HML se não houver necessidade.",
                             savings=gb * 0.20 * P.rf(r), base="LOW", waf=["COST04-BP05"], finops=["Usage Optimization"])
        for r, d in R.reg("efs"):
            for f in d.get("file_systems", []):
                gb = f.get("SizeBytes", 0) / 1e9
                res = [{"id": f["Id"], "name": f.get("Name"), "detail": f"{gb:,.0f} GB, {f.get('ThroughputMode')}"}]
                if f.get("MountTargets", 0) == 0:
                    c = gb * P.unit("efs_standard_gb", r, "storage")
                    self.add("EFS-NO-MOUNT-TARGETS", "idle", "EFS", "EFS sem mount targets", r, res, desc="Ninguém consegue montar esse file system.",
                             rec="Faça backup e exclua.", savings=c, cost=c, conf="HIGH", waf=["COST04-BP03"], finops=["Usage Optimization"])
                elif not any(p.get("TransitionToIA") for p in f.get("Lifecycle", [])) and gb >= 20:
                    c = gb * P.unit("efs_standard_gb", r, "storage")
                    self.add("EFS-NO-LIFECYCLE", "storage", "EFS", "EFS sem lifecycle para Infrequent Access", r, res,
                             desc="Arquivos frios em Standard custam ~20x o IA.", rec="Configure TransitionToIA (30 dias) e TransitionToPrimaryStorageClass on first access.",
                             savings=c * 0.5 * 0.9, cost=c, conf="LOW", waf=["COST04-BP05"], finops=["Usage Optimization"])
                if f.get("ThroughputMode") == "provisioned":
                    self.add("EFS-PROVISIONED-THROUGHPUT", "rightsizing", "EFS", "EFS com throughput provisionado", r, res,
                             desc="Elastic throughput cobra só pelo uso e costuma ser mais barato para cargas variáveis.", rec="Avalie trocar para Elastic.",
                             base="LOW", waf=["COST06-BP03"], finops=["Usage Optimization"])
        for r, d in R.reg("streams"):
            for m in d.get("msk", []):
                if self.nonprod() and m.get("Type") == "PROVISIONED" and (m.get("Brokers") or 0) >= 3:
                    c = (P.ec2_month(str(m.get("InstanceType") or "").replace("kafka.", ""), r) or 0) * 1.1 * m["Brokers"]
                    self.add("MSK-NONPROD-SIZE", "architecture", "MSK", f"MSK provisionado com {m['Brokers']} brokers em não produção", r,
                             [{"id": m["Name"], "detail": f"{m.get('InstanceType')} x{m['Brokers']}, Kafka {m.get('KafkaVersion')}"}],
                             desc="Clusters de DEV/HML costumam caber em MSK Serverless ou em brokers menores.", rec="Avalie MSK Serverless ou kafka.t3.small.",
                             savings=c * 0.5 if c else None, cost=c or None, conf="LOW", effort="MEDIUM", waf=["COST05-BP03"],
                             finops=["Architecting & Workload Placement"])
        for r, d in R.reg("analytics_ml"):
            for n in d.get("sagemaker_notebooks", []):
                if n.get("Status") == "InService":
                    c = P.ec2_month(str(n.get("Type") or "").replace("ml.", ""), r)
                    self.add("SAGEMAKER-NOTEBOOK-RUNNING", "scheduling", "SageMaker", "Notebook SageMaker ligado", r,
                             [{"id": n["Name"], "detail": n.get("Type")}], desc="Notebooks ficam cobrando por hora até serem parados.",
                             rec="Configure lifecycle config de auto-stop por inatividade.", savings=(c or 0) * 1.2 * P.SCHEDULE_SAVINGS if c else None,
                             cost=(c or 0) * 1.2 if c else None, effort="LOW", waf=["COST09-BP03"], finops=["Usage Optimization"])
            if self.nonprod():
                for e in d.get("sagemaker_endpoints", []):
                    if e.get("Status") == "InService":
                        self.add("SAGEMAKER-ENDPOINT-NONPROD", "idle", "SageMaker", "Endpoint SageMaker em não produção", r, [e["Name"]],
                                 desc="Endpoints de inferência em tempo real cobram 24x7.", rec="Use Serverless Inference/Async ou desligue fora do horário.",
                                 base="MEDIUM", waf=["COST09-BP03"], finops=["Usage Optimization"])
                for c in d.get("redshift", []):
                    if c.get("Status") == "available":
                        self.add("REDSHIFT-NONPROD-RUNNING", "scheduling", "Redshift", "Cluster Redshift não produtivo sempre ligado", r,
                                 [{"id": c["Id"], "detail": f"{c.get('NodeType')} x{c.get('Nodes')}"}],
                                 desc="Clusters provisionados podem ser pausados fora do horário.", rec="Agende pause/resume ou migre para Redshift Serverless.",
                                 base="MEDIUM", waf=["COST09-BP03"], finops=["Usage Optimization"])
                for c in d.get("emr", []):
                    if (R.days(c.get("Created")) or 0) > 7:
                        self.add("EMR-LONG-RUNNING-NONPROD", "idle", "EMR", "Cluster EMR não produtivo rodando há mais de 7 dias", r,
                                 [{"id": c["Id"], "name": c.get("Name")}], desc="Clusters EMR transitórios esquecidos são fonte comum de desperdício.",
                                 rec="Use auto-termination por inatividade ou EMR Serverless.", base="MEDIUM", waf=["COST04-BP04"], finops=["Usage Optimization"])

    # ================================================================== CI/CD e conta Tools
    def rules_cicd(self):
        R = self.R
        pipes, builds, repos = [], [], []
        for r, d in R.reg("cicd"):
            pipes += [(r, p) for p in d.get("pipelines", [])]
            builds += [(r, b) for b in d.get("codebuild_projects", [])]
            repos += [(r, x) for x in d.get("codecommit_repos", [])]
        stale = [(r, p) for r, p in pipes if (R.days(p.get("LastExecution")) or 9999) > 90]
        if stale:
            v1 = [p for _, p in stale if p.get("Type", "V1") == "V1"]
            c = len(v1) * P.unit("codepipeline_v1_active")
            self.add("CODEPIPELINE-STALE", "hygiene", "CodePipeline", f"Pipelines sem execução há 90+ dias ({len(stale)})", stale[0][0],
                     [{"id": p["Name"], "detail": f"{p.get('Type')}, última execução {str(p.get('LastExecution') or 'nunca')[:10]}"} for _, p in stale[:200]],
                     desc="Pipelines V1 ativos custam US$ 1/mês; os parados mantêm buckets de artefatos, roles e KMS.",
                     rec="Remova pipelines abandonados (e buckets/roles associados).", savings=c, cost=c, conf="MEDIUM", base="LOW",
                     waf=["COST04-BP02"], finops=["Usage Optimization"])
        big = [(r, b) for r, b in builds if str(b.get("ComputeType") or "").endswith(("LARGE", "2XLARGE")) and "LAMBDA" not in str(b.get("ComputeType"))]
        if big:
            self.add("CODEBUILD-LARGE-COMPUTE", "rightsizing", "CodeBuild", f"Projetos CodeBuild com compute LARGE/2XLARGE ({len(big)})", big[0][0],
                     [{"id": b["Name"], "detail": b.get("ComputeType")} for _, b in big], desc="Builds em máquinas grandes custam 2-8x o MEDIUM por minuto.",
                     rec="Meça o tempo de build por tamanho; use LARGE só onde reduz o tempo proporcionalmente. Avalie ARM e Lambda compute.",
                     base="LOW", waf=["COST06-BP02"], finops=["Usage Optimization"])
        if repos:
            self.add("CODECOMMIT-REPOS", "modernization", "CodeCommit", f"Repositórios CodeCommit ({len(repos)})", repos[0][0],
                     [x for _, x in repos[:200]], desc="O CodeCommit parou de aceitar novos clientes em 2024; repositórios restantes devem migrar para o SCM corporativo.",
                     rec="Migre para o Git corporativo (GitHub/GitLab/Bitbucket) e arquive.", base="LOW", effort="MEDIUM",
                     waf=["COST10-BP01"], finops=["Architecting & Workload Placement"])
        if R.env == "TOOLS":
            cost = (self.costs or {}).get("last_month_total") or 0
            inv = f"{len(pipes)} pipelines, {len(builds)} projetos CodeBuild, {len(repos)} repositórios CodeCommit"
            recent = [p for _, p in pipes if (R.days(p.get("LastExecution")) or 9999) <= 30]
            self.add("TOOLS-ACCOUNT-DECOMMISSION", "architecture", "Conta Tools", "Conta Tools legada: plano de descomissionamento", "global",
                     [{"id": R.account, "name": R.alias, "detail": inv}],
                     desc=f"Com a nova esteira de entrega contínua, a conta Tools perdeu a função. Ainda há {inv}; {len(recent)} pipelines rodaram nos últimos 30 dias. "
                          "Contas legadas acumulam custos residuais (KMS, S3 de artefatos, CloudTrail/Config, NAT, logs) e superfície de ataque.",
                     rec="Mapeie dependências (roles cross-account usadas pelas contas DEV/HML/PRD, buckets de artefatos, chaves KMS), migre o que restar para a nova esteira, "
                         "congele a conta (SCP deny-all exceto leitura/billing) por 30 dias e feche a conta (organizations close-account).",
                     steps=["Inventariar pipelines ativos e roles assumidas pelas outras contas (CloudTrail AssumeRole)",
                            "Migrar pipelines remanescentes para a nova esteira", "Esvaziar/arquivar buckets de artefatos (lifecycle)",
                            "Aplicar SCP de congelamento por 30 dias", "Fechar a conta (organizations close-account / Account → Close account)"],
                     savings=cost * 0.9 if cost else None, cost=cost or None, conf="MEDIUM", effort="HIGH", risk="MEDIUM", scope="org",
                     waf=["COST02-BP03", "COST04-BP02"], finops=["Governance, Policy & Risk", "Usage Optimization"], pricing_source="cost explorer")

    # ================================================================== Governanca (CloudTrail, Config, WAF, Shield, Access Analyzer)
    def rules_governance(self):
        R = self.R
        mgmt_trails = []
        for r, d in R.reg("governance"):
            for t in d.get("trails", []):
                sels = t.get("EventSelectors") or []
                adv = t.get("AdvancedEventSelectors") or []
                if any(s.get("IncludeManagementEvents") for s in sels) or any(
                        any(fs.get("Field") == "eventCategory" and "Management" in fs.get("Equals", []) for fs in a.get("FieldSelectors", [])) for a in adv):
                    mgmt_trails.append((r, t))
                data_all = any(any(dr.get("Type") == "AWS::S3::Object" and any(v in ("arn:aws:s3", "arn:aws:s3:::") for v in dr.get("Values", []))
                                   for dr in s.get("DataResources", [])) for s in sels)
                if data_all:
                    self.add("CLOUDTRAIL-S3-DATA-EVENTS-ALL", "governance", "CloudTrail", "Trail gravando data events de TODOS os buckets S3", r,
                             [t.get("Name")], desc="Data events custam US$ 0,10 por 100 mil eventos; em todos os buckets o volume é alto.",
                             rec="Restrinja a buckets sensíveis com advanced event selectors.", base="MEDIUM", waf=["COST02-BP05"], finops=["Usage Optimization"])
            for rec in d.get("config_recorders", []):
                rg = rec.get("recordingGroup") or {}
                mode = (rec.get("recordingMode") or {}).get("recordingFrequency", "CONTINUOUS")
                if self.nonprod() and rg.get("allSupported") and mode == "CONTINUOUS":
                    self.add("CONFIG-CONTINUOUS-NONPROD", "governance", "AWS Config", "Config gravando todos os recursos continuamente em não produção", r,
                             [rec.get("name")], desc="Em contas com muito churn (EKS, ECS, Lambda) o Config cobra por item de configuração.",
                             rec="Troque o recorder para gravação diária (recordingFrequency=DAILY) ou exclua tipos ruidosos (AWS::EC2::NetworkInterface, AWS::EKS::*) do recordingGroup.",
                             base="LOW", scope="org", waf=["COST02-BP05"], finops=["Usage Optimization"])
            for a in d.get("web_acls", []):
                if a.get("Scope") == "REGIONAL" and a.get("Resources") == 0:
                    c = P.unit("waf_acl")
                    self.add("WAF-ACL-UNASSOCIATED", "idle", "WAF", "Web ACL sem recursos associados", r, [a.get("Name")],
                             desc="Web ACLs cobram US$ 5/mês + US$ 1 por regra mesmo sem tráfego.", rec="Associe ou remova.", savings=c + 3, cost=c + 3,
                             conf="MEDIUM", waf=["COST04-BP03"], finops=["Usage Optimization"])
            for an in d.get("analyzers", []):
                if "UNUSED" in str(an.get("Type", "")).upper():
                    n = len(R.g("iam").get("roles", [])) + len(R.g("iam").get("users", []))
                    c = n * P.unit("access_analyzer_unused_per_principal")
                    self.add("ACCESS-ANALYZER-UNUSED-COST", "governance", "IAM Access Analyzer", "Analisador de acesso não utilizado ativo", r,
                             [{"id": an.get("Name"), "detail": f"~{n} roles/usuários analisados"}],
                             desc="O analisador de acesso não utilizado cobra US$ 0,20 por role/usuário analisado por mês.",
                             rec="Mantenha um único analisador de organização (conta de segurança) em vez de um por conta.", cost=c, base="LOW",
                             scope="org", waf=["COST02-BP05"], finops=["Governance, Policy & Risk"])
        if len(mgmt_trails) > 1:
            self.add("CLOUDTRAIL-DUPLICATE-MGMT", "governance", "CloudTrail", f"{len(mgmt_trails)} trails gravando management events", mgmt_trails[0][0],
                     [t.get("Name") for _, t in mgmt_trails], desc="A primeira cópia de management events é gratuita; cópias adicionais custam US$ 2 por 100 mil eventos.",
                     rec="Mantenha só o trail organizacional e remova os trails locais que repetem management events (delete-trail).", base="LOW", scope="org",
                     waf=["COST02-BP05"], finops=["Usage Optimization"])
        st = R.g("shield").get("state")
        if st == "ACTIVE":
            self.add("SHIELD-ADVANCED-ACTIVE", "governance", "Shield", "Shield Advanced ativo (US$ 3.000/mês por organização)", "global", [R.account],
                     desc="A taxa é por organização pagadora, mas proteções adicionais e transferência de dados entram na conta.",
                     rec="Confirme que a assinatura é intencional, liste as proteções (shield list-protections) e remova as de recursos não críticos.",
                     base="MEDIUM" if R.env == "PRD" else "HIGH", scope="org", waf=["COST05-BP01"], finops=["Rate Optimization"])

    # ================================================================== IAM (higiene)
    def rules_iam(self):
        R = self.R
        g = R.g("iam")
        roles = [x for x in g.get("roles", []) if (R.days(x.get("LastUsedDate")) if x.get("LastUsedDate") else (R.days(x.get("CreateDate")) or 0)) > 90]
        if roles:
            self.add("IAM-ROLES-UNUSED", "hygiene", "IAM", f"Roles sem uso há 90+ dias ({len(roles)})", "global",
                     [{"id": x["RoleName"], "detail": f"último uso {str(x.get('LastUsedDate') or 'nunca')[:10]}"} for x in roles[:300]],
                     desc="Sem custo direto, mas aumentam a superfície de ataque e (com o analisador de acesso não utilizado) o custo de análise.",
                     rec="Remova as roles sem uso (iam delete-role após remover policies e instance profiles); preserve as de break-glass documentadas.", base="INFO",
                     scope="org", waf=["SEC03-BP04", "COST04-BP02"], finops=["Governance, Policy & Risk"])
        keys = [(u, k) for u in g.get("users", []) for k in u.get("AccessKeys", []) if k.get("Status") == "Active" and (R.days(k.get("CreateDate")) or 0) > 90]
        if keys:
            self.add("IAM-OLD-ACCESS-KEYS", "hygiene", "IAM", f"Access keys ativas com mais de 90 dias ({len(keys)})", "global",
                     [{"id": f"{u['UserName']} (…{k['Id']})", "detail": f"último uso {str(k.get('LastUsedDate') or 'nunca')[:10]}"} for u, k in keys[:200]],
                     desc="Chaves de longa duração são risco de segurança (WA SEC02).", rec="Rotacione ou substitua por roles/IAM Identity Center/OIDC na esteira.",
                     base="LOW", waf=["SEC02-BP02"], finops=["Governance, Policy & Risk"])
        pols = [p for p in g.get("policies", []) if p.get("AttachmentCount", 0) == 0]
        if pols:
            self.add("IAM-POLICIES-UNATTACHED", "hygiene", "IAM", f"Policies gerenciadas pelo cliente sem anexo ({len(pols)})", "global",
                     [p["PolicyName"] for p in pols[:300]], desc="Lixo de inventário.", rec="Remova as não utilizadas.", base="INFO",
                     waf=["COST04-BP02"], finops=["Governance, Policy & Risk"])

    # ================================================================== Regioes inesperadas
    def rules_regions(self, expected):
        R = self.R
        counts = {}
        samples = {}
        for name, path in (("ec2", "instances"), ("ec2", "volumes"), ("ec2", "nat_gateways"), ("rds", "instances"), ("elb", "load_balancers"),
                           ("lambda", "functions"), ("eks", "clusters"), ("ecs", "clusters"), ("elasticache", "cache_clusters"),
                           ("opensearch", "domains"), ("dynamodb", "tables"), ("ec2", "snapshots")):
            for r, d in R.reg(name):
                n = len(d.get(path) or [])
                if n:
                    counts[r] = counts.get(r, 0) + n
                    samples.setdefault(r, []).append(f"{n} {name}.{path}")
        for r, n in counts.items():
            if expected and r not in expected:
                self.add("REGION-UNEXPECTED-RESOURCES", "idle", "Multi-região", f"Recursos em região não esperada: {r}", r,
                         [{"id": r, "detail": ", ".join(samples[r])}],
                         desc=f"A conta deveria operar em {', '.join(sorted(expected))}. Recursos esquecidos em outras regiões são fonte clássica de desperdício (e de risco).",
                         rec="Identifique o dono (tags/CloudTrail), migre ou remova; aplique SCP de regiões permitidas (aws:RequestedRegion).", base="MEDIUM", scope="resource",
                         waf=["COST02-BP05", "COST04-BP01"], finops=["Governance, Policy & Risk"])

    # ================================================================== Compute Optimizer / COH (importados)
    def import_native(self):
        R = self.R
        native = {"compute_optimizer": {}, "cost_optimization_hub": None, "trusted_advisor": R.g("trusted_advisor")}
        co_active = False
        for r, c in R.reg("compute_optimizer"):
            native["compute_optimizer"][r] = c.get("status")
            if c.get("status") == "Active":
                co_active = True
            for kind, key, svc in (("ec2", "instanceArn", "EC2"), ("ebs", "volumeArn", "EBS"), ("lambda", "functionArn", "Lambda"),
                                   ("ecs", "serviceArn", "ECS"), ("rds", "resourceArn", "RDS"), ("asg", "autoScalingGroupArn", "EC2 Auto Scaling")):
                for x in c.get(kind) or []:
                    fnd = str(x.get("finding") or x.get("instanceFinding") or "").upper()
                    if fnd in ("OPTIMIZED", "NOT_OPTIMIZED") and kind != "rds":
                        if fnd == "OPTIMIZED":
                            continue
                    opts = x.get("recommendationOptions") or x.get("volumeRecommendationOptions") or x.get("memorySizeRecommendationOptions") \
                        or x.get("serviceRecommendationOptions") or x.get("instanceRecommendationOptions") or []
                    if not opts:
                        continue
                    best = opts[0]
                    so = best.get("savingsOpportunity") or best.get("savingsOpportunityAfterDiscounts") or {}
                    sv = ((so.get("estimatedMonthlySavings") or {}).get("value"))
                    if not sv or sv < 1:
                        continue
                    rid = str(x.get(key, "")).split("/")[-1].split(":")[-1]
                    cur = x.get("currentInstanceType") or (x.get("currentConfiguration") or {}).get("volumeType") or x.get("currentDBInstanceClass") or ""
                    tgt = best.get("instanceType") or (best.get("configuration") or {}).get("volumeType") or best.get("memorySize") or best.get("dbInstanceClass") or ""
                    self.add("CO-" + kind.upper(), "rightsizing", svc, (f"Trocar {rid} de {cur} para {tgt} (Compute Optimizer: {fnd.replace('_', ' ').lower()})" if cur and tgt else f"Compute Optimizer: {fnd.replace('_', ' ').lower() or 'otimização'} ({svc})"), r,
                             [{"id": rid, "detail": f"{cur} → {tgt}".strip(" →")}],
                             desc="Recomendação do AWS Compute Optimizer com base em 14+ dias de métricas (inclui memória quando o agente está instalado).",
                             rec=f"Trocar {rid} de {cur} para {tgt} pela via do ambiente (IaC/Pipeline ou GMUD), validando antes CPU, memória e rede no CloudWatch por 1 semana após a troca em HML.",
                             analysis=f"O Compute Optimizer classificou {rid} como {fnd.replace('_', ' ').lower()} com base em 14+ dias de métricas; a melhor opção ({tgt}) reduz {fmt_usd(sv)}/mês com risco de desempenho {str(best.get('performanceRisk', 'n/d'))}.", savings=sv, conf="HIGH", effort="MEDIUM", risk="MEDIUM",
                             source="compute_optimizer", pricing_source="compute optimizer", waf=["COST06-BP03"], finops=["Usage Optimization"],
                             docs=[DOC["compute_optimizer"]])
                for x in c.get("idle") or []:
                    sv = ((x.get("savingsOpportunity") or {}).get("estimatedMonthlySavings") or {}).get("value")
                    if sv and sv >= 1:
                        rid = str(x.get("resourceArn") or x.get("resourceId") or "").split("/")[-1]
                        self.add("CO-IDLE", "idle", x.get("resourceType") or "Recurso", "Compute Optimizer: recurso ocioso", r, [rid],
                                 desc="Recurso marcado como ocioso pelo Compute Optimizer.", rec="Confirme e pare/exclua.", savings=sv, conf="HIGH",
                                 source="compute_optimizer", pricing_source="compute optimizer", waf=["COST04-BP03"], finops=["Usage Optimization"])
        coh = R.g("cost_optimization_hub")
        recs = coh.get("recommendations") or []
        native["cost_optimization_hub"] = {"enrolled": bool(coh.get("enrollment")) and recs is not None, "count": len(recs),
                                           "savings": round(sum((x.get("estimatedMonthlySavings") or 0) for x in recs), 2)}
        if not co_active:
            for x in recs:
                if x.get("actionType") in ("PurchaseSavingsPlans", "PurchaseReservedInstances"):
                    continue
                sv = x.get("estimatedMonthlySavings") or 0
                if sv < 1:
                    continue
                self.add("COH-" + str(x.get("actionType", "REC")).upper(), "rightsizing" if "Rightsize" in str(x.get("actionType")) else "idle",
                         x.get("currentResourceType") or "Recurso", f"Cost Optimization Hub: {x.get('actionType')}", x.get("region") or "global",
                         [{"id": x.get("resourceId"), "detail": f"{x.get('currentResourceSummary','')} → {x.get('recommendedResourceSummary','')}"}],
                         desc="Recomendação consolidada do AWS Cost Optimization Hub.", rec="Aplique após validação.", savings=sv, conf="HIGH",
                         effort={"VeryLow": "LOW", "Low": "LOW", "Medium": "MEDIUM", "High": "HIGH", "VeryHigh": "HIGH"}.get(x.get("implementationEffort"), "MEDIUM"),
                         source="cost_optimization_hub", pricing_source="cost optimization hub", waf=["COST06-BP03"], finops=["Usage Optimization"])
        if not co_active:
            self.add("COMPUTE-OPTIMIZER-NOT-ACTIVE", "governance", "Compute Optimizer", "Compute Optimizer não habilitado (ou sem acesso)", "global", [R.account],
                     desc="Sem ele, o rightsizing depende só de CPU (sem memória) e não há recomendações de EBS/Lambda/ECS/RDS.",
                     rec="Habilite o Compute Optimizer (gratuito) e o Cost Optimization Hub e instale o CloudWatch Agent para ter memória nas recomendações.",
                     base="MEDIUM", scope="org", waf=["COST03-BP05", "COST06-BP03"], finops=["Data Ingestion", "Usage Optimization"])
        return native

    # ================================================================== Custos (Cost Explorer)
    def build_costs(self):
        R = self.R
        ce = R.g("cost_explorer")
        out = {"available": bool(ce.get("monthly_by_service")), "metric": ce.get("metric"), "currency": "USD", "months": [],
               "monthly_by_service": [], "last_month": None, "last_month_total": None, "prev_month_total": None, "mtd_total": None,
               "by_region": [], "daily": [], "usage_types": [], "data_transfer": [], "tag": None, "anomalies": [],
               "budgets": None, "anomaly_monitors": None}
        lf = (ce.get("last_full_month") or {}).get("Start", "")[:7]
        totals = {}
        for p in ce.get("monthly_by_service") or []:
            m = p["TimePeriod"]["Start"][:7]
            for g in p.get("Groups", []):
                amt = float(list(g["Metrics"].values())[0]["Amount"])
                if abs(amt) < 0.005:
                    continue
                out["monthly_by_service"].append({"month": m, "service": g["Keys"][0], "amount": round(amt, 2)})
                totals[m] = totals.get(m, 0) + amt
        out["months"] = sorted(totals)
        out["last_month"] = lf or (out["months"][-2] if len(out["months"]) > 1 else None)
        if out["last_month"]:
            out["last_month_total"] = round(totals.get(out["last_month"], 0), 2)
            ms = out["months"]
            if out["last_month"] in ms and ms.index(out["last_month"]) > 0:
                out["prev_month_total"] = round(totals.get(ms[ms.index(out["last_month"]) - 1], 0), 2)
            cur = [m for m in ms if m > out["last_month"]]
            if cur:
                out["mtd_total"] = round(totals.get(cur[-1], 0), 2)
        for p in ce.get("last_month_by_region") or []:
            for g in p.get("Groups", []):
                amt = float(list(g["Metrics"].values())[0]["Amount"])
                if amt >= 0.01:
                    out["by_region"].append({"region": g["Keys"][0] or "global", "amount": round(amt, 2)})
        for p in ce.get("daily") or []:
            out["daily"].append({"date": p["TimePeriod"]["Start"], "amount": round(float(list(p["Total"].values())[0]["Amount"]), 2)})
        dt_tot = {}
        for p in ce.get("last_month_by_usage_type") or []:
            for g in p.get("Groups", []):
                svc, ut = g["Keys"][0], g["Keys"][1]
                mets = g["Metrics"]
                amt = float((mets.get(ce.get("metric") or "UnblendedCost") or list(mets.values())[0])["Amount"])
                qty = float((mets.get("UsageQuantity") or {}).get("Amount", 0) or 0)
                cat = classify_usage_type(svc, ut)
                if amt < 0.01 and not cat:
                    continue
                out["usage_types"].append({"service": svc, "usage_type": ut, "amount": round(amt, 2), "quantity": round(qty, 2),
                                           "unit": (mets.get("UsageQuantity") or {}).get("Unit"), "category": cat})
                if cat:
                    dt_tot[cat] = dt_tot.get(cat, 0) + amt
        out["usage_types"].sort(key=lambda x: -x["amount"])
        out["data_transfer"] = [{"category": k, "amount": round(v, 2)} for k, v in sorted(dt_tot.items(), key=lambda kv: -kv[1])]
        if ce.get("tag_key"):
            tagged = untagged = 0.0
            for p in ce.get("last_month_by_tag") or []:
                for g in p.get("Groups", []):
                    amt = float(list(g["Metrics"].values())[0]["Amount"])
                    key = g["Keys"][0]
                    if key.endswith("$") or key == f"{ce['tag_key']}$":
                        untagged += amt
                    else:
                        tagged += amt
            tot = tagged + untagged
            out["tag"] = {"key": ce["tag_key"], "tagged": round(tagged, 2), "untagged": round(untagged, 2),
                          "pct_untagged": round(untagged / tot * 100, 1) if tot else None, "active_tags": ce.get("active_cost_allocation_tags")}
        elif ce.get("active_cost_allocation_tags") is not None:
            out["tag"] = {"key": None, "tagged": None, "untagged": None, "pct_untagged": None, "active_tags": []}
        for a in ce.get("anomalies") or []:
            imp = a.get("Impact") or {}
            rc = (a.get("RootCauses") or [{}])[0]
            out["anomalies"].append({"start": a.get("AnomalyStartDate"), "end": a.get("AnomalyEndDate"),
                                     "impact": round(float(imp.get("TotalImpact") or imp.get("MaxImpact") or 0), 2),
                                     "service": rc.get("Service"), "region": rc.get("Region"), "usage_type": rc.get("UsageType"),
                                     "feedback": a.get("Feedback")})
        b = R.g("budgets").get("budgets")
        out["budgets"] = None if b is None else len(b)
        out["budget_list"] = [{"name": x.get("BudgetName"), "limit": float((x.get("BudgetLimit") or {}).get("Amount") or 0),
                               "actual": float(((x.get("CalculatedSpend") or {}).get("ActualSpend") or {}).get("Amount") or 0),
                               "forecast": float(((x.get("CalculatedSpend") or {}).get("ForecastedSpend") or {}).get("Amount") or 0),
                               "type": x.get("BudgetType")} for x in (b or [])]
        mon = ce.get("anomaly_monitors")
        out["anomaly_monitors"] = None if mon is None else len(mon)
        self.costs = out
        return out

    def rules_costs(self):
        R, C = self.R, self.costs
        if not C.get("available"):
            self.add("CE-NOT-AVAILABLE", "governance", "Cost Explorer", "Sem acesso ao Cost Explorer nesta conta", "global", [R.account],
                     desc="Sem dados de custo a análise depende só de inventário + tabela de preços (estimativas de menor confiança).",
                     rec="Libere ce:Get*/ce:List* na role de leitura (e o acesso de membros ao Cost Explorer nas preferências de Billing) ou configure um export CUR 2.0/FOCUS.",
                     base="HIGH", scope="org", waf=["COST03-BP01", "COST03-BP05"], finops=["Data Ingestion", "Reporting & Analytics"])
            return
        lm = C["last_month_total"] or 0
        if C.get("budgets") == 0:
            self.add("GOV-NO-BUDGET", "governance", "Budgets", "Conta sem AWS Budgets", "global", [R.account],
                     desc="Sem orçamento não há alerta de estouro nem accountability por ambiente.",
                     rec=f"Crie budget mensal (custo real e previsto, alertas 80/100/120%) para a conta. Sugestão inicial: {fmt_usd(lm * 1.1)}.",
                     base="MEDIUM", effort="LOW", waf=["COST01-BP03", "COST02-BP05"], finops=["Budgeting"], docs=[DOC["budgets"]])
        if C.get("anomaly_monitors") == 0:
            self.add("GOV-NO-ANOMALY-MONITOR", "governance", "Cost Anomaly Detection", "Cost Anomaly Detection sem monitores", "global", [R.account],
                     desc="Picos de custo (loop de Lambda, NAT, logs) passam despercebidos até a fatura.",
                     rec="Crie um monitor por serviço (AWS services) com alerta diário/imediato para o canal do time.", base="MEDIUM", effort="LOW",
                     waf=["COST01-BP06"], finops=["Anomaly Management"], docs=[DOC["anomaly"]])
        t = C.get("tag")
        if t is not None:
            if not t.get("key"):
                self.add("GOV-NO-COST-ALLOCATION-TAGS", "governance", "Tags", "Nenhuma tag de alocação de custo ativa", "global", [R.account],
                         desc="Sem cost allocation tags não é possível fazer showback por produto/squad.", rec="Defina o padrão (CostCenter, Produto, Squad, Ambiente), aplique via default_tags no IaC e ative as chaves em Billing → Cost allocation tags.",
                         base="HIGH", scope="org", waf=["COST03-BP02", "COST03-BP03"], finops=["Allocation"])
            elif (t.get("pct_untagged") or 0) > 20:
                self.add("GOV-UNTAGGED-SPEND", "governance", "Tags", f"{t['pct_untagged']:.0f}% do gasto sem a tag '{t['key']}'", "global", [R.account],
                         desc="Gasto não alocado dificulta showback/chargeback e esconde donos de recursos ociosos.",
                         rec="Aplique a tag via IaC (default_tags no Terraform/Tags no CDK) e Tag Policies; trate recursos sem tag como 'sem dono'.",
                         base="HIGH" if t["pct_untagged"] > 50 else "MEDIUM", waf=["COST03-BP02"], finops=["Allocation"])
        # variacao mes a mes por servico
        ms = C["months"]
        if C["last_month"] in ms and ms.index(C["last_month"]) > 0:
            prev = ms[ms.index(C["last_month"]) - 1]
            cur_s = {x["service"]: x["amount"] for x in C["monthly_by_service"] if x["month"] == C["last_month"]}
            prv_s = {x["service"]: x["amount"] for x in C["monthly_by_service"] if x["month"] == prev}
            spikes = [(s, v, prv_s.get(s, 0)) for s, v in cur_s.items() if v - prv_s.get(s, 0) >= 100 and v >= prv_s.get(s, 0) * 1.3]
            if spikes:
                self.add("COST-MOM-SPIKE", "governance", "Cost Explorer", f"Crescimento > 30% mês a mês em {len(spikes)} serviço(s)", "global",
                         [{"id": s, "detail": f"{fmt_usd(p)} → {fmt_usd(v)} (+{(v/p-1)*100 if p else 100:.0f}%)"} for s, v, p in sorted(spikes, key=lambda x: -(x[1]-x[2]))],
                         desc="Crescimentos bruscos merecem explicação (novo workload, vazamento, falta de lifecycle).",
                         rec="Investigue por usage type/recurso no Cost Explorer e registre a justificativa ou a correção.", base="MEDIUM",
                         waf=["COST01-BP06"], finops=["Anomaly Management", "Reporting & Analytics"])
        for a in C.get("anomalies") or []:
            if a["impact"] >= 50:
                self.add("CE-ANOMALY", "governance", a.get("service") or "Cost Explorer", f"Anomalia de custo detectada ({fmt_usd(a['impact'])})", a.get("region") or "global",
                         [{"id": f"{a.get('service')}/{a.get('usage_type') or ''}", "detail": f"{str(a.get('start'))[:10]} → {str(a.get('end') or 'em aberto')[:10]}"}],
                         desc="Anomalia registrada pelo Cost Anomaly Detection nos últimos 90 dias.", rec="Confirme a causa e dê feedback no console (ajuda o modelo).",
                         base="MEDIUM" if a["impact"] < 500 else "HIGH", waf=["COST01-BP06"], finops=["Anomaly Management"])
        # Extended Support detectado na fatura
        ext = {}
        for u in C["usage_types"]:
            if "extendedsupport" in u["usage_type"].lower().replace("-", "").replace("_", ""):
                ext[u["service"]] = ext.get(u["service"], 0) + u["amount"]
        rule_services = {"Amazon Elastic Container Service for Kubernetes": "EKS-EXTENDED-SUPPORT", "Amazon Relational Database Service": "RDS-EXTENDED-SUPPORT",
                         "Amazon OpenSearch Service": "OS-EXTENDED-SUPPORT", "Amazon ElastiCache": "CACHE-EXTENDED-SUPPORT",
                         "Amazon DocumentDB (with MongoDB compatibility)": "DOCDB-EXTENDED-SUPPORT"}
        for svc, amt in ext.items():
            rule = rule_services.get(svc)
            related = [f for f in self.findings if f["rule_id"] == rule]
            for f in related:
                f["evidence"] = (f.get("evidence") or "") + f" Cost Explorer: {fmt_usd(amt)} de Extended Support em {C['last_month']} (todo o serviço)."
            if not related or all(f.get("monthly_savings") is None for f in related):
                for f in related:
                    f["in_total"] = False
                self.add("CE-EXTENDED-SUPPORT-CHARGES", "lifecycle", svc.replace("Amazon ", ""), f"Cobrança de Extended Support na fatura: {svc}", "global",
                         [{"id": svc, "detail": f"{fmt_usd(amt)} em {C['last_month']}"}],
                         desc="Valor real faturado em usage types de Extended Support no último mês fechado.",
                         rec="Atualize as versões listadas na aba Versões & EOL para zerar a cobrança.", savings=amt, cost=amt, conf="HIGH",
                         effort="HIGH", risk="MEDIUM", min_sev="HIGH", waf=["COST10-BP02"], finops=["Usage Optimization"], pricing_source="cost explorer")
        # transferencia de dados
        dtc = {x["category"]: x["amount"] for x in C["data_transfer"]}
        if dtc.get("nat_processing", 0) >= 100:
            v = dtc["nat_processing"]
            for f in self.findings:
                if f["rule_id"] == "VPC-NO-GATEWAY-ENDPOINT" and f.get("monthly_savings"):
                    f["in_total"] = False
                    f["evidence"] = (f.get("evidence") or "") + " Economia já incluída no achado DT-NAT-PROCESSING (visão da fatura)."
            self.add("DT-NAT-PROCESSING", "data_transfer", "VPC", f"Cortar processamento de NAT Gateway ({fmt_usd(v)}/mês) com gateway endpoints S3/DynamoDB e endpoints de ECR", "global",
                     [{"id": "NatGateway-Bytes", "detail": fmt_usd(v)}],
                     desc="Todo byte que passa pelo NAT paga processamento (US$ 0,045/GB em us-east-1; ~US$ 0,093 em sa-east-1). Pulls de ECR, S3, logs e APIs AWS costumam ser a maior parte.",
                     rec="Crie gateway endpoints S3/DynamoDB, interface endpoints para ECR/Logs/STS onde o volume compensa, e use cache de imagens (pull-through). Use VPC Flow Logs para achar os maiores destinos.",
                     savings=v * 0.4, cost=v, conf="LOW", effort="MEDIUM", risk="LOW", waf=["COST08-BP02", "COST08-BP03"], finops=["Usage Optimization"],
                     pricing_source="cost explorer", docs=[DOC["vpce_gw"]])
        if dtc.get("cross_az", 0) >= 100:
            v = dtc["cross_az"]
            self.add("DT-CROSS-AZ", "data_transfer", "EC2", f"Transferência entre AZs: {fmt_usd(v)}/mês", "global", [{"id": "DataTransfer-Regional-Bytes", "detail": fmt_usd(v)}],
                     desc="Tráfego entre AZs custa US$ 0,01/GB em cada sentido. Microsserviços chatos, réplicas e LBs cross-zone somam rápido.",
                     rec="Ative topology-aware routing no EKS, prefira chamadas na mesma AZ, avalie desligar cross-zone no NLB e reduzir réplicas fora de produção.",
                     savings=v * 0.3, cost=v, conf="LOW", effort="HIGH", risk="MEDIUM", waf=["COST08-BP01", "COST08-BP02"], finops=["Architecting & Workload Placement"],
                     pricing_source="cost explorer")
        if dtc.get("internet_egress", 0) >= 200:
            v = dtc["internet_egress"]
            self.add("DT-INTERNET-EGRESS", "data_transfer", "Data Transfer", f"Saída para internet fora do CloudFront: {fmt_usd(v)}/mês", "global",
                     [{"id": "DataTransfer-Out-Bytes", "detail": fmt_usd(v)}],
                     desc="Origem → CloudFront é gratuito e a saída via CloudFront é mais barata (e tem 1 TB/mês grátis).",
                     rec="Sirva conteúdo público via CloudFront (S3/ALB/API Gateway como origem) e ative compressão.", savings=v * 0.25, cost=v, conf="LOW",
                     effort="MEDIUM", waf=["COST08-BP03"], finops=["Architecting & Workload Placement"], pricing_source="cost explorer")
        if dtc.get("inter_region", 0) >= 50:
            v = dtc["inter_region"]
            self.add("DT-INTER-REGION", "data_transfer", "Data Transfer", f"Transferência entre regiões: {fmt_usd(v)}/mês", "global",
                     [{"id": "AWS-Out-Bytes", "detail": fmt_usd(v)}], desc="Replicação, backups cross-region e chamadas entre regiões.",
                     rec="Confirme a necessidade (DR, compliance) e reduza escopo/frequência.", savings=v * 0.2, cost=v, conf="LOW",
                     waf=["COST08-BP01"], finops=["Architecting & Workload Placement"], pricing_source="cost explorer")
        if dtc.get("public_ipv4", 0) >= 30 and not any(f["rule_id"] == "IPV4-PUBLIC-USAGE" for f in self.findings):
            v = dtc["public_ipv4"]
            self.add("DT-PUBLIC-IPV4", "data_transfer", "VPC", f"IPv4 públicos: {fmt_usd(v)}/mês", "global", [{"id": "PublicIPv4", "detail": fmt_usd(v)}],
                     desc="Cobrança por endereço IPv4 público (em uso ou ocioso).", rec="Use Public IP Insights (VPC IPAM) para localizar e remover IPs desnecessários.",
                     savings=v * 0.3, cost=v, conf="LOW", waf=["COST08-BP02"], finops=["Usage Optimization"], pricing_source="cost explorer")
        # Aurora I/O
        aur_io = sum(u["amount"] for u in C["usage_types"] if "Aurora:StorageIOUsage" in u["usage_type"])
        aur_tot = sum(u["amount"] for u in C["usage_types"] if u["service"] == "Amazon Relational Database Service" and "Aurora" in u["usage_type"])
        if aur_io >= 100 and aur_tot and aur_io / aur_tot >= 0.25:
            self.add("AURORA-IO-OPTIMIZED", "pricing_model", "Aurora", f"I/O do Aurora = {aur_io/aur_tot*100:.0f}% do custo Aurora", "global",
                     [{"id": "Aurora:StorageIOUsage", "detail": fmt_usd(aur_io)}],
                     desc="Quando I/O passa de ~25% do gasto Aurora, a configuração I/O-Optimized (sem cobrança de I/O) tende a ser mais barata.",
                     rec="Troque o storage type do cluster para aurora-iopt1 (pode voltar uma vez a cada 30 dias).", savings=aur_io * 0.6, cost=aur_io,
                     conf="MEDIUM", effort="LOW", waf=["COST07-BP01"], finops=["Rate Optimization"], docs=[DOC["aurora_io"]], pricing_source="cost explorer")
        cw_ing = sum(u["amount"] for u in C["usage_types"] if u["service"] == "AmazonCloudWatch" and "DataProcessing-Bytes" in u["usage_type"])
        if cw_ing >= 100:
            self.add("LOGS-INGESTION-HIGH", "storage", "CloudWatch", f"Ingestão de logs no CloudWatch: {fmt_usd(cw_ing)}/mês", "global",
                     [{"id": "DataProcessing-Bytes", "detail": fmt_usd(cw_ing)}],
                     desc="Ingestão (US$ 0,50/GB Standard) costuma superar o armazenamento. Logs de debug, health checks e access logs verbosos são os vilões.",
                     rec="Reduza nível de log, filtre na origem (Fluent Bit), use a classe Infrequent Access (50% mais barata) para logs de consulta rara.",
                     savings=cw_ing * 0.3, cost=cw_ing, conf="LOW", effort="MEDIUM", waf=["COST02-BP05"], finops=["Usage Optimization"], pricing_source="cost explorer")

    # ================================================================== Compromissos
    def build_commitments(self):
        R = self.R
        ce = R.g("cost_explorer")
        out = {"available": bool(ce), "sp": {}, "ri": {}, "recommendations": [], "active": [], "expiring": []}
        cov = ((ce.get("sp_coverage") or {}).get("SavingsPlansCoverages") or [])
        if cov:
            c = cov[-1].get("Coverage", {})
            out["sp"]["coverage_pct"] = float(c.get("CoveragePercentage") or 0)
            out["sp"]["on_demand_cost"] = float(c.get("OnDemandCost") or 0)
            out["sp"]["covered_cost"] = float(c.get("SpendCoveredBySavingsPlans") or 0)
        ut = (ce.get("sp_utilization") or {}).get("Total") or {}
        if ut:
            u = ut.get("Utilization", {})
            out["sp"]["utilization_pct"] = float(u.get("UtilizationPercentage") or 0)
            out["sp"]["unused_commitment"] = float(u.get("UnusedCommitment") or 0)
            out["sp"]["net_savings"] = float((ut.get("Savings") or {}).get("NetSavings") or 0)
        for svc, r in (ce.get("ri_coverage") or {}).items():
            tot = (r or {}).get("Total") or {}
            ch = tot.get("CoverageHours") or {}
            if ch:
                out["ri"].setdefault("coverage", {})[svc] = float(ch.get("CoverageHoursPercentage") or 0)
        ru = (ce.get("ri_utilization") or {}).get("Total") or {}
        if ru:
            out["ri"]["utilization_pct"] = float(ru.get("UtilizationPercentage") or 0)
            out["ri"]["net_savings"] = float(ru.get("NetRISavings") or 0)
        spr = ((ce.get("sp_recommendation") or {}).get("SavingsPlansPurchaseRecommendation") or {})
        summ = spr.get("SavingsPlansPurchaseRecommendationSummary") or {}
        if summ and float(summ.get("EstimatedMonthlySavingsAmount") or 0) > 0:
            out["recommendations"].append({"type": "Compute Savings Plan", "service": "EC2/Fargate/Lambda", "term": "1 ano", "payment": "No Upfront",
                                           "hourly_commitment": float(summ.get("HourlyCommitmentToPurchase") or 0),
                                           "monthly_savings": float(summ.get("EstimatedMonthlySavingsAmount") or 0),
                                           "savings_pct": float(summ.get("EstimatedSavingsPercentage") or 0),
                                           "current_on_demand": float(summ.get("CurrentOnDemandSpend") or 0)})
        for svc, r in (ce.get("ri_recommendations") or {}).items():
            for rec in (r or {}).get("Recommendations", []) or []:
                s = rec.get("RecommendationSummary") or {}
                sv = float(s.get("TotalEstimatedMonthlySavingsAmount") or 0)
                if sv <= 0:
                    continue
                det = rec.get("RecommendationDetails") or []
                out["recommendations"].append({"type": "Reserved Instances", "service": svc, "term": "1 ano", "payment": "No Upfront",
                                               "monthly_savings": sv, "savings_pct": float(s.get("TotalEstimatedMonthlySavingsPercentage") or 0),
                                               "details": [{"instance": json.dumps(x.get("InstanceDetails", {}))[:160],
                                                            "count": x.get("RecommendedNumberOfInstancesToPurchase")} for x in det[:10]]})
        for sp in R.g("savingsplans").get("savings_plans") or []:
            left = R.days_until(sp.get("end"))
            item = {"kind": "Savings Plan", "id": sp.get("savingsPlanId"), "type": sp.get("savingsPlanType"), "commitment": sp.get("commitment"),
                    "end": str(sp.get("end"))[:10], "days_left": None if left is None else int(left), "payment": sp.get("paymentOption")}
            out["active"].append(item)
            if left is not None and left < 60:
                out["expiring"].append(item)
        for r, d in R.reg("ec2"):
            for x in d.get("reserved_instances", []):
                left = R.days_until(x.get("End"))
                item = {"kind": "EC2 RI", "id": x.get("Id"), "type": f"{x.get('InstanceType')} x{x.get('Count')}", "end": str(x.get("End"))[:10],
                        "days_left": None if left is None else int(left), "region": r}
                out["active"].append(item)
                if left is not None and left < 60:
                    out["expiring"].append(item)
        for svc, coll, key in (("RDS RI", "rds", "reserved"), ("ElastiCache RI", "elasticache", "reserved")):
            for r, d in R.reg(coll):
                for x in d.get(key, []):
                    if x.get("State") not in (None, "active"):
                        continue
                    st = parse_dt(x.get("StartTime"))
                    end = st + dt.timedelta(seconds=int(x.get("Duration") or 0)) if st else None
                    left = (end - R.now).total_seconds() / 86400 if end else None
                    item = {"kind": svc, "id": x.get("Id"), "type": f"{x.get('Class') or x.get('NodeType')} x{x.get('Count')}",
                            "end": end.date().isoformat() if end else None, "days_left": None if left is None else int(left), "region": r}
                    out["active"].append(item)
                    if left is not None and left < 60:
                        out["expiring"].append(item)
        self.commitments = out
        return out

    # ------------------------------------------------------------------ base estável (o que está ligado 24x7 há muito tempo)
    def steady_state(self):
        """EC2/RDS/ElastiCache on-demand ligados continuamente há >= 30 dias, agrupados por dono (ASG, nodegroup, cluster ECS)."""
        R = self.R
        out = {"ec2": [], "rds": [], "cache": []}
        asg_of = {}
        for r, a in R.reg("autoscaling"):
            for g in a.get("groups", []):
                for i in g.get("Instances", []):
                    asg_of[i] = g["Name"]
        for r, d in R.reg("ec2"):
            groups = {}
            for i in d.get("instances", []):
                if i.get("State") != "running" or i.get("InstanceLifecycle") == "spot":
                    continue
                age = R.days(i.get("LaunchTime")) or 0
                if age < 30:
                    continue
                t = i.get("Tags", {})
                owner = (("nodegroup EKS " + t.get("eks:cluster-name", "") + "/" + t.get("eks:nodegroup-name", "")).rstrip("/") if t.get("eks:cluster-name")
                         else ("cluster ECS " + t.get("aws:ecs:clusterName")) if t.get("aws:ecs:clusterName")
                         else ("ASG " + asg_of[i["InstanceId"]]) if i["InstanceId"] in asg_of
                         else "instâncias avulsas (" + ", ".join(sorted({name_of(t, i["InstanceId"]).rstrip("0123456789-") for _ in [0]})) + ")")
                key = (i.get("InstanceType"), owner, i.get("PlatformDetails") or "Linux/UNIX")
                g = groups.setdefault(key, {"type": key[0], "owner": owner, "platform": key[2], "ids": [], "min_age": 9999, "names": []})
                g["ids"].append(i["InstanceId"])
                g["names"].append(name_of(t, i["InstanceId"]))
                g["min_age"] = min(g["min_age"], int(age))
            for g in groups.values():
                g["region"] = r
                g["monthly"] = (P.ec2_month(g["type"], r, g["platform"]) or 0) * len(g["ids"])
                out["ec2"].append(g)
        for r, d in R.reg("rds"):
            for i in d.get("instances", []):
                age = R.days(i.get("CreateTime")) or 0
                if i.get("Status") != "available" or age < 30 or "serverless" in str(i.get("Class")):
                    continue
                multi = bool(i.get("MultiAZ")) and not str(i.get("Engine", "")).startswith("aurora")
                out["rds"].append({"region": r, "id": i["Id"], "class": i.get("Class"), "engine": i.get("Engine"), "multi_az": multi,
                                   "age": int(age), "monthly": P.rds_month(i.get("Class"), r, multi, i.get("Engine")) or 0})
        for r, d in R.reg("elasticache"):
            by = {}
            for c in d.get("cache_clusters", []):
                by.setdefault((c.get("NodeType"), c.get("ReplicationGroupId") or c["Id"]), []).append(c)
            for (nt, gid), nodes in by.items():
                out["cache"].append({"region": r, "id": gid, "type": nt, "nodes": len(nodes), "engine": nodes[0].get("Engine"),
                                     "monthly": P.cache_month(nt, r, len(nodes)) or 0})
        for k in out:
            out[k].sort(key=lambda x: -x["monthly"])
        self.steady = out
        return out

    def rules_commitments(self):
        C = self.commitments
        st = self.steady_state()
        C["steady"] = {k: v[:40] for k, v in st.items()}
        grav = {f["resources"][0]["id"] for f in self.findings if f["rule_id"] in ("EKS-NODEGROUP-GRAVITON", "EC2-GRAVITON", "RDS-GRAVITON") and f["resources"]}
        ec2_lines = [f"{len(g['ids'])}× {g['type']} ({g['platform']}, {g['region']}) em {g['owner']}: ligadas sem interrupção há {g['min_age']}+ dias, "
                     f"100% on-demand, ~{fmt_usd(g['monthly'])}/mês" for g in st["ec2"][:8]]
        ec2_od = sum(g["monthly"] for g in st["ec2"])
        short = {"Amazon Relational Database Service": "RDS", "Amazon ElastiCache": "ElastiCache", "Amazon OpenSearch Service": "OpenSearch",
                 "Amazon Redshift": "Redshift", "EC2/Fargate/Lambda": "Savings Plans"}
        for rec in C["recommendations"]:
            is_sp = "Savings" in rec["type"]
            ri_code = {"Amazon Relational Database Service": "RDS", "Amazon ElastiCache": "ELASTICACHE", "Amazon OpenSearch Service": "OPENSEARCH",
                       "Amazon Redshift": "REDSHIFT"}.get(rec["service"], "OUTRO")
            if is_sp:
                hourly = rec.get("hourly_commitment") or 0
                title = f"Contratar Compute Savings Plan de US$ {hourly:.2f}/h (1 ano, sem upfront)".replace(".", ",")
                hs = ("%.2f" % hourly).replace(".", ",")
                analysis = (f"O Cost Explorer recomenda US$ {hs}/h com base nos últimos 30 dias (gasto on-demand elegível ~{fmt_usd(rec.get('current_on_demand'))}/mês, "
                            f"economia de {rec.get('savings_pct', 0):.0f}%). A base estável que sustenta esse compromisso é: "
                            + ("; ".join(ec2_lines) if ec2_lines else "uso de Fargate/Lambda sem EC2 estável identificado") + ".")
                recm = ("Contratar Compute Savings Plan (flexível entre família, tamanho, região, Fargate e Lambda) para cobrir a base estável listada"
                        + (". Prefira o Compute SP a EC2 Instance SP ou RI porque há migração para Graviton recomendada nestes mesmos recursos" if grav else "")
                        + ". Compre em duas etapas: ~70% agora e o restante após o rightsizing/Graviton, mantendo utilização > 95%.")
                steps = ["Validar a base estável (lista na análise) e as mudanças de família previstas",
                         "Comprar ~70% do compromisso recomendado (create-savings-plan)",
                         "Após 30 dias, reavaliar cobertura/utilização e completar até ~80% de cobertura"]
            else:
                rows = [x for x in (st["rds"] if ri_code == "RDS" else st["cache"] if ri_code == "ELASTICACHE" else [])]
                lines = ([f"{x['id']} ({x.get('class') or x.get('type')}{' Multi-AZ' if x.get('multi_az') else ''}{', ' + str(x.get('nodes')) + ' nós' if x.get('nodes') else ''}, "
                          f"{x.get('engine')}, no ar há {x.get('age', '30+')} dias, ~{fmt_usd(x['monthly'])}/mês)" for x in rows[:6]])
                title = f"Reservar instâncias {short.get(rec['service'], rec['service'])} (1 ano, sem upfront)"
                analysis = (f"O Cost Explorer recomenda reservas com economia de {fmt_usd(rec['monthly_savings'])}/mês ({rec.get('savings_pct', 0):.0f}%). "
                            f"Recursos on-demand estáveis encontrados: " + ("; ".join(lines) if lines else "ver detalhes da recomendação") + ".")
                pend = [x["id"] for x in rows if x["id"] in grav]
                recm = (f"Reservar {', '.join(lines[:3]) if lines else 'as instâncias recomendadas'} com RI de 1 ano sem upfront."
                        + (f" Atenção: {', '.join(pend)} tem migração para Graviton recomendada. Faça a troca de classe antes e reserve a família nova (RIs de RDS/ElastiCache são flexíveis só dentro da família)." if pend else ""))
                steps = ["Confirmar que as instâncias continuarão no ar por 12 meses na mesma família", "Aplicar mudanças de classe pendentes (Graviton/rightsizing)",
                         "Comprar as reservas (purchase-reserved-*-offering)", "Acompanhar utilização das reservas (get-reservation-utilization)"]
            self.add("COMMIT-" + ("SP" if is_sp else "RI-" + ri_code), "pricing_model", short.get(rec["service"], rec["service"]), title, "global",
                     [{"id": f"{rec['type']}: {rec['service']}", "detail": f"{rec.get('term')}, {rec.get('payment')}" + ((", US$ %.2f/h" % rec["hourly_commitment"]).replace(".", ",") if rec.get("hourly_commitment") else "")}],
                     desc="Uso estável pago a preço on-demand. Compromissos de 1 ano reduzem 20-40% do custo desses recursos.",
                     rec=recm, steps=steps, analysis=analysis,
                     savings=rec["monthly_savings"], conf="MEDIUM", effort="LOW", risk="MEDIUM", scope="account", waf=["COST07-BP01", "COST07-BP05"],
                     finops=["Rate Optimization"], docs=[DOC["sp"]], pricing_source="cost explorer", source="cost_explorer")
        if not any("Savings" in r["type"] for r in C["recommendations"]) and self.R.env == "PRD" and ec2_od >= 300 and (C["sp"].get("coverage_pct") or 0) < 60:
            self.add("COMMIT-STEADY-EC2", "pricing_model", "EC2", f"Base estável de EC2 on-demand sem compromisso ({sum(len(g['ids']) for g in st['ec2'])} instâncias)", "global",
                     [{"id": f"{g['region']}:{g['owner']}", "detail": f"{len(g['ids'])}× {g['type']}, {g['min_age']}+ dias"} for g in st["ec2"][:20]],
                     desc="Instâncias ligadas continuamente há mais de 30 dias pagando on-demand.",
                     rec="Cobrir a base estável com Compute Savings Plan de 1 ano (ou EC2 Instance SP/RI se a família não for mudar): " + "; ".join(ec2_lines[:4]) + ".",
                     analysis="Base estável identificada pelo tempo de execução contínua (LaunchTime) e ausência de Spot: " + "; ".join(ec2_lines) + ".",
                     savings=ec2_od * 0.25, cost=ec2_od, conf="LOW", effort="LOW", risk="MEDIUM", scope="account",
                     waf=["COST07-BP01"], finops=["Rate Optimization"], docs=[DOC["sp"]])
        for x in C["expiring"]:
            self.add("COMMIT-EXPIRING", "pricing_model", x["kind"], f"Renovar {x['kind']} {x['id']} ({x.get('type')}): vence em {x['days_left']} dias", x.get("region", "global"),
                     [{"id": x["id"], "detail": f"{x.get('type')}, fim {x.get('end')}"}],
                     desc="Ao vencer, o uso volta a ser cobrado on-demand (salto de custo no mês seguinte).",
                     rec=f"Comprar o substituto de {x.get('type')} com início no dia seguinte a {x.get('end')} (Savings Plans aceitam compra agendada); revise o tamanho antes, considerando Graviton e rightsizing pendentes.",
                     analysis=f"{x['kind']} {x['id']} ({x.get('type')}) termina em {x.get('end')} ({x['days_left']} dias).",
                     base="HIGH", scope="account", waf=["COST07-BP05"], finops=["Rate Optimization"])
        u = C["sp"].get("utilization_pct")
        if u is not None and u < 90 and (C["sp"].get("unused_commitment") or 0) > 10:
            self.add("COMMIT-SP-UNDERUTILIZED", "pricing_model", "Savings Plans", f"Savings Plans com utilização de {u:.0f}%", "global", [self.R.account],
                     desc="Compromisso pago e não consumido.",
                     rec="Direcione cargas elegíveis (Fargate, Lambda, EC2 em outras regiões/famílias) para consumir o compromisso e suspenda novas compras até a utilização passar de 95%.",
                     savings=C["sp"].get("unused_commitment"), base="MEDIUM", scope="account", waf=["COST07-BP05"], finops=["Rate Optimization"])
        ru = C["ri"].get("utilization_pct")
        if ru is not None and ru < 80:
            self.add("COMMIT-RI-UNDERUTILIZED", "pricing_model", "Reserved Instances", f"Reservas com utilização de {ru:.0f}%", "global", [self.R.account],
                     desc="Reservas sem instâncias correspondentes (tipo, região, plataforma ou Multi-AZ).",
                     rec="Ajuste as instâncias para casar com as reservas (mesma família/região/engine), troque RIs conversíveis ou venda RIs EC2 Standard no Marketplace.",
                     base="MEDIUM", scope="account", waf=["COST07-BP05"], finops=["Rate Optimization"])

    def dedupe_totals(self):
        """Evita dupla contagem: por recurso, so o achado de maior economia entra no total."""
        claimed = set()
        order = sorted([f for f in self.findings if f.get("monthly_savings") and f.get("in_total", True)],
                       key=lambda f: (0 if f["category"] == "idle" else 1, -(f["monthly_savings"] or 0)))
        for f in order:
            ids = {(f["region"], x["id"]) for x in f["resources"]} if len(f["resources"]) <= 3 else set()
            if f["category"] == "lifecycle":
                continue  # Extended Support e adicional: soma com as demais acoes
            if ids and ids <= claimed:
                f["in_total"] = False
                f["evidence"] = (f.get("evidence") or "") + " Economia não somada ao total (mesmo recurso já contado em outro achado)."
            claimed |= ids
        tools = [f for f in self.findings if f["rule_id"] == "TOOLS-ACCOUNT-DECOMMISSION" and f.get("monthly_savings")]
        if tools:
            for f in self.findings:
                if f is not tools[0] and f.get("monthly_savings") and f.get("in_total"):
                    f["in_total"] = False
                    f["evidence"] = (f.get("evidence") or "") + " Economia contida no descomissionamento da conta Tools (não somada)."


def classify_usage_type(svc, ut):
    u = ut or ""
    if "NatGateway-Bytes" in u:
        return "nat_processing"
    if "NatGateway-Hours" in u:
        return "nat_hours"
    if "DataTransfer-Regional-Bytes" in u:
        return "cross_az"
    if "VpcEndpoint-Bytes" in u:
        return "privatelink"
    if "TransitGateway-Bytes" in u:
        return "tgw"
    if "PublicIPv4" in u:
        return "public_ipv4"
    if svc == "Amazon CloudFront" and ("DataTransfer-Out" in u or "-Out-Bytes" in u):
        return "cdn_egress"
    if re.search(r"-AWS-Out-Bytes|-AWS-In-Bytes|InterRegion", u):
        return "inter_region"
    if "DataTransfer-Out-Bytes" in u:
        return "internet_egress"
    return None


def inventory(run):
    R = run
    items = []

    def add(svc, typ, r, n):
        if n:
            items.append({"account_id": R.account, "service": svc, "type": typ, "region": r, "count": n})
    for r, d in R.reg("ec2"):
        add("EC2", "Instâncias (running)", r, sum(1 for i in d.get("instances", []) if i.get("State") == "running"))
        add("EC2", "Instâncias (stopped)", r, sum(1 for i in d.get("instances", []) if i.get("State") == "stopped"))
        add("EBS", "Volumes", r, len(d.get("volumes", [])))
        add("EBS", "Snapshots", r, len(d.get("snapshots", [])))
        add("EC2", "AMIs próprias", r, len(d.get("images", [])))
        add("VPC", "Elastic IPs", r, len(d.get("addresses", [])))
        add("VPC", "NAT Gateways", r, len(d.get("nat_gateways", [])))
        add("VPC", "VPC Endpoints", r, len(d.get("vpc_endpoints", [])))
        add("VPC", "VPCs", r, len(d.get("vpcs", [])))
        add("Security Group", "Security groups", r, len(d.get("security_groups", [])))
        add("VPC", "TGW attachments", r, len(d.get("tgw_attachments", [])))
    for r, d in R.reg("autoscaling"):
        add("EC2 Auto Scaling", "Grupos", r, len(d.get("groups", [])))
    for r, d in R.reg("elb"):
        add("ELB", "ALB/NLB", r, len(d.get("load_balancers", [])))
        add("ELB", "Classic LB", r, len(d.get("classic", [])))
        add("ELB", "Target groups", r, len(d.get("target_groups", [])))
    for r, d in R.reg("eks"):
        add("EKS", "Clusters", r, len(d.get("clusters", [])))
        add("EKS", "Nodegroups", r, sum(len(c.get("Nodegroups", [])) for c in d.get("clusters", [])))
    for r, d in R.reg("ecs"):
        add("ECS", "Clusters", r, len(d.get("clusters", [])))
        add("ECS", "Serviços", r, len(d.get("services", [])))
    for r, d in R.reg("ecr"):
        add("ECR", "Repositórios", r, len(d.get("repositories", [])))
    for r, d in R.reg("rds"):
        docdb = [i for i in d.get("instances", []) if "docdb" in (i.get("Engine") or "")]
        add("RDS/Aurora", "Instâncias", r, len(d.get("instances", [])) - len(docdb))
        add("DocumentDB", "Instâncias", r, len(docdb))
        add("RDS/Aurora", "Snapshots manuais", r, len(d.get("snapshots", [])) + len(d.get("cluster_snapshots", [])))
    for r, d in R.reg("elasticache"):
        add("ElastiCache", "Nós/clusters", r, len(d.get("cache_clusters", [])))
        add("ElastiCache", "Serverless", r, len(d.get("serverless", [])))
    for r, d in R.reg("opensearch"):
        add("OpenSearch", "Domínios", r, len(d.get("domains", [])))
    for r, d in R.reg("lambda"):
        add("Lambda", "Funções", r, len(d.get("functions", [])))
    for r, d in R.reg("apigateway"):
        add("API Gateway", "REST APIs", r, len(d.get("rest_apis", [])))
        add("API Gateway", "HTTP/WebSocket APIs", r, len(d.get("http_apis", [])))
    for r, d in R.reg("sqs"):
        add("SQS", "Filas", r, len(d.get("queues", [])))
    for r, d in R.reg("sns"):
        add("SNS", "Tópicos", r, len(d.get("topics", [])))
    for r, d in R.reg("acm"):
        add("ACM", "Certificados", r, len(d.get("certificates", [])))
        add("ACM Private CA", "CAs privadas", r, len(d.get("private_cas", [])))
    for r, d in R.reg("cloudwatch"):
        add("CloudWatch", "Log groups", r, len(d.get("log_groups", [])))
        add("CloudWatch", "Alarmes", r, len(d.get("alarms", [])))
    for r, d in R.reg("kms_secrets"):
        add("KMS", "Chaves (cliente)", r, len(d.get("keys", [])))
        add("Secrets Manager", "Segredos", r, len(d.get("secrets", [])))
    for r, d in R.reg("dynamodb"):
        add("DynamoDB", "Tabelas", r, len(d.get("tables", [])))
    for r, d in R.reg("efs"):
        add("EFS", "File systems", r, len(d.get("file_systems", [])))
    for r, d in R.reg("streams"):
        add("Kinesis", "Streams", r, len(d.get("kinesis", [])))
        add("MSK", "Clusters", r, len(d.get("msk", [])))
    for r, d in R.reg("cicd"):
        add("CodePipeline", "Pipelines", r, len(d.get("pipelines", [])))
        add("CodeBuild", "Projetos", r, len(d.get("codebuild_projects", [])))
    add("S3", "Buckets", "global", len(R.g("s3").get("buckets", [])))
    add("CloudFront", "Distribuições", "global", len(R.g("cloudfront").get("distributions", [])))
    add("Route 53", "Hosted zones", "global", len(R.g("route53").get("zones", [])))
    add("IAM", "Roles", "global", len(R.g("iam").get("roles", [])))
    add("IAM", "Usuários", "global", len(R.g("iam").get("users", [])))
    return items


ARN_SVC = {"ec2": "EC2", "elasticloadbalancing": "ELB", "rds": "RDS", "lambda": "Lambda", "s3": "S3", "dynamodb": "DynamoDB",
           "sqs": "SQS", "sns": "SNS", "ecs": "ECS", "eks": "EKS", "elasticache": "ElastiCache", "es": "OpenSearch",
           "cloudfront": "CloudFront", "apigateway": "API Gateway", "secretsmanager": "Secrets Manager", "kms": "KMS",
           "logs": "CloudWatch", "ecr": "ECR", "elasticfilesystem": "EFS", "kafka": "MSK", "kinesis": "Kinesis",
           "states": "Step Functions", "events": "EventBridge", "glue": "Glue", "sagemaker": "SageMaker", "redshift": "Redshift",
           "acm": "ACM", "route53": "Route 53", "wafv2": "WAF", "codepipeline": "CodePipeline", "codebuild": "CodeBuild",
           "backup": "AWS Backup", "cognito-idp": "Cognito"}
EC2_TYPE_SVC = {"volume": "EBS", "snapshot": "EBS", "natgateway": "VPC", "vpc": "VPC", "subnet": "VPC", "security-group": "Security Group",
                "elastic-ip": "VPC", "vpc-endpoint": "VPC", "image": "EC2", "instance": "EC2", "launch-template": "EC2"}


def parse_arn(arn):
    """arn:aws:svc:regiao:conta:recurso -> (servico, tipo, id curto)."""
    p = (arn or "").split(":", 5)
    if len(p) < 6:
        return "Outro", "", arn
    svc, res = p[2], p[5]
    typ, rid = "", res
    if "/" in res and (":" not in res or res.index("/") < res.index(":")):
        parts = res.split("/")
        typ = parts[0]
        if svc == "elasticloadbalancing" and typ in ("loadbalancer", "targetgroup"):
            rid = parts[2] if typ == "loadbalancer" and len(parts) > 2 else parts[1]
        elif svc == "eks" and typ == "nodegroup" and len(parts) > 2:
            rid = parts[1] + "/" + parts[2]
        elif svc == "ecs" and typ in ("service", "task") and len(parts) > 2:
            rid = parts[1] + "/" + parts[2]
        else:
            rid = parts[-1]
    elif ":" in res:
        typ, rid = res.split(":", 1)
        if svc == "lambda":
            rid = rid.split(":")[0]
    label = EC2_TYPE_SVC.get(typ, "EC2") if svc == "ec2" else ARN_SVC.get(svc, svc)
    return label, typ, rid


def resource_estimates(run):
    """Custo mensal de referência por id de recurso (EC2, EBS, NAT, LB, RDS, ElastiCache, OpenSearch, EKS, ECS)."""
    R = run
    est = {}
    for r, d in R.reg("ec2"):
        for i in d.get("instances", []):
            if i.get("State") == "running":
                est[i["InstanceId"]] = P.ec2_month(i.get("InstanceType"), r, i.get("PlatformDetails"))
        for v in d.get("volumes", []):
            est[v["VolumeId"]] = P.ebs_month(v.get("VolumeType"), v.get("Size"), r, v.get("Iops") or 0)
        for n in d.get("nat_gateways", []):
            if n.get("State") == "available":
                est[n["NatGatewayId"]] = P.nat_month(r)
    for r, d in R.reg("elb"):
        for lb in d.get("load_balancers", []):
            est[lb["Name"]] = P.lb_month(lb.get("Type"), r)
    for r, d in R.reg("rds"):
        for i in d.get("instances", []):
            est[i["Id"]] = P.rds_month(i.get("Class"), r, bool(i.get("MultiAZ")) and not str(i.get("Engine", "")).startswith("aurora"), i.get("Engine"))
    for r, d in R.reg("elasticache"):
        by = {}
        for c in d.get("cache_clusters", []):
            by.setdefault(c.get("ReplicationGroupId") or c["Id"], []).append(c)
        for gid, nodes in by.items():
            est[gid] = P.cache_month(nodes[0].get("NodeType"), r, len(nodes))
    for r, d in R.reg("opensearch"):
        for dm in d.get("domains", []):
            est[dm["Name"]] = (P.os_month(dm.get("InstanceType"), r, dm.get("InstanceCount") or 1) or 0) + \
                (P.os_month(dm.get("MasterType"), r, dm.get("MasterCount") or 0) or 0 if dm.get("DedicatedMaster") else 0)
    for r, d in R.reg("eks"):
        for c in d.get("clusters", []):
            est[c["Name"]] = P.HOURS * (0.60 if any(v.get("clusterVersion") == c.get("Version") and "EXTENDED" in str(v.get("versionStatus", "")) for v in d.get("cluster_versions") or []) else 0.10)
    for r, d in R.reg("ecs"):
        tds = d.get("task_definitions", {})
        for s in d.get("services", []):
            td = tds.get(s.get("TaskDefinition") or "", {})
            try:
                est[f"{s['Cluster']}/{s['Name']}"] = P.fargate_month(float(td.get("cpu") or 256) / 1024, float(td.get("memory") or 512) / 1024, r,
                                                                     str((td.get("RuntimePlatform") or {}).get("cpuArchitecture", "")).upper() == "ARM64", s.get("Desired") or 0)
            except ValueError:
                pass
    return est


def tag_index(run):
    """Recursos com tags + custo estimado (preço de referência) quando o tipo é conhecido. Alimenta a página Jornada."""
    R = run
    est = resource_estimates(run)
    out, seen = [], set()
    for r, d in R.reg("tagging"):
        for x in d.get("resources", []):
            arn = x.get("arn")
            if not arn or arn in seen or not x.get("tags"):
                continue
            seen.add(arn)
            svc, typ, rid = parse_arn(arn)
            tags = {k: v for k, v in x["tags"].items() if not k.startswith("aws:")}
            if not tags:
                continue
            e = est.get(rid)
            out.append({"account_id": R.account, "region": arn.split(":")[3] or r, "arn": arn, "service": svc, "type": typ, "id": rid,
                        "tags": tags, "est_monthly": None if e is None else round(e, 2)})
    return out


COVERED_CE = ["Elastic Compute Cloud", "EC2 - Other", "Elastic Load Balancing", "Kubernetes", "Elastic Container Service",
              "Container Registry", "Relational Database", "DocumentDB", "ElastiCache", "OpenSearch", "Simple Storage Service",
              "CloudFront", "Simple Queue Service", "Simple Notification Service", "Route 53", "API Gateway", "Certificate Manager",
              "Lambda", "CloudWatch", "Key Management", "Secrets Manager", "DynamoDB", "Elastic File System", "Kinesis",
              "Managed Streaming for Apache Kafka", "SageMaker", "Redshift", "Elastic MapReduce", "CodePipeline", "CodeBuild",
              "CloudTrail", "Config", "WAF", "Shield", "Virtual Private Cloud", "Savings Plans", "Tax", "Cost Explorer",
              "Support", "Data Transfer", "Access Analyzer", "CodeCommit", "Registrar", "Private Certificate Authority"]


def wa_auto(E, C, Com):
    F = E.findings

    def linked(prefixes=(), cats=()):
        return [f["id"] for f in F if f["category"] in cats or any(any(w.startswith(p) for w in f["refs"]["waf"]) for p in prefixes)]

    def status(ids):
        sev = [next(f["severity"] for f in F if f["id"] == i) for i in ids]
        if not ids:
            return "MEETS"
        if any(s in ("CRITICAL", "HIGH") for s in sev):
            return "NOT_MEETS"
        return "PARTIAL"
    q = [
        ("COST01", "Como você implementa o gerenciamento financeiro da nuvem?", linked(("COST01",))),
        ("COST02", "Como você governa o uso?", linked(("COST02",))),
        ("COST03", "Como você monitora custo e uso?", linked(("COST03",))),
        ("COST04", "Como você descomissiona recursos?", linked(("COST04",), ("idle",))),
        ("COST05", "Como você avalia o custo ao selecionar serviços?", linked(("COST05",))),
        ("COST06", "Como você atinge metas de custo ao escolher tipo, tamanho e número de recursos?", linked(("COST06",), ("rightsizing",))),
        ("COST07", "Como você usa modelos de preço para reduzir custo?", linked(("COST07",), ("pricing_model",))),
        ("COST08", "Como você planeja os custos de transferência de dados?", linked(("COST08",), ("data_transfer",))),
        ("COST09", "Como você gerencia demanda e fornece recursos?", linked(("COST09",), ("scheduling",))),
        ("COST10", "Como você avalia novos serviços?", linked(("COST10",), ("lifecycle",))),
        ("COST11", "Como você avalia o custo do esforço?", []),
    ]
    out = []
    for qid, title, ids in q:
        st = status(ids) if qid != "COST11" else "NOT_EVALUATED"
        if qid == "COST07":
            cov = Com["sp"].get("coverage_pct")
            if cov is not None and cov < 50 and st == "MEETS":
                st = "PARTIAL"
        if qid in ("COST01", "COST03") and not C.get("available"):
            st = "NOT_EVALUATED"
        out.append({"id": qid, "title": title, "status": st, "findings": sorted(set(ids))[:200], "notes": "", "source": "auto"})
    return {"cost": out, "other_pillars": []}


def finops_auto(E, C, Com, native):
    F = E.findings
    lm = C.get("last_month_total") or 0
    usage_sv = sum(f["monthly_savings"] or 0 for f in F if f["category"] in ("idle", "rightsizing", "scheduling") and f.get("in_total"))
    t = C.get("tag") or {}

    def lvl(cond_run, cond_walk):
        return "RUN" if cond_run else ("WALK" if cond_walk else "CRAWL")
    caps = []
    caps.append({"domain": "Understand Usage & Cost", "capability": "Data Ingestion",
                 "maturity": lvl(False, C.get("available") and any(v == "Active" for v in native["compute_optimizer"].values())) if C.get("available") else "CRAWL",
                 "notes": "Cost Explorer " + ("acessível" if C.get("available") else "sem acesso") + "; Compute Optimizer " +
                          ("ativo" if any(v == "Active" for v in native["compute_optimizer"].values()) else "inativo")})
    pu = t.get("pct_untagged")
    caps.append({"domain": "Understand Usage & Cost", "capability": "Allocation",
                 "maturity": "CRAWL" if pu is None else lvl(pu <= 10, pu <= 30),
                 "notes": f"{pu:.0f}% do gasto sem a tag '{t.get('key')}'" if pu is not None else "sem tag de alocação ativa/visível"})
    caps.append({"domain": "Understand Usage & Cost", "capability": "Reporting & Analytics", "maturity": "WALK" if C.get("available") else "CRAWL",
                 "notes": "avaliar dashboards/showback existentes (etapa 3)"})
    caps.append({"domain": "Understand Usage & Cost", "capability": "Anomaly Management",
                 "maturity": "CRAWL" if not C.get("anomaly_monitors") else "WALK", "notes": f"{C.get('anomaly_monitors') or 0} monitores de anomalia"})
    caps.append({"domain": "Quantify Business Value", "capability": "Budgeting", "maturity": "CRAWL" if not C.get("budgets") else "WALK",
                 "notes": f"{C.get('budgets') or 0} budgets na conta"})
    for cap in ("Planning & Estimating", "Forecasting", "Benchmarking", "Unit Economics"):
        caps.append({"domain": "Quantify Business Value", "capability": cap, "maturity": "NOT_EVALUATED", "notes": "avaliar na etapa 3 (processo)"})
    ratio = usage_sv / lm if lm else None
    caps.append({"domain": "Optimize Usage & Cost", "capability": "Usage Optimization",
                 "maturity": "NOT_EVALUATED" if ratio is None else lvl(ratio < 0.05, ratio < 0.15),
                 "notes": "" if ratio is None else f"desperdício de uso estimado = {ratio*100:.0f}% do gasto mensal"})
    cov = Com["sp"].get("coverage_pct")
    caps.append({"domain": "Optimize Usage & Cost", "capability": "Rate Optimization",
                 "maturity": "NOT_EVALUATED" if cov is None else lvl(cov >= 70, cov >= 40),
                 "notes": "" if cov is None else f"cobertura de Savings Plans {cov:.0f}%"})
    mod = [f for f in F if f["category"] in ("modernization", "lifecycle")]
    caps.append({"domain": "Optimize Usage & Cost", "capability": "Architecting & Workload Placement",
                 "maturity": lvl(len(mod) == 0, len([f for f in mod if f["severity"] in ("CRITICAL", "HIGH")]) == 0),
                 "notes": f"{len(mod)} achados de modernização/versão"})
    for cap in ("Licensing & SaaS", "Sustainability"):
        caps.append({"domain": "Optimize Usage & Cost", "capability": cap, "maturity": "NOT_EVALUATED", "notes": ""})
    gov = [f for f in F if f["category"] == "governance"]
    caps.append({"domain": "Manage the FinOps Practice", "capability": "Governance, Policy & Risk",
                 "maturity": lvl(len(gov) == 0, len([f for f in gov if f["severity"] in ("CRITICAL", "HIGH")]) == 0),
                 "notes": f"{len(gov)} achados de governança"})
    for cap in ("FinOps Practice Operations", "FinOps Education & Enablement", "FinOps Tools & Services", "Invoicing & Chargeback",
                "FinOps Assessment", "Intersecting Disciplines", "Executive Strategy Alignment"):
        caps.append({"domain": "Manage the FinOps Practice", "capability": cap, "maturity": "NOT_EVALUATED", "notes": ""})
    m = {c["capability"]: c["maturity"] for c in caps}
    if m["Allocation"] == "CRAWL" or m["Budgeting"] == "CRAWL":
        phase = "INFORM"
    elif m["Usage Optimization"] in ("CRAWL",) or m["Rate Optimization"] in ("CRAWL",):
        phase = "OPTIMIZE"
    else:
        phase = "OPERATE"
    return {"phase": phase, "capabilities": caps, "source": "auto"}


def coverage(run, native):
    R = run
    errs = R.meta.get("errors", [])
    by = {}
    for e in errs:
        k = (e.get("service"), e.get("operation"), e.get("kind"), e.get("code"))
        by.setdefault(k, set()).add(e.get("region"))
    gaps = [{"service": s, "operation": o, "kind": k, "code": c, "regions": sorted(rs)} for (s, o, k, c), rs in sorted(by.items(), key=lambda x: str(x[0]))]
    ce_ok = bool(R.g("cost_explorer").get("monthly_by_service"))
    ta = R.g("trusted_advisor")
    tools = {
        "cost_explorer": "ok" if ce_ok else "sem acesso",
        "compute_optimizer": "ativo" if any(v == "Active" for v in native["compute_optimizer"].values()) else "inativo/sem acesso",
        "cost_optimization_hub": "ativo" if (native.get("cost_optimization_hub") or {}).get("enrolled") else "inativo/sem acesso",
        "trusted_advisor": ("ok (" + ta.get("source", "") + ")") if ta.get("checks") is not None else "sem acesso (exige Business/Enterprise Support)",
        "budgets": "ok" if R.g("budgets").get("budgets") is not None else "sem acesso",
        "well_architected_tool": "ok" if any(d.get("wa_workloads") is not None for _, d in R.reg("governance")) else "sem acesso",
        "aws_health": "ok" if R.g("health").get("events") is not None else "sem acesso",
    }
    return {"account_id": R.account, "account_alias": R.alias, "env": R.env, "profile": R.meta.get("profile"),
            "regions": R.regions, "collected_at": R.meta.get("finished"), "calls": R.meta.get("calls"), "gaps": gaps, "tools": tools,
            "is_management_account": R.meta.get("is_management_account"), "tool_version": R.meta.get("tool_version")}


def digest(E, C, Com, inv, cov, wa, fo, native, uncovered):
    R = E.R
    L = []
    L.append(f"# Digest FinOps - {R.alias} ({R.account}) - ambiente {R.env}")
    L.append(f"Coleta: {R.meta.get('finished')} | regiões: {', '.join(R.regions)} | chamadas ok/falhas: {R.meta.get('calls')}")
    L.append("\n## Ferramentas nativas\n" + "\n".join(f"- {k}: {v}" for k, v in cov["tools"].items()))
    L.append("\n## Custos")
    if C.get("available"):
        L.append(f"- Último mês fechado {C['last_month']}: {fmt_usd(C['last_month_total'])} (anterior {fmt_usd(C['prev_month_total'])}); mês corrente parcial {fmt_usd(C['mtd_total'])}")
        top = sorted([x for x in C["monthly_by_service"] if x["month"] == C["last_month"]], key=lambda x: -x["amount"])[:15]
        L.append("- Top serviços: " + "; ".join(f"{x['service']} {fmt_usd(x['amount'])}" for x in top))
        L.append("- Por região: " + "; ".join(f"{x['region']} {fmt_usd(x['amount'])}" for x in sorted(C["by_region"], key=lambda x: -x["amount"])[:8]))
        L.append("- Transferência/rede: " + ("; ".join(f"{x['category']} {fmt_usd(x['amount'])}" for x in C["data_transfer"]) or "n/d"))
        if C.get("tag"):
            L.append(f"- Tag de alocação: {C['tag']}")
        L.append(f"- Budgets: {C.get('budgets')} | monitores de anomalia: {C.get('anomaly_monitors')} | anomalias 90d: {len(C.get('anomalies') or [])}")
        L.append("- Top 25 usage types: " + "; ".join(f"{u['usage_type']} ({u['service']}) {fmt_usd(u['amount'])}" for u in C["usage_types"][:25]))
    else:
        L.append("- Cost Explorer indisponível.")
    L.append("\n## Compromissos")
    L.append(f"- SP: {Com['sp']} | RI: {Com['ri']}")
    L.append("- Recomendações: " + ("; ".join(f"{r['type']} {r['service']} {fmt_usd(r['monthly_savings'])}/mês" for r in Com["recommendations"]) or "nenhuma"))
    L.append("- Vencendo < 60d: " + ("; ".join(f"{x['kind']} {x['id']} {x['end']}" for x in Com["expiring"]) or "nenhum"))
    F = sorted(E.findings, key=lambda f: (SEVS.index(f["severity"]), -(f["monthly_savings"] or 0)))
    tot = sum(f["monthly_savings"] or 0 for f in F if f.get("in_total"))
    L.append(f"\n## Achados ({len(F)}; economia somável {fmt_usd(tot)}/mês)")
    L.append("| id | sev | serviço | região | título | economia/mês | recursos | via |\n|---|---|---|---|---|---|---|---|")
    shown = [f for f in F if f["severity"] in ("CRITICAL", "HIGH")] + [f for f in F if f["severity"] not in ("CRITICAL", "HIGH")][:80]
    for f in shown:
        L.append(f"| {f['id']} | {f['severity']} | {f['service']} | {f['region']} | {f['title']} | {fmt_usd(f['monthly_savings'])} | {len(f['resources'])} | {f['execution_path']} |")
    L.append("\n## Versões / ciclo de vida")
    for v in E.versions:
        if v["status"] != "STANDARD":
            L.append(f"- {v['service']} {v['resource']} ({v['region']}): {v['component']} {v['current']} -> {v['status']} padrão até {v['end_standard']} estendido até {v['end_extended']} extra {fmt_usd(v['extra_monthly_cost'])} [{v['source']}]")
    L.append("\n## Serviços com custo e SEM regra dedicada (investigar na etapa 3)")
    L.append("\n".join(f"- {s['service']}: {fmt_usd(s['amount'])}" for s in uncovered) or "- nenhum")
    L.append("\n## Lacunas de cobertura (permissões)")
    L.append("\n".join(f"- {g['service']}.{g['operation']} [{g['kind']} {g['code']}] em {', '.join(g['regions'][:6])}" for g in cov["gaps"][:60]) or "- nenhuma")
    L.append("\n## Pré-avaliação Well-Architected (pilar Custo)")
    L.append("\n".join(f"- {q['id']} {q['status']} ({len(q['findings'])} achados)" for q in wa["cost"]))
    L.append(f"\n## Pré-avaliação FinOps (fase {fo['phase']})")
    L.append("\n".join(f"- {c['capability']}: {c['maturity']} {c['notes']}" for c in fo["capabilities"]))
    ta = native.get("trusted_advisor") or {}
    if ta.get("checks"):
        L.append("\n## Trusted Advisor (custo)")
        L.append("\n".join(f"- {c['name']}: {c.get('status')} savings={c.get('savings')}" for c in ta["checks"]))
    L.append("\n## Tarefas da etapa 3 (IA)")
    L.append("1. Validar/priorizar CRITICAL/HIGH (ai_annotations.json). 2. Investigar serviços sem regra (ai_findings.json). "
             "3. Revalidar EOL com fontes oficiais (ai_versions.json). 4. Well-Architected COST01-11 + outros pilares (well_architected.json). "
             "5. Maturidade FinOps (finops_maturity.json). 6. Resumo executivo (executive_summary.md).")
    return "\n".join(L)


def digest_v3(C, wl):
    """Bloco extra do digest: previsão, alocação e capacidade de containers."""
    L = ["", "## Previsão, alocação e containers", ""]
    fc = C.get("forecast") or {}
    if fc.get("month_end"):
        L.append(f"- Previsão do mês corrente: {fmt_usd(fc['month_end'])} (fonte: {fc.get('source')}); próximos meses: "
                 + ", ".join(f"{x['month']} {fmt_usd(x['mean'])}" for x in fc.get("next", [])))
    for k, rows in (C.get("by_tag") or {}).items():
        tot = sum(r["amount"] for r in rows) or 1
        un = sum(r["amount"] for r in rows if not r["value"])
        L.append(f"- Tag {k}: {100 - un / tot * 100:.0f}% do custo do último mês alocado; maiores: "
                 + ", ".join(f"{r['value'] or '(sem tag)'} {fmt_usd(r['amount'])}" for r in rows[:5]))
    if not C.get("by_tag"):
        L.append("- Nenhuma chave de alocação ativa entre as pedidas (" + ", ".join(C.get("tag_keys_requested") or []) + ").")
    for c in wl.get("eks", []):
        ci = c["ci"]
        L.append(f"- EKS {c['name']} ({c['region']}): {c['node_count']} nós {c['node_types']}, {fmt_usd(c['node_month'])}/mês; autoscaler {c['autoscaler']['kind']}"
                 f" ({c['autoscaler']['launch14']} subidas e {c['autoscaler']['terminate14']} descidas em 14 dias); Container Insights "
                 + (f"CPU requests {ci['cpu_res']:.0f}% uso {ci['cpu_use']:.0f}%, memória requests {(ci['mem_res'] or 0):.0f}% uso {(ci['mem_use'] or 0):.0f}%"
                    if ci.get("enabled") and ci.get("cpu_res") is not None and ci.get("cpu_use") is not None else "desligado ou sem dados")
                 + (f"; sobram {c['spare_nodes']} nós" if c.get("spare_nodes") else ""))
    hi = [s for s in wl.get("ecs", []) if s.get("cpu_avg") is not None]
    if hi:
        low = sorted(hi, key=lambda s: s["cpu_avg"])[:5]
        L.append("- ECS com menor uso médio de CPU: " + ", ".join(f"{s['cluster']}/{s['service']} {s['cpu_avg']:.0f}%" for s in low))
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Motor de regras FinOps (etapa 2)")
    ap.add_argument("run_dir")
    ap.add_argument("--expected-regions", default="", help="regiões onde a conta deve operar (ex.: sa-east-1,us-east-1)")
    ap.add_argument("--thresholds", default="1000,300,50", help="USD/mês para CRITICAL,HIGH,MEDIUM")
    a = ap.parse_args()
    run = Run(a.run_dir)
    th = [float(x) for x in a.thresholds.split(",")]
    E = Engine(run, th)
    E.costs = None
    C = E.build_costs()
    Com = E.build_commitments()
    for fn in (E.rules_ec2, E.rules_asg, E.rules_elb, E.rules_eks, E.rules_ecs, E.rules_ecr, E.rules_rds, E.rules_elasticache,
               E.rules_opensearch, E.rules_s3, E.rules_cloudfront, E.rules_messaging, E.rules_route53, E.rules_apigw, E.rules_acm,
               E.rules_lambda, E.rules_observability, E.rules_data, E.rules_cicd, E.rules_governance, E.rules_iam):
        try:
            fn()
        except Exception as e:  # noqa - uma regra quebrada nao derruba a analise
            print(f"[analyze] aviso: {fn.__name__} falhou: {e!r}", file=sys.stderr)
    wl = {"eks": [], "ecs": []}
    for name, fn in (("eks", workloads.eks), ("ecs", workloads.ecs), (None, workloads.rds_storage), (None, workloads.ebs_no_io)):
        try:
            res = fn(E)
            if name:
                wl[name] = res
        except Exception as e:  # noqa
            print(f"[analyze] aviso: {fn.__name__} falhou: {e!r}", file=sys.stderr)
    expected = {x.strip() for x in a.expected_regions.split(",") if x.strip()}
    E.rules_regions(expected)
    native = E.import_native()
    E.rules_costs()
    E.rules_commitments()
    workloads.commitments_note(E)
    E.dedupe_totals()
    inv = inventory(run)
    cov = coverage(run, native)
    cov["thresholds"] = th
    lm = C.get("last_month") if C.get("available") else None
    uncovered = []
    if lm:
        for x in C["monthly_by_service"]:
            if x["month"] == lm and x["amount"] >= 10 and not any(k.lower() in x["service"].lower() for k in COVERED_CE):
                uncovered.append({"service": x["service"], "amount": x["amount"]})
    uncovered.sort(key=lambda x: -x["amount"])
    C["services_without_rules"] = uncovered
    est = resource_estimates(run)
    cost_views.build(run, C, est)
    wa = wa_auto(E, C, Com)
    fo = finops_auto(E, C, Com, native)
    E.findings.sort(key=lambda f: (SEVS.index(f["severity"]), -(f["monthly_savings"] or 0)))
    outs = {"findings.json": E.findings, "versions.json": E.versions, "costs.json": C, "commitments.json": Com, "inventory.json": inv,
            "coverage.json": cov, "wa_auto.json": wa, "finops_auto.json": fo, "native.json": native,
            "tags.json": resource_index.taggable(run, est), "workloads.json": wl, "resources.json": resource_index.index(run)}
    for fn, data in outs.items():
        with open(os.path.join(a.run_dir, fn), "w") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1, default=str)
    with open(os.path.join(a.run_dir, "llm_digest.md"), "w") as fh:
        fh.write(digest(E, C, Com, inv, cov, wa, fo, native, uncovered))
        fh.write(digest_v3(C, wl))
    cnt = {s: sum(1 for f in E.findings if f["severity"] == s) for s in SEVS}
    tot = sum(f["monthly_savings"] or 0 for f in E.findings if f.get("in_total"))
    print(f"[analyze] {len(E.findings)} achados {cnt}; economia somável {fmt_usd(tot)}/mês; custo último mês {fmt_usd(C.get('last_month_total'))}")


if __name__ == "__main__":
    main()
