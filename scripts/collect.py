#!/usr/bin/env python3
"""
collect.py - Coleta READ-ONLY de dados de custo, uso e configuracao de UMA conta AWS (etapa 1 da skill aws-finops-audit).

So usa verbos de leitura (describe/list/get/batch-get). Nunca cria, altera ou apaga recursos.
Nao grava valores de variaveis de ambiente, stage variables ou segredos (apenas nomes).

Uso:
  python3 collect.py --profile pagamentos-dev --out ./finops-out
  python3 collect.py --profile pagamentos-prd --ambiente PRD --regions sa-east-1,us-east-1
  python3 collect.py --profile x --skip cost_explorer      # sem Cost Explorer (cada chamada custa US$ 0,01)

Saida:
  <out>/<account_id>/<timestamp>/raw/<coletor>.json   ({regiao: dados} ou {"global": dados})
  <out>/<account_id>/<timestamp>/meta.json            (conta, alias, ambiente, regioes, erros, contadores)
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError, BotoCoreError
except ImportError:
    sys.exit("boto3 nao encontrado. Instale com: pip install boto3")

TOOL_VERSION = "3.0.0"
GLOBAL = "global"
CE_REGION = "us-east-1"

ACCESS_DENIED = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "AuthorizationError",
                 "Forbidden", "AccessDeniedFault", "UnauthorizedException", "UnrecognizedClientException"}
NOT_ENABLED = {"SubscriptionRequiredException", "OptInRequired", "OptInRequiredException", "InvalidAccessException",
               "DataUnavailableException", "ResourceNotFoundException", "BillingViewNotFound",
               "UnsupportedOperation", "InvalidAction", "NotEnrolled"}
ENV_HINTS = [("PRD", r"(^|[-_.])(prd|prod|producao|production|prod\d)([-_.]|$)"),
             ("HML", r"(^|[-_.])(hml|hom|homolog|homologacao|stg|stage|staging|qa|uat|preprod)([-_.]|$)"),
             ("TOOLS", r"(^|[-_.])(tools|tooling|shared|cicd|devops|pipeline|ferramentas)([-_.]|$)"),
             ("DEV", r"(^|[-_.])(dev|desenv|develop|development|sandbox|sbx|lab)([-_.]|$)")]
SECRET_KEYS = {"Environment", "environment", "Variables", "variables", "environmentVariables", "stageVariables",
               "secrets", "Secrets", "EnvironmentVariables"}


def jdefault(o):
    if isinstance(o, (dt.datetime, dt.date)):
        return o.isoformat()
    if isinstance(o, bytes):
        return o.decode("utf-8", "replace")
    if isinstance(o, set):
        return sorted(o)
    return str(o)


def scrub(obj):
    """Remove VALORES de variaveis de ambiente/segredos, mantendo so os nomes."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in SECRET_KEYS:
                if isinstance(v, dict):
                    inner = v.get("Variables") if isinstance(v.get("Variables"), dict) else v
                    out[k] = {"names": sorted(inner.keys())} if isinstance(inner, dict) else {"names": []}
                elif isinstance(v, list):
                    out[k] = {"names": sorted({str(i.get("name") or i.get("Name") or "") for i in v if isinstance(i, dict)})}
                else:
                    out[k] = "<removido>"
            else:
                out[k] = scrub(v)
        return out
    if isinstance(obj, list):
        return [scrub(i) for i in obj]
    return obj


def dig(d, path, default=None):
    cur = d
    for p in path.split("."):
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return default
    return cur


def chunks(lst, n):
    for i in range(0, len(lst), n):
        yield lst[i:i + n]


def guess_env(alias):
    a = (alias or "").lower()
    for env, rx in ENV_HINTS:
        if re.search(rx, a):
            return env
    return "DESCONHECIDO"


class Ctx:
    def __init__(self, session, account_id, max_items, metric_days):
        self.session = session
        self.account_id = account_id
        self.max_items = max_items
        self.metric_days = metric_days
        self.errors = []
        self.calls = {"ok": 0, "failed": 0}
        self._lock = threading.Lock()
        self._clients = {}
        self.cfg = Config(retries={"max_attempts": 10, "mode": "adaptive"}, read_timeout=60, connect_timeout=10,
                          user_agent_extra="aws-finops-audit-skill/" + TOOL_VERSION)

    def client(self, svc, region):
        key = (svc, region)
        with self._lock:
            if key not in self._clients:
                self._clients[key] = self.session.client(svc, region_name=region, config=self.cfg)
            return self._clients[key]

    def _err(self, svc, region, op, e):
        code, msg = "Exception", str(e)
        if isinstance(e, ClientError):
            code = e.response.get("Error", {}).get("Code", "ClientError")
            msg = e.response.get("Error", {}).get("Message", "")
        kind = "access_denied" if code in ACCESS_DENIED else ("not_enabled" if code in NOT_ENABLED else "error")
        with self._lock:
            self.calls["failed"] += 1
            self.errors.append({"service": svc, "region": region, "operation": op, "code": code,
                                "kind": kind, "message": (msg or "")[:300]})
        return code

    def call(self, c, op, region, ignore=(), **kw):
        svc = c.meta.service_model.service_name
        try:
            r = getattr(c, op)(**kw)
            with self._lock:
                self.calls["ok"] += 1
            return r
        except ClientError as e:
            if e.response.get("Error", {}).get("Code", "") in ignore:
                return None
            self._err(svc, region, op, e)
        except (BotoCoreError, Exception) as e:  # noqa
            self._err(svc, region, op, e)
        return None

    def pages(self, c, op, key, region, ignore=(), limit=None, **kw):
        """Paginacao automatica. `key` aceita caminho com ponto (DistributionList.Items). Retorna lista ou None."""
        svc = c.meta.service_model.service_name
        limit = limit or self.max_items
        out = []
        try:
            if c.can_paginate(op):
                for page in c.get_paginator(op).paginate(**kw):
                    out.extend(dig(page, key, []) or [])
                    if len(out) >= limit:
                        break
            else:
                out.extend(dig(getattr(c, op)(**kw), key, []) or [])
            with self._lock:
                self.calls["ok"] += 1
            return out[:limit]
        except ClientError as e:
            if e.response.get("Error", {}).get("Code", "") in ignore:
                return []
            self._err(svc, region, op, e)
        except (BotoCoreError, Exception) as e:  # noqa
            self._err(svc, region, op, e)
        return None

    def tokens(self, c, op, key, region, tin="nextToken", tout="nextToken", **kw):
        """Paginacao manual por token (APIs sem paginator no boto3)."""
        out, token = [], None
        for _ in range(200):
            args = dict(kw)
            if token:
                args[tin] = token
            r = self.call(c, op, region, **args)
            if r is None:
                return None if not out else out
            out.extend(dig(r, key, []) or [])
            token = r.get(tout)
            if not token or len(out) >= self.max_items:
                break
        return out


def tags_dict(tags):
    if isinstance(tags, dict):
        return tags
    out = {}
    for t in tags or []:
        k = t.get("Key", t.get("key"))
        if k is not None:
            out[k] = t.get("Value", t.get("value", ""))
    return out


# ----------------------------------------------------------------------------------------------
# Coletores GLOBAIS
# ----------------------------------------------------------------------------------------------

def g_s3(ctx):
    c = ctx.client("s3", "us-east-1")
    r = ctx.call(c, "list_buckets", GLOBAL)
    buckets = []
    for b in (r or {}).get("Buckets", [])[:ctx.max_items]:
        name = b["Name"]
        loc = ctx.call(c, "get_bucket_location", GLOBAL, Bucket=name)
        region = (loc or {}).get("LocationConstraint") or "us-east-1"
        if region == "EU":
            region = "eu-west-1"
        rc = ctx.client("s3", region)
        lc = ctx.call(rc, "get_bucket_lifecycle_configuration", region,
                      ignore=("NoSuchLifecycleConfiguration",), Bucket=name)
        ver = ctx.call(rc, "get_bucket_versioning", region, Bucket=name)
        itc = ctx.call(rc, "list_bucket_intelligent_tiering_configurations", region, Bucket=name)
        tg = ctx.call(rc, "get_bucket_tagging", region, ignore=("NoSuchTagSet",), Bucket=name)
        buckets.append({
            "Name": name, "CreationDate": b.get("CreationDate"), "Region": region,
            "LifecycleRules": (lc or {}).get("Rules", []),
            "Versioning": (ver or {}).get("Status", "Disabled"),
            "IntelligentTieringConfigs": len((itc or {}).get("IntelligentTieringConfigurationList", []) or []),
            "Tags": tags_dict((tg or {}).get("TagSet", [])),
        })
    return {"buckets": buckets}


def g_route53(ctx):
    c = ctx.client("route53", "us-east-1")
    zones = ctx.pages(c, "list_hosted_zones", "HostedZones", GLOBAL) or []
    out = []
    for z in zones:
        zid = z["Id"].split("/")[-1]
        recs = ctx.pages(c, "list_resource_record_sets", "ResourceRecordSets", GLOBAL, limit=2000, HostedZoneId=zid) or []
        slim = []
        for rr in recs:
            slim.append({"Name": rr.get("Name"), "Type": rr.get("Type"),
                         "AliasTarget": (rr.get("AliasTarget") or {}).get("DNSName"),
                         "Values": [v.get("Value") for v in rr.get("ResourceRecords", [])][:5],
                         "HealthCheckId": rr.get("HealthCheckId")})
        vpcs = []
        if z.get("Config", {}).get("PrivateZone"):
            hz = ctx.call(c, "get_hosted_zone", GLOBAL, Id=zid)
            vpcs = (hz or {}).get("VPCs", [])
        out.append({"Id": zid, "Name": z.get("Name"), "Private": z.get("Config", {}).get("PrivateZone", False),
                    "ResourceRecordSetCount": z.get("ResourceRecordSetCount"), "Records": slim, "VPCs": vpcs})
    hcs = ctx.pages(c, "list_health_checks", "HealthChecks", GLOBAL) or []
    return {"zones": out, "health_checks": hcs}


def g_cloudfront(ctx):
    c = ctx.client("cloudfront", "us-east-1")
    items = ctx.pages(c, "list_distributions", "DistributionList.Items", GLOBAL) or []
    out = []
    for d in items:
        dcb = d.get("DefaultCacheBehavior", {})
        out.append({"Id": d["Id"], "DomainName": d.get("DomainName"), "Enabled": d.get("Enabled"),
                    "Status": d.get("Status"), "PriceClass": d.get("PriceClass"),
                    "Aliases": (d.get("Aliases") or {}).get("Items", []),
                    "Origins": [{"Id": o.get("Id"), "DomainName": o.get("DomainName"),
                                 "OriginShield": (o.get("OriginShield") or {}).get("Enabled", False)}
                                for o in (d.get("Origins") or {}).get("Items", [])],
                    "Compress": dcb.get("Compress"), "CachePolicyId": dcb.get("CachePolicyId"),
                    "ViewerProtocolPolicy": dcb.get("ViewerProtocolPolicy"),
                    "WebACLId": d.get("WebACLId"), "HttpVersion": d.get("HttpVersion"),
                    "LastModifiedTime": d.get("LastModifiedTime")})
    return {"distributions": out}


def g_iam(ctx):
    c = ctx.client("iam", "us-east-1")
    roles = ctx.pages(c, "list_roles", "Roles", GLOBAL) or []
    slim_roles = []
    for r in roles[: min(len(roles), 1500)]:
        if r.get("Path", "").startswith("/aws-service-role/"):
            continue
        g = ctx.call(c, "get_role", GLOBAL, RoleName=r["RoleName"])
        rl = dig(g or {}, "Role.RoleLastUsed", {}) or {}
        slim_roles.append({"RoleName": r["RoleName"], "Path": r.get("Path"), "CreateDate": r.get("CreateDate"),
                           "LastUsedDate": rl.get("LastUsedDate"), "LastUsedRegion": rl.get("Region")})
    users = ctx.pages(c, "list_users", "Users", GLOBAL) or []
    slim_users = []
    for u in users:
        keys = ctx.pages(c, "list_access_keys", "AccessKeyMetadata", GLOBAL, UserName=u["UserName"]) or []
        kinfo = []
        for k in keys:
            lu = ctx.call(c, "get_access_key_last_used", GLOBAL, AccessKeyId=k["AccessKeyId"])
            kinfo.append({"Id": k["AccessKeyId"][-4:], "Status": k.get("Status"), "CreateDate": k.get("CreateDate"),
                          "LastUsedDate": dig(lu or {}, "AccessKeyLastUsed.LastUsedDate")})
        slim_users.append({"UserName": u["UserName"], "CreateDate": u.get("CreateDate"),
                           "PasswordLastUsed": u.get("PasswordLastUsed"), "AccessKeys": kinfo})
    pols = ctx.pages(c, "list_policies", "Policies", GLOBAL, Scope="Local") or []
    slim_pols = [{"PolicyName": p["PolicyName"], "AttachmentCount": p.get("AttachmentCount", 0),
                  "UpdateDate": p.get("UpdateDate")} for p in pols]
    aliases = ctx.call(c, "list_account_aliases", GLOBAL)
    return {"roles": slim_roles, "users": slim_users, "policies": slim_pols,
            "aliases": (aliases or {}).get("AccountAliases", [])}


def g_organizations(ctx):
    c = ctx.client("organizations", "us-east-1")
    r = ctx.call(c, "describe_organization", GLOBAL, ignore=("AWSOrganizationsNotInUseException",))
    # politica de tags efetiva da conta (le a politica, nao altera)
    tp = ctx.call(c, "describe_effective_policy", GLOBAL, PolicyType="TAG_POLICY",
                  ignore=("EffectivePolicyNotFoundException", "AWSOrganizationsNotInUseException", "TargetNotFoundException"))
    content = (((tp or {}).get("EffectivePolicy") or {}).get("PolicyContent"))
    try:
        content = json.loads(content) if isinstance(content, str) else content
    except ValueError:
        content = None
    return {"organization": (r or {}).get("Organization"), "tag_policy": content}


def g_shield(ctx):
    c = ctx.client("shield", "us-east-1")
    r = ctx.call(c, "get_subscription_state", GLOBAL)
    return {"state": (r or {}).get("SubscriptionState")}


def _month_floor(d):
    return d.replace(day=1)


def _add_months(d, n):
    y, m = d.year, d.month + n
    while m <= 0:
        m += 12
        y -= 1
    while m > 12:
        m -= 12
        y += 1
    return d.replace(year=y, month=m, day=1)


def g_cost_explorer(ctx, months=6, tag_key=None, metric="UnblendedCost", tag_keys=None):
    c = ctx.client("ce", CE_REGION)
    today = dt.date.today()
    cur = _month_floor(today)
    start = _add_months(cur, -months)
    last_start, last_end = _add_months(cur, -1), cur
    tp_all = {"Start": start.isoformat(), "End": today.isoformat() if today > cur else cur.isoformat()}
    tp_last = {"Start": last_start.isoformat(), "End": last_end.isoformat()}
    no_credit = {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund", "Tax"]}}}
    out = {"metric": metric, "period": tp_all, "last_full_month": tp_last}

    def cau(**kw):
        res, token = [], None
        for _ in range(20):
            if token:
                kw["NextPageToken"] = token
            r = ctx.call(c, "get_cost_and_usage", CE_REGION, **kw)
            if r is None:
                return None
            res.extend(r.get("ResultsByTime", []))
            token = r.get("NextPageToken")
            if not token:
                break
        return res

    out["monthly_by_service"] = cau(TimePeriod=tp_all, Granularity="MONTHLY", Metrics=[metric], Filter=no_credit,
                                    GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}])
    out["last_month_by_region"] = cau(TimePeriod=tp_last, Granularity="MONTHLY", Metrics=[metric], Filter=no_credit,
                                      GroupBy=[{"Type": "DIMENSION", "Key": "REGION"}])
    out["last_month_by_usage_type"] = cau(TimePeriod=tp_last, Granularity="MONTHLY", Metrics=[metric, "UsageQuantity"],
                                          Filter=no_credit, GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"},
                                                                     {"Type": "DIMENSION", "Key": "USAGE_TYPE"}])
    d_start = today - dt.timedelta(days=30)
    out["daily"] = cau(TimePeriod={"Start": d_start.isoformat(), "End": today.isoformat()}, Granularity="DAILY",
                       Metrics=[metric], Filter=no_credit)
    # tags de alocacao de custo
    tags = ctx.call(c, "list_cost_allocation_tags", CE_REGION, Status="Active")
    active = [t["TagKey"] for t in (tags or {}).get("CostAllocationTags", [])]
    out["active_cost_allocation_tags"] = active
    pref = [tag_key] if tag_key else []
    pref += ["CostCenter", "cost-center", "CentroDeCusto", "centro-custo", "Produto", "product", "Product",
             "Application", "application", "Projeto", "project", "Project", "Squad", "squad", "Owner", "owner"]
    chosen = next((k for k in pref if k and k in active), active[0] if active else None)
    out["tag_key"] = chosen
    if chosen:
        out["last_month_by_tag"] = cau(TimePeriod=tp_last, Granularity="MONTHLY", Metrics=[metric], Filter=no_credit,
                                       GroupBy=[{"Type": "TAG", "Key": chosen}])
    # v3: uma chamada por chave de alocacao da politica de tags (mes fechado e mes corrente)
    tp_mtd = {"Start": cur.isoformat(), "End": today.isoformat()} if today > cur else None
    out["by_tag"], out["mtd_by_tag"] = {}, {}
    for k in [x for x in (tag_keys or []) if x in active][:4]:
        out["by_tag"][k] = cau(TimePeriod=tp_last, Granularity="MONTHLY", Metrics=[metric], Filter=no_credit,
                               GroupBy=[{"Type": "TAG", "Key": k}])
        if tp_mtd:
            out["mtd_by_tag"][k] = cau(TimePeriod=tp_mtd, Granularity="MONTHLY", Metrics=[metric], Filter=no_credit,
                                       GroupBy=[{"Type": "TAG", "Key": k}])
    out["tag_keys_requested"] = list(tag_keys or [])
    # quem criou o que esta sem a primeira tag obrigatoria (aws:createdBy ativada na conta pagadora)
    first = next((x for x in (tag_keys or []) if x), None)
    if first and "aws:createdBy" in active:
        out["untagged_by_creator"] = cau(TimePeriod=tp_last, Granularity="MONTHLY", Metrics=[metric],
                                         Filter={"And": [no_credit, {"Tags": {"Key": first, "MatchOptions": ["ABSENT"]}}]},
                                         GroupBy=[{"Type": "TAG", "Key": "aws:createdBy"}])
        out["untagged_key"] = first
    cats = ctx.call(c, "list_cost_category_definitions", CE_REGION) or {}
    out["cost_categories"] = [x.get("Name") for x in cats.get("CostCategoryReferences", []) if x.get("Name")]
    out["by_cost_category"] = {}
    for name in out["cost_categories"][:2]:
        out["by_cost_category"][name] = cau(TimePeriod=tp_last, Granularity="MONTHLY", Metrics=[metric], Filter=no_credit,
                                            GroupBy=[{"Type": "COST_CATEGORY", "Key": name}])
    # previsao: resto do mes corrente e proximos 3 meses (intervalo de 80%)
    fmetric = {"UnblendedCost": "UNBLENDED_COST", "AmortizedCost": "AMORTIZED_COST", "NetAmortizedCost": "NET_AMORTIZED_COST",
               "NetUnblendedCost": "NET_UNBLENDED_COST"}.get(metric, "UNBLENDED_COST")
    nxt = _add_months(cur, 1)
    out["forecast_rest_of_month"] = None
    if today + dt.timedelta(days=1) < nxt:
        out["forecast_rest_of_month"] = ctx.call(c, "get_cost_forecast", CE_REGION, ignore=("DataUnavailableException",),
                                                 TimePeriod={"Start": (today + dt.timedelta(days=1)).isoformat(), "End": nxt.isoformat()},
                                                 Metric=fmetric, Granularity="MONTHLY", PredictionIntervalLevel=80)
    out["forecast_next_3"] = ctx.call(c, "get_cost_forecast", CE_REGION, ignore=("DataUnavailableException",),
                                      TimePeriod={"Start": nxt.isoformat(), "End": _add_months(cur, 4).isoformat()},
                                      Metric=fmetric, Granularity="MONTHLY", PredictionIntervalLevel=80)
    # ultimos 14 dias por servico (pauta semanal) e por recurso (exige dados por recurso ligados no Cost Explorer)
    d14 = {"Start": (today - dt.timedelta(days=14)).isoformat(), "End": today.isoformat()}
    out["daily_by_service_14d"] = cau(TimePeriod=d14, Granularity="DAILY", Metrics=[metric], Filter=no_credit,
                                      GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}])
    res14 = []
    for svc in ("Amazon Elastic Compute Cloud - Compute", "Amazon Relational Database Service", "Amazon OpenSearch Service",
                "Amazon ElastiCache", "Amazon Simple Storage Service", "EC2 - Other"):
        r = ctx.call(c, "get_cost_and_usage_with_resources", CE_REGION,
                     ignore=("DataUnavailableException", "ValidationException", "BillExpirationException"),
                     TimePeriod=d14, Granularity="DAILY", Metrics=[metric],
                     Filter={"Dimensions": {"Key": "SERVICE", "Values": [svc]}},
                     GroupBy=[{"Type": "DIMENSION", "Key": "RESOURCE_ID"}])
        if r is None:
            break
        res14.append({"service": svc, "results": r.get("ResultsByTime", [])})
    out["resources_14d"] = res14 or None
    lb30 = {"Start": (today - dt.timedelta(days=30)).isoformat(), "End": today.isoformat()}
    out["sp_coverage"] = ctx.call(c, "get_savings_plans_coverage", CE_REGION, TimePeriod=lb30, Granularity="MONTHLY")
    out["sp_utilization"] = ctx.call(c, "get_savings_plans_utilization", CE_REGION, TimePeriod=lb30,
                                     ignore=("DataUnavailableException",))
    out["ri_coverage"] = {}
    for svc in ("Amazon Elastic Compute Cloud - Compute", "Amazon Relational Database Service", "Amazon ElastiCache",
                "Amazon OpenSearch Service", "Amazon Redshift"):
        out["ri_coverage"][svc] = ctx.call(c, "get_reservation_coverage", CE_REGION, TimePeriod=lb30,
                                           Filter={"Dimensions": {"Key": "SERVICE", "Values": [svc]}})
    out["ri_utilization"] = ctx.call(c, "get_reservation_utilization", CE_REGION, TimePeriod=lb30,
                                     ignore=("DataUnavailableException",))
    out["sp_recommendation"] = ctx.call(c, "get_savings_plans_purchase_recommendation", CE_REGION,
                                        SavingsPlansType="COMPUTE_SP", TermInYears="ONE_YEAR", PaymentOption="NO_UPFRONT",
                                        LookbackPeriodInDays="THIRTY_DAYS", AccountScope="LINKED")
    out["ri_recommendations"] = {}
    for svc in ("Amazon Relational Database Service", "Amazon ElastiCache", "Amazon OpenSearch Service", "Amazon Redshift"):
        out["ri_recommendations"][svc] = ctx.call(c, "get_reservation_purchase_recommendation", CE_REGION, Service=svc,
                                                  TermInYears="ONE_YEAR", PaymentOption="NO_UPFRONT",
                                                  LookbackPeriodInDays="THIRTY_DAYS", AccountScope="LINKED")
    out["rightsizing"] = ctx.call(c, "get_rightsizing_recommendation", CE_REGION, Service="AmazonEC2",
                                  Configuration={"RecommendationTarget": "SAME_INSTANCE_FAMILY", "BenefitsConsidered": True})
    out["anomaly_monitors"] = (ctx.call(c, "get_anomaly_monitors", CE_REGION) or {}).get("AnomalyMonitors")
    an = ctx.call(c, "get_anomalies", CE_REGION, DateInterval={"StartDate": (today - dt.timedelta(days=90)).isoformat(),
                                                               "EndDate": today.isoformat()})
    out["anomalies"] = (an or {}).get("Anomalies")
    return out


def g_savingsplans(ctx):
    c = ctx.client("savingsplans", "us-east-1")
    r = ctx.call(c, "describe_savings_plans", GLOBAL, states=["active", "queued", "payment-pending"])
    return {"savings_plans": (r or {}).get("savingsPlans")}


def g_budgets(ctx):
    c = ctx.client("budgets", "us-east-1")
    r = ctx.pages(c, "describe_budgets", "Budgets", GLOBAL, AccountId=ctx.account_id, ignore=("NotFoundException",))
    return {"budgets": r}


def g_trusted_advisor(ctx):
    out = {"source": None, "checks": None}
    c = ctx.client("trustedadvisor", "us-east-1")
    recs = ctx.pages(c, "list_recommendations", "recommendationSummaries", GLOBAL, pillar="cost_optimizing")
    if recs is not None:
        out["source"] = "trustedadvisor"
        out["checks"] = [{"name": r.get("name"), "status": r.get("status"), "pillars": r.get("pillars"),
                          "resources": r.get("resourcesAggregates"),
                          "savings": dig(r, "pillarSpecificAggregates.costOptimizing.estimatedMonthlySavings"),
                          "source": r.get("source"), "lastUpdatedAt": r.get("lastUpdatedAt")} for r in recs]
        return out
    s = ctx.client("support", "us-east-1")
    checks = ctx.call(s, "describe_trusted_advisor_checks", GLOBAL, language="en")
    if checks:
        cost = [ch for ch in checks.get("checks", []) if ch.get("category") == "cost_optimizing"]
        sums = ctx.call(s, "describe_trusted_advisor_check_summaries", GLOBAL, checkIds=[ch["id"] for ch in cost]) or {}
        by_id = {x["checkId"]: x for x in sums.get("summaries", [])}
        out["source"] = "support"
        out["checks"] = [{"name": ch["name"], "status": by_id.get(ch["id"], {}).get("status"),
                          "resources": by_id.get(ch["id"], {}).get("resourcesSummary"),
                          "savings": dig(by_id.get(ch["id"], {}), "categorySpecificSummary.costOptimizing.estimatedMonthlySavings")}
                         for ch in cost]
    return out


def g_cost_optimization_hub(ctx):
    c = ctx.client("cost-optimization-hub", "us-east-1")
    st = ctx.call(c, "list_enrollment_statuses", GLOBAL)
    recs = ctx.tokens(c, "list_recommendations", "items", GLOBAL)
    return {"enrollment": (st or {}).get("items"), "recommendations": recs}


def g_health(ctx):
    c = ctx.client("health", "us-east-1")
    ev = ctx.pages(c, "describe_events", "events", GLOBAL,
                   filter={"eventTypeCategories": ["scheduledChange", "accountNotification"],
                           "eventStatusCodes": ["open", "upcoming"]})
    return {"events": ev}


# ----------------------------------------------------------------------------------------------
# Coletores REGIONAIS
# ----------------------------------------------------------------------------------------------

def r_ec2(ctx, r):
    c = ctx.client("ec2", r)
    inst = []
    for res in ctx.pages(c, "describe_instances", "Reservations", r) or []:
        for i in res.get("Instances", []):
            inst.append({"InstanceId": i["InstanceId"], "InstanceType": i.get("InstanceType"),
                         "State": dig(i, "State.Name"), "LaunchTime": i.get("LaunchTime"),
                         "StateTransitionReason": i.get("StateTransitionReason"),
                         "PlatformDetails": i.get("PlatformDetails"), "Platform": i.get("Platform"),
                         "Architecture": i.get("Architecture"), "InstanceLifecycle": i.get("InstanceLifecycle", "on-demand"),
                         "PublicIpAddress": i.get("PublicIpAddress"), "AvailabilityZone": dig(i, "Placement.AvailabilityZone"),
                         "VpcId": i.get("VpcId"), "SubnetId": i.get("SubnetId"), "ImageId": i.get("ImageId"),
                         "Monitoring": dig(i, "Monitoring.State"),
                         "Volumes": [dig(b, "Ebs.VolumeId") for b in i.get("BlockDeviceMappings", []) if dig(b, "Ebs.VolumeId")],
                         "Tags": tags_dict(i.get("Tags"))})
    types = sorted({i["InstanceType"] for i in inst if i.get("InstanceType")})
    tinfo = {}
    for ch in chunks(types, 100):
        res = ctx.call(c, "describe_instance_types", r, InstanceTypes=ch)
        for t in (res or {}).get("InstanceTypes", []):
            tinfo[t["InstanceType"]] = {"vcpu": dig(t, "VCpuInfo.DefaultVCpus"), "mem_mib": dig(t, "MemoryInfo.SizeInMiB"),
                                        "current_generation": t.get("CurrentGeneration"),
                                        "arch": dig(t, "ProcessorInfo.SupportedArchitectures")}
    vols = [{"VolumeId": v["VolumeId"], "Size": v.get("Size"), "VolumeType": v.get("VolumeType"), "Iops": v.get("Iops"),
             "Throughput": v.get("Throughput"), "State": v.get("State"), "CreateTime": v.get("CreateTime"),
             "Attachments": [a.get("InstanceId") for a in v.get("Attachments", [])], "SnapshotId": v.get("SnapshotId"),
             "Tags": tags_dict(v.get("Tags"))} for v in ctx.pages(c, "describe_volumes", "Volumes", r) or []]
    snaps = [{"SnapshotId": s["SnapshotId"], "VolumeId": s.get("VolumeId"), "VolumeSize": s.get("VolumeSize"),
              "StartTime": s.get("StartTime"), "Description": (s.get("Description") or "")[:160],
              "StorageTier": s.get("StorageTier"), "Tags": tags_dict(s.get("Tags"))}
             for s in ctx.pages(c, "describe_snapshots", "Snapshots", r, OwnerIds=["self"]) or []]
    imgs = [{"ImageId": i["ImageId"], "Name": i.get("Name"), "CreationDate": i.get("CreationDate"), "State": i.get("State"),
             "Snapshots": [dig(b, "Ebs.SnapshotId") for b in i.get("BlockDeviceMappings", []) if dig(b, "Ebs.SnapshotId")],
             "Tags": tags_dict(i.get("Tags"))}
            for i in (ctx.call(c, "describe_images", r, Owners=["self"]) or {}).get("Images", [])]
    addrs = [{"AllocationId": a.get("AllocationId"), "PublicIp": a.get("PublicIp"), "AssociationId": a.get("AssociationId"),
              "InstanceId": a.get("InstanceId"), "NetworkInterfaceId": a.get("NetworkInterfaceId"),
              "Tags": tags_dict(a.get("Tags"))}
             for a in (ctx.call(c, "describe_addresses", r) or {}).get("Addresses", [])]
    nats = [{"NatGatewayId": n["NatGatewayId"], "State": n.get("State"), "VpcId": n.get("VpcId"), "SubnetId": n.get("SubnetId"),
             "ConnectivityType": n.get("ConnectivityType"), "CreateTime": n.get("CreateTime"), "Tags": tags_dict(n.get("Tags"))}
            for n in ctx.pages(c, "describe_nat_gateways", "NatGateways", r) or []]
    vpces = [{"VpcEndpointId": e["VpcEndpointId"], "VpcEndpointType": e.get("VpcEndpointType"), "ServiceName": e.get("ServiceName"),
              "VpcId": e.get("VpcId"), "SubnetIds": e.get("SubnetIds", []), "State": e.get("State"),
              "CreationTimestamp": e.get("CreationTimestamp")}
             for e in ctx.pages(c, "describe_vpc_endpoints", "VpcEndpoints", r) or []]
    enis = [{"NetworkInterfaceId": n["NetworkInterfaceId"], "Status": n.get("Status"), "InterfaceType": n.get("InterfaceType"),
             "Groups": [g.get("GroupId") for g in n.get("Groups", [])], "PublicIp": dig(n, "Association.PublicIp"),
             "IpOwnerId": dig(n, "Association.IpOwnerId"), "Description": (n.get("Description") or "")[:120],
             "InstanceId": dig(n, "Attachment.InstanceId"), "RequesterManaged": n.get("RequesterManaged")}
            for n in ctx.pages(c, "describe_network_interfaces", "NetworkInterfaces", r) or []]
    sgs = []
    for g in ctx.pages(c, "describe_security_groups", "SecurityGroups", r) or []:
        perms = []
        for p in g.get("IpPermissions", []):
            perms.append({"Proto": p.get("IpProtocol"), "From": p.get("FromPort"), "To": p.get("ToPort"),
                          "Cidrs": [x.get("CidrIp") for x in p.get("IpRanges", [])] + [x.get("CidrIpv6") for x in p.get("Ipv6Ranges", [])]})
        sgs.append({"GroupId": g["GroupId"], "GroupName": g.get("GroupName"), "VpcId": g.get("VpcId"), "Ingress": perms,
                    "Tags": tags_dict(g.get("Tags"))})
    subnets = [{"SubnetId": s["SubnetId"], "AvailabilityZone": s.get("AvailabilityZone"), "VpcId": s.get("VpcId")}
               for s in ctx.pages(c, "describe_subnets", "Subnets", r) or []]
    vpcs = [{"VpcId": v["VpcId"], "IsDefault": v.get("IsDefault"), "CidrBlock": v.get("CidrBlock"), "Tags": tags_dict(v.get("Tags"))}
            for v in ctx.pages(c, "describe_vpcs", "Vpcs", r) or []]
    lts = []
    for lt in (ctx.pages(c, "describe_launch_templates", "LaunchTemplates", r) or [])[:300]:
        v = ctx.call(c, "describe_launch_template_versions", r, LaunchTemplateId=lt["LaunchTemplateId"], Versions=["$Latest"])
        img = dig(((v or {}).get("LaunchTemplateVersions") or [{}])[0], "LaunchTemplateData.ImageId")
        lts.append({"LaunchTemplateId": lt["LaunchTemplateId"], "Name": lt.get("LaunchTemplateName"), "ImageId": img})
    tgw = [{"Id": a.get("TransitGatewayAttachmentId"), "Type": a.get("ResourceType"), "State": a.get("State"),
            "ResourceId": a.get("ResourceId")} for a in ctx.pages(c, "describe_transit_gateway_attachments",
                                                                  "TransitGatewayAttachments", r) or []]
    vpn = [{"VpnConnectionId": v.get("VpnConnectionId"), "State": v.get("State"),
            "Tunnels": [t.get("Status") for t in v.get("VgwTelemetry", [])]}
           for v in (ctx.call(c, "describe_vpn_connections", r) or {}).get("VpnConnections", [])]
    cvpn = []
    for e in ctx.pages(c, "describe_client_vpn_endpoints", "ClientVpnEndpoints", r) or []:
        tn = ctx.pages(c, "describe_client_vpn_target_networks", "ClientVpnTargetNetworks", r,
                       ClientVpnEndpointId=e["ClientVpnEndpointId"]) or []
        cvpn.append({"Id": e["ClientVpnEndpointId"], "Status": dig(e, "Status.Code"), "Associations": len(tn)})
    ris = [{"Id": x.get("ReservedInstancesId"), "InstanceType": x.get("InstanceType"), "Count": x.get("InstanceCount"),
            "End": x.get("End"), "OfferingClass": x.get("OfferingClass"), "Scope": x.get("Scope")}
           for x in (ctx.call(c, "describe_reserved_instances", r, Filters=[{"Name": "state", "Values": ["active"]}]) or {})
           .get("ReservedInstances", [])]
    return {"instances": inst, "instance_types": tinfo, "volumes": vols, "snapshots": snaps, "images": imgs,
            "addresses": addrs, "nat_gateways": nats, "vpc_endpoints": vpces, "enis": enis, "security_groups": sgs,
            "subnets": subnets, "vpcs": vpcs, "launch_templates": lts, "tgw_attachments": tgw, "vpn": vpn,
            "client_vpn": cvpn, "reserved_instances": ris}


def r_autoscaling(ctx, r):
    c = ctx.client("autoscaling", r)
    out = []
    for g in ctx.pages(c, "describe_auto_scaling_groups", "AutoScalingGroups", r) or []:
        mip = g.get("MixedInstancesPolicy") or {}
        dist = mip.get("InstancesDistribution") or {}
        out.append({"Name": g["AutoScalingGroupName"], "Min": g.get("MinSize"), "Max": g.get("MaxSize"),
                    "Desired": g.get("DesiredCapacity"), "Instances": [i.get("InstanceId") for i in g.get("Instances", [])],
                    "LaunchTemplate": dig(g, "LaunchTemplate.LaunchTemplateId") or dig(mip, "LaunchTemplate.LaunchTemplateSpecification.LaunchTemplateId"),
                    "Mixed": bool(mip), "OnDemandPct": dist.get("OnDemandPercentageAboveBaseCapacity", 100 if not mip else None),
                    "TargetGroupARNs": g.get("TargetGroupARNs", []), "Tags": tags_dict(g.get("Tags"))})
    # atividades de escala dos ultimos 14 dias nos grupos de nos de Kubernetes (autoscaler funcionando?)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=14)
    for g in out:
        tg = g["Tags"]
        if not any(k.startswith(("eks:", "k8s.io/cluster-autoscaler", "kubernetes.io/cluster")) for k in tg):
            continue
        acts = (ctx.call(c, "describe_scaling_activities", r, AutoScalingGroupName=g["Name"], MaxRecords=100) or {}).get("Activities", [])
        up = down = 0
        last = None
        for x in acts:
            t = x.get("StartTime")
            if isinstance(t, str):
                try:
                    t = dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
                except ValueError:
                    t = None
            if t is None or t < since:
                continue
            d = str(x.get("Description") or "")
            if d.startswith("Launching"):
                up += 1
            elif d.startswith("Terminating"):
                down += 1
            last = max(last, t) if last else t
        g["Activities14d"] = {"launch": up, "terminate": down, "last": last}
    return {"groups": out}


def r_elb(ctx, r):
    c = ctx.client("elbv2", r)
    lbs = []
    for lb in ctx.pages(c, "describe_load_balancers", "LoadBalancers", r) or []:
        ls = ctx.pages(c, "describe_listeners", "Listeners", r, LoadBalancerArn=lb["LoadBalancerArn"]) or []
        lbs.append({"Arn": lb["LoadBalancerArn"], "Name": lb.get("LoadBalancerName"), "Type": lb.get("Type"),
                    "Scheme": lb.get("Scheme"), "State": dig(lb, "State.Code"), "CreatedTime": lb.get("CreatedTime"),
                    "DNSName": lb.get("DNSName"), "AZs": len(lb.get("AvailabilityZones", [])), "Listeners": len(ls)})
    tgs = []
    for tg in ctx.pages(c, "describe_target_groups", "TargetGroups", r) or []:
        h = ctx.call(c, "describe_target_health", r, TargetGroupArn=tg["TargetGroupArn"]) or {}
        states = [dig(t, "TargetHealth.State") for t in h.get("TargetHealthDescriptions", [])]
        tgs.append({"Arn": tg["TargetGroupArn"], "Name": tg.get("TargetGroupName"), "TargetType": tg.get("TargetType"),
                    "LoadBalancerArns": tg.get("LoadBalancerArns", []), "Targets": len(states),
                    "Healthy": sum(1 for s in states if s == "healthy")})
    clbs = []
    cc = ctx.client("elb", r)
    for lb in ctx.pages(cc, "describe_load_balancers", "LoadBalancerDescriptions", r) or []:
        clbs.append({"Name": lb["LoadBalancerName"], "DNSName": lb.get("DNSName"), "CreatedTime": lb.get("CreatedTime"),
                     "Instances": len(lb.get("Instances", [])), "Listeners": len(lb.get("ListenerDescriptions", []))})
    return {"load_balancers": lbs, "target_groups": tgs, "classic": clbs}


def r_eks(ctx, r):
    c = ctx.client("eks", r)
    names = ctx.pages(c, "list_clusters", "clusters", r) or []
    clusters = []
    for n in names:
        d = (ctx.call(c, "describe_cluster", r, name=n) or {}).get("cluster", {})
        ngs = []
        for ng in ctx.pages(c, "list_nodegroups", "nodegroups", r, clusterName=n) or []:
            x = (ctx.call(c, "describe_nodegroup", r, clusterName=n, nodegroupName=ng) or {}).get("nodegroup", {})
            ngs.append({"Name": ng, "CapacityType": x.get("capacityType"), "InstanceTypes": x.get("instanceTypes"),
                        "AmiType": x.get("amiType"), "Version": x.get("version"), "ReleaseVersion": x.get("releaseVersion"),
                        "Scaling": x.get("scalingConfig"), "Status": x.get("status"), "Tags": x.get("tags", {})})
        fps = ctx.pages(c, "list_fargate_profiles", "fargateProfileNames", r, clusterName=n) or []
        addons = []
        for a in ctx.pages(c, "list_addons", "addons", r, clusterName=n) or []:
            ad = (ctx.call(c, "describe_addon", r, clusterName=n, addonName=a) or {}).get("addon", {})
            addons.append({"Name": a, "Version": ad.get("addonVersion"), "Status": ad.get("status")})
        logging = [t for lg in dig(d, "logging.clusterLogging", []) or [] if lg.get("enabled") for t in lg.get("types", [])]
        ci = None
        cw = ctx.client("cloudwatch", r)
        lm = ctx.call(cw, "list_metrics", r, Namespace="ContainerInsights", MetricName="pod_cpu_utilization",
                      Dimensions=[{"Name": "ClusterName", "Value": n}])
        if lm is not None:
            nss = sorted({dd["Value"] for m in lm.get("Metrics", []) for dd in m.get("Dimensions", []) if dd.get("Name") == "Namespace"})
            node = ctx.call(cw, "list_metrics", r, Namespace="ContainerInsights", MetricName="node_cpu_utilization",
                            Dimensions=[{"Name": "ClusterName", "Value": n}]) or {}
            ci = {"enabled": bool(lm.get("Metrics") or node.get("Metrics")), "namespaces": nss[:40]}
        clusters.append({"Name": n, "Version": d.get("version"), "PlatformVersion": d.get("platformVersion"), "ContainerInsights": ci,
                         "Status": d.get("status"), "CreatedAt": d.get("createdAt"),
                         "SupportType": dig(d, "upgradePolicy.supportType"), "Logging": logging,
                         "ComputeConfig": d.get("computeConfig"), "Nodegroups": ngs, "FargateProfiles": fps,
                         "Addons": addons, "Tags": d.get("tags", {})})
    versions = None
    if clusters:
        versions = ctx.pages(c, "describe_cluster_versions", "clusterVersions", r)
    return {"clusters": clusters, "cluster_versions": versions}


def r_ecs(ctx, r):
    c = ctx.client("ecs", r)
    arns = ctx.pages(c, "list_clusters", "clusterArns", r) or []
    clusters, services, taskdefs = [], [], {}
    for ch in chunks(arns, 100):
        d = ctx.call(c, "describe_clusters", r, clusters=ch, include=["SETTINGS", "STATISTICS"]) or {}
        for cl in d.get("clusters", []):
            clusters.append({"Arn": cl["clusterArn"], "Name": cl.get("clusterName"), "Status": cl.get("status"),
                             "RunningTasks": cl.get("runningTasksCount"), "ActiveServices": cl.get("activeServicesCount"),
                             "ContainerInstances": cl.get("registeredContainerInstancesCount"),
                             "CapacityProviders": cl.get("capacityProviders", []),
                             "DefaultStrategy": cl.get("defaultCapacityProviderStrategy", []),
                             "Settings": {s.get("name"): s.get("value") for s in cl.get("settings", [])}})
    for cl in clusters:
        sarns = ctx.pages(c, "list_services", "serviceArns", r, cluster=cl["Arn"]) or []
        for ch in chunks(sarns, 10):
            d = ctx.call(c, "describe_services", r, cluster=cl["Arn"], services=ch) or {}
            for s in d.get("services", []):
                services.append({"Cluster": cl["Name"], "Name": s.get("serviceName"), "LaunchType": s.get("launchType"),
                                 "CapacityProviderStrategy": s.get("capacityProviderStrategy", []),
                                 "Desired": s.get("desiredCount"), "Running": s.get("runningCount"),
                                 "TaskDefinition": s.get("taskDefinition"), "CreatedAt": s.get("createdAt"),
                                 "LoadBalancers": [lb.get("targetGroupArn") for lb in s.get("loadBalancers", [])]})
    for td in {s["TaskDefinition"] for s in services if s.get("TaskDefinition")}:
        x = (ctx.call(c, "describe_task_definition", r, taskDefinition=td) or {}).get("taskDefinition", {})
        taskdefs[td] = {"cpu": x.get("cpu"), "memory": x.get("memory"), "RuntimePlatform": x.get("runtimePlatform"),
                        "Compatibilities": x.get("requiresCompatibilities"),
                        "Images": [cd.get("image") for cd in x.get("containerDefinitions", [])]}
    return {"clusters": clusters, "services": services, "task_definitions": taskdefs}


def r_ecr(ctx, r):
    c = ctx.client("ecr", r)
    out = []
    for repo in ctx.pages(c, "describe_repositories", "repositories", r) or []:
        name = repo["repositoryName"]
        lp = ctx.call(c, "get_lifecycle_policy", r, ignore=("LifecyclePolicyNotFoundException",), repositoryName=name)
        imgs = ctx.pages(c, "describe_images", "imageDetails", r, limit=3000, repositoryName=name) or []
        out.append({"Name": name, "CreatedAt": repo.get("createdAt"), "HasLifecycle": bool(lp),
                    "Images": len(imgs), "SizeBytes": sum(i.get("imageSizeInBytes", 0) for i in imgs),
                    "Untagged": sum(1 for i in imgs if not i.get("imageTags")),
                    "ScanOnPush": dig(repo, "imageScanningConfiguration.scanOnPush")})
    return {"repositories": out}


def r_rds(ctx, r):
    c = ctx.client("rds", r)
    inst = []
    for d in ctx.pages(c, "describe_db_instances", "DBInstances", r) or []:
        inst.append({"Id": d["DBInstanceIdentifier"], "Class": d.get("DBInstanceClass"), "Engine": d.get("Engine"),
                     "EngineVersion": d.get("EngineVersion"), "Status": d.get("DBInstanceStatus"), "MultiAZ": d.get("MultiAZ"),
                     "StorageType": d.get("StorageType"), "AllocatedStorage": d.get("AllocatedStorage"), "Iops": d.get("Iops"),
                     "MaxAllocatedStorage": d.get("MaxAllocatedStorage"), "Cluster": d.get("DBClusterIdentifier"),
                     "BackupRetention": d.get("BackupRetentionPeriod"), "PerformanceInsights": d.get("PerformanceInsightsEnabled"),
                     "PIRetention": d.get("PerformanceInsightsRetentionPeriod"), "CreateTime": d.get("InstanceCreateTime"),
                     "LicenseModel": d.get("LicenseModel"), "EngineLifecycleSupport": d.get("EngineLifecycleSupport"),
                     "ReadReplicaSource": d.get("ReadReplicaSourceDBInstanceIdentifier"),
                     "PubliclyAccessible": d.get("PubliclyAccessible"), "Tags": tags_dict(d.get("TagList"))})
    clusters = []
    for d in ctx.pages(c, "describe_db_clusters", "DBClusters", r) or []:
        clusters.append({"Id": d["DBClusterIdentifier"], "Engine": d.get("Engine"), "EngineVersion": d.get("EngineVersion"),
                         "EngineMode": d.get("EngineMode"), "Status": d.get("Status"), "MultiAZ": d.get("MultiAZ"),
                         "Members": [m.get("DBInstanceIdentifier") for m in d.get("DBClusterMembers", [])],
                         "StorageType": d.get("StorageType"), "BackupRetention": d.get("BackupRetentionPeriod"),
                         "Serverless": d.get("ServerlessV2ScalingConfiguration"),
                         "EngineLifecycleSupport": d.get("EngineLifecycleSupport"), "Tags": tags_dict(d.get("TagList"))})
    snaps = [{"Id": s["DBSnapshotIdentifier"], "Instance": s.get("DBInstanceIdentifier"), "Created": s.get("SnapshotCreateTime"),
              "SizeGB": s.get("AllocatedStorage"), "Engine": s.get("Engine")}
             for s in ctx.pages(c, "describe_db_snapshots", "DBSnapshots", r, SnapshotType="manual") or []]
    csnaps = [{"Id": s["DBClusterSnapshotIdentifier"], "Cluster": s.get("DBClusterIdentifier"),
               "Created": s.get("SnapshotCreateTime"), "SizeGB": s.get("AllocatedStorage"), "Engine": s.get("Engine")}
              for s in ctx.pages(c, "describe_db_cluster_snapshots", "DBClusterSnapshots", r, SnapshotType="manual") or []]
    ris = [{"Id": x.get("ReservedDBInstanceId"), "Class": x.get("DBInstanceClass"), "Count": x.get("DBInstanceCount"),
            "StartTime": x.get("StartTime"), "Duration": x.get("Duration"), "State": x.get("State"),
            "Product": x.get("ProductDescription"), "MultiAZ": x.get("MultiAZ")}
           for x in ctx.pages(c, "describe_reserved_db_instances", "ReservedDBInstances", r) or []]
    majors = None
    if inst or clusters:
        majors = ctx.pages(c, "describe_db_major_engine_versions", "DBMajorEngineVersions", r)
    return {"instances": inst, "clusters": clusters, "snapshots": snaps, "cluster_snapshots": csnaps,
            "reserved": ris, "major_versions": majors}


def r_elasticache(ctx, r):
    c = ctx.client("elasticache", r)
    rgs = [{"Id": g["ReplicationGroupId"], "NodeType": g.get("CacheNodeType"), "Engine": g.get("Engine"),
            "Status": g.get("Status"), "MultiAZ": g.get("MultiAZ"), "ClusterMode": g.get("ClusterEnabled"),
            "Members": g.get("MemberClusters", []), "NodeGroups": len(g.get("NodeGroups", []))}
           for g in ctx.pages(c, "describe_replication_groups", "ReplicationGroups", r) or []]
    ccs = [{"Id": x["CacheClusterId"], "NodeType": x.get("CacheNodeType"), "Engine": x.get("Engine"),
            "EngineVersion": x.get("EngineVersion"), "Nodes": x.get("NumCacheNodes"), "Status": x.get("CacheClusterStatus"),
            "ReplicationGroupId": x.get("ReplicationGroupId"), "CreateTime": x.get("CacheClusterCreateTime")}
           for x in ctx.pages(c, "describe_cache_clusters", "CacheClusters", r) or []]
    sls = ctx.pages(c, "describe_serverless_caches", "ServerlessCaches", r) or []
    ris = [{"Id": x.get("ReservedCacheNodeId"), "NodeType": x.get("CacheNodeType"), "Count": x.get("CacheNodeCount"),
            "StartTime": x.get("StartTime"), "Duration": x.get("Duration"), "State": x.get("State")}
           for x in ctx.pages(c, "describe_reserved_cache_nodes", "ReservedCacheNodes", r) or []]
    return {"replication_groups": rgs, "cache_clusters": ccs, "serverless": sls, "reserved": ris}


def r_opensearch(ctx, r):
    c = ctx.client("opensearch", r)
    names = [d["DomainName"] for d in (ctx.call(c, "list_domain_names", r) or {}).get("DomainNames", [])]
    doms = []
    for ch in chunks(names, 5):
        for d in (ctx.call(c, "describe_domains", r, DomainNames=ch) or {}).get("DomainStatusList", []):
            cc = d.get("ClusterConfig", {})
            ebs = d.get("EBSOptions", {})
            doms.append({"Name": d["DomainName"], "EngineVersion": d.get("EngineVersion"), "InstanceType": cc.get("InstanceType"),
                         "InstanceCount": cc.get("InstanceCount"), "DedicatedMaster": cc.get("DedicatedMasterEnabled"),
                         "MasterType": cc.get("DedicatedMasterType"), "MasterCount": cc.get("DedicatedMasterCount"),
                         "ZoneAwareness": cc.get("ZoneAwarenessEnabled"),
                         "MultiAZWithStandby": cc.get("MultiAZWithStandbyEnabled"),
                         "WarmEnabled": cc.get("WarmEnabled"), "ColdStorage": dig(cc, "ColdStorageOptions.Enabled"),
                         "EBSType": ebs.get("VolumeType"), "EBSSize": ebs.get("VolumeSize"),
                         "Created": d.get("Created"), "Deleted": d.get("Deleted")})
    ris = ctx.pages(c, "describe_reserved_instances", "ReservedInstances", r) or []
    srv = None
    s = ctx.client("opensearchserverless", r)
    lc = ctx.call(s, "list_collections", r, ignore=("ValidationException",))
    if lc is not None:
        srv = lc.get("collectionSummaries", [])
    return {"domains": doms, "reserved": ris, "serverless_collections": srv}


def r_lambda(ctx, r):
    c = ctx.client("lambda", r)
    fns = []
    for f in ctx.pages(c, "list_functions", "Functions", r) or []:
        fns.append({"Name": f["FunctionName"], "Runtime": f.get("Runtime"), "Architectures": f.get("Architectures", ["x86_64"]),
                    "MemorySize": f.get("MemorySize"), "Timeout": f.get("Timeout"), "LastModified": f.get("LastModified"),
                    "PackageType": f.get("PackageType"), "CodeSize": f.get("CodeSize"),
                    "EphemeralStorage": dig(f, "EphemeralStorage.Size"), "Env": scrub({"Environment": f.get("Environment")}).get("Environment")})
    pcs = []
    for f in fns[:1000]:
        for p in ctx.pages(c, "list_provisioned_concurrency_configs", "ProvisionedConcurrencyConfigs", r,
                           ignore=("ResourceNotFoundException",), FunctionName=f["Name"]) or []:
            pcs.append({"Function": f["Name"], "Allocated": p.get("AllocatedProvisionedConcurrentExecutions"),
                        "Requested": p.get("RequestedProvisionedConcurrentExecutions"), "Qualifier": p.get("FunctionArn", "").split(":")[-1]})
    return {"functions": fns, "provisioned_concurrency": pcs}


def r_apigateway(ctx, r):
    c = ctx.client("apigateway", r)
    rest = []
    for a in ctx.pages(c, "get_rest_apis", "items", r) or []:
        st = (ctx.call(c, "get_stages", r, restApiId=a["id"]) or {}).get("item", [])
        rest.append({"Id": a["id"], "Name": a.get("name"), "CreatedDate": a.get("createdDate"),
                     "EndpointTypes": dig(a, "endpointConfiguration.types"),
                     "Stages": [{"Name": s.get("stageName"), "CacheEnabled": s.get("cacheClusterEnabled"),
                                 "CacheSize": s.get("cacheClusterSize"), "WebAcl": bool(s.get("webAclArn")),
                                 "Tracing": s.get("tracingEnabled"),
                                 "Logging": [{"path": k, "level": v.get("loggingLevel"), "dataTrace": v.get("dataTraceEnabled"),
                                              "metrics": v.get("metricsEnabled")} for k, v in (s.get("methodSettings") or {}).items()]}
                                for s in st]})
    plans = ctx.pages(c, "get_usage_plans", "items", r) or []
    c2 = ctx.client("apigatewayv2", r)
    http = []
    for a in ctx.pages(c2, "get_apis", "Items", r) or []:
        st = (ctx.call(c2, "get_stages", r, ApiId=a["ApiId"]) or {}).get("Items", [])
        http.append({"Id": a["ApiId"], "Name": a.get("Name"), "Protocol": a.get("ProtocolType"), "CreatedDate": a.get("CreatedDate"),
                     "Stages": [s.get("StageName") for s in st]})
    return {"rest_apis": rest, "http_apis": http, "usage_plans": len(plans)}


def r_sqs(ctx, r):
    c = ctx.client("sqs", r)
    out = []
    for url in ctx.pages(c, "list_queues", "QueueUrls", r) or []:
        a = (ctx.call(c, "get_queue_attributes", r, QueueUrl=url, AttributeNames=["All"]) or {}).get("Attributes", {})
        try:
            tgt = json.loads(a.get("RedrivePolicy") or "{}").get("deadLetterTargetArn", "").rsplit(":", 1)[-1]
        except ValueError:
            tgt = ""
        out.append({"Name": url.rsplit("/", 1)[-1], "Url": url, "Messages": int(a.get("ApproximateNumberOfMessages", 0)),
                    "WaitTime": int(a.get("ReceiveMessageWaitTimeSeconds", 0)), "RedrivePolicy": bool(tgt),
                    "RedriveTarget": tgt or None, "IsDLQ": False, "KmsMasterKeyId": a.get("KmsMasterKeyId"),
                    "SqsManagedSse": a.get("SqsManagedSseEnabled"), "Created": a.get("CreatedTimestamp"),
                    "RetentionPeriod": int(a.get("MessageRetentionPeriod", 0)), "Fifo": url.endswith(".fifo")})
    targets = {q["RedriveTarget"] for q in out if q.get("RedriveTarget")}
    for q in out:
        q["IsDLQ"] = q["Name"] in targets
    return {"queues": out}


def r_sns(ctx, r):
    c = ctx.client("sns", r)
    out = []
    for t in ctx.pages(c, "list_topics", "Topics", r) or []:
        a = (ctx.call(c, "get_topic_attributes", r, TopicArn=t["TopicArn"]) or {}).get("Attributes", {})
        out.append({"Arn": t["TopicArn"], "Name": t["TopicArn"].rsplit(":", 1)[-1],
                    "Confirmed": int(a.get("SubscriptionsConfirmed", 0)), "Pending": int(a.get("SubscriptionsPending", 0))})
    return {"topics": out}


def r_acm(ctx, r):
    c = ctx.client("acm", r)
    out = []
    lst = ctx.pages(c, "list_certificates", "CertificateSummaryList", r,
                    Includes={"keyTypes": ["RSA_1024", "RSA_2048", "RSA_3072", "RSA_4096", "EC_prime256v1", "EC_secp384r1", "EC_secp521r1"]}) or []
    for s in lst:
        d = (ctx.call(c, "describe_certificate", r, CertificateArn=s["CertificateArn"]) or {}).get("Certificate", {})
        out.append({"Arn": s["CertificateArn"], "Domain": d.get("DomainName") or s.get("DomainName"),
                    "Status": d.get("Status") or s.get("Status"), "Type": d.get("Type") or s.get("Type"),
                    "NotAfter": d.get("NotAfter") or s.get("NotAfter"), "InUseBy": d.get("InUseBy", []),
                    "RenewalEligibility": d.get("RenewalEligibility"), "CreatedAt": d.get("CreatedAt"),
                    "FailureReason": d.get("FailureReason")})
    pca = ctx.client("acm-pca", r)
    cas = [{"Arn": x.get("Arn"), "Status": x.get("Status"), "Type": x.get("Type"), "UsageMode": x.get("UsageMode"),
            "CreatedAt": x.get("CreatedAt")} for x in ctx.pages(pca, "list_certificate_authorities", "CertificateAuthorities", r) or []]
    return {"certificates": out, "private_cas": cas}


def r_logs(ctx, r):
    c = ctx.client("logs", r)
    lgs = [{"Name": g["logGroupName"], "Retention": g.get("retentionInDays"), "StoredBytes": g.get("storedBytes", 0),
            "Class": g.get("logGroupClass", "STANDARD"), "Created": g.get("creationTime")}
           for g in ctx.pages(c, "describe_log_groups", "logGroups", r) or []]
    cw = ctx.client("cloudwatch", r)
    alarms = [{"Name": a.get("AlarmName"), "State": a.get("StateValue"), "Namespace": a.get("Namespace"),
               "Updated": a.get("StateUpdatedTimestamp")} for a in ctx.pages(cw, "describe_alarms", "MetricAlarms", r) or []]
    dashes = ctx.pages(cw, "list_dashboards", "DashboardEntries", r) or []
    return {"log_groups": lgs, "alarms": alarms, "dashboards": len(dashes)}


def r_kms_secrets(ctx, r):
    c = ctx.client("kms", r)
    keys = []
    for k in (ctx.pages(c, "list_keys", "Keys", r) or [])[:1000]:
        d = (ctx.call(c, "describe_key", r, KeyId=k["KeyId"]) or {}).get("KeyMetadata", {})
        if d.get("KeyManager") != "CUSTOMER":
            continue
        keys.append({"KeyId": k["KeyId"], "State": d.get("KeyState"), "Created": d.get("CreationDate"),
                     "MultiRegion": d.get("MultiRegion"), "Description": (d.get("Description") or "")[:100]})
    s = ctx.client("secretsmanager", r)
    secrets = [{"Name": x.get("Name"), "LastAccessed": x.get("LastAccessedDate"), "LastChanged": x.get("LastChangedDate"),
                "Created": x.get("CreatedDate"), "Rotation": x.get("RotationEnabled"), "Primary": x.get("PrimaryRegion")}
               for x in ctx.pages(s, "list_secrets", "SecretList", r) or []]
    return {"keys": keys, "secret_list": secrets}


def r_dynamodb(ctx, r):
    c = ctx.client("dynamodb", r)
    out = []
    for t in ctx.pages(c, "list_tables", "TableNames", r) or []:
        d = (ctx.call(c, "describe_table", r, TableName=t) or {}).get("Table", {})
        pitr = ctx.call(c, "describe_continuous_backups", r, TableName=t) or {}
        out.append({"Name": t, "Billing": dig(d, "BillingModeSummary.BillingMode", "PROVISIONED"),
                    "RCU": dig(d, "ProvisionedThroughput.ReadCapacityUnits", 0), "WCU": dig(d, "ProvisionedThroughput.WriteCapacityUnits", 0),
                    "SizeBytes": d.get("TableSizeBytes", 0), "Items": d.get("ItemCount", 0),
                    "TableClass": dig(d, "TableClassSummary.TableClass", "STANDARD"),
                    "GSIs": [{"Name": g.get("IndexName"), "RCU": dig(g, "ProvisionedThroughput.ReadCapacityUnits", 0),
                              "WCU": dig(g, "ProvisionedThroughput.WriteCapacityUnits", 0)} for g in d.get("GlobalSecondaryIndexes", [])],
                    "PITR": dig(pitr, "ContinuousBackupsDescription.PointInTimeRecoveryDescription.PointInTimeRecoveryStatus"),
                    "Created": d.get("CreationDateTime")})
    return {"tables": out}


def r_efs(ctx, r):
    c = ctx.client("efs", r)
    out = []
    for f in ctx.pages(c, "describe_file_systems", "FileSystems", r) or []:
        lc = ctx.call(c, "describe_lifecycle_configuration", r, FileSystemId=f["FileSystemId"]) or {}
        out.append({"Id": f["FileSystemId"], "Name": f.get("Name"), "SizeBytes": dig(f, "SizeInBytes.Value", 0),
                    "SizeIA": dig(f, "SizeInBytes.ValueInIA", 0), "ThroughputMode": f.get("ThroughputMode"),
                    "ProvisionedMibps": f.get("ProvisionedThroughputInMibps"), "MountTargets": f.get("NumberOfMountTargets", 0),
                    "Lifecycle": lc.get("LifecyclePolicies", []), "Created": f.get("CreationTime")})
    return {"file_systems": out}


def r_streams(ctx, r):
    k = ctx.client("kinesis", r)
    streams = []
    for s in ctx.pages(k, "list_streams", "StreamNames", r) or []:
        d = (ctx.call(k, "describe_stream_summary", r, StreamName=s) or {}).get("StreamDescriptionSummary", {})
        streams.append({"Name": s, "Mode": dig(d, "StreamModeDetails.StreamMode"), "Shards": d.get("OpenShardCount"),
                        "Retention": d.get("RetentionPeriodHours")})
    m = ctx.client("kafka", r)
    msk = [{"Name": x.get("ClusterName"), "Type": x.get("ClusterType"), "State": x.get("State"),
            "Brokers": dig(x, "Provisioned.NumberOfBrokerNodes"), "InstanceType": dig(x, "Provisioned.BrokerNodeGroupInfo.InstanceType"),
            "KafkaVersion": dig(x, "Provisioned.CurrentBrokerSoftwareInfo.KafkaVersion")}
           for x in ctx.pages(m, "list_clusters_v2", "ClusterInfoList", r) or []]
    return {"kinesis": streams, "msk": msk}


def r_analytics_ml(ctx, r):
    out = {}
    sm = ctx.client("sagemaker", r)
    out["sagemaker_endpoints"] = [{"Name": e.get("EndpointName"), "Status": e.get("EndpointStatus"), "Created": e.get("CreationTime")}
                                  for e in ctx.pages(sm, "list_endpoints", "Endpoints", r) or []]
    out["sagemaker_notebooks"] = [{"Name": n.get("NotebookInstanceName"), "Status": n.get("NotebookInstanceStatus"),
                                   "Type": n.get("InstanceType")} for n in ctx.pages(sm, "list_notebook_instances", "NotebookInstances", r) or []]
    rs = ctx.client("redshift", r)
    out["redshift"] = [{"Id": x.get("ClusterIdentifier"), "NodeType": x.get("NodeType"), "Nodes": x.get("NumberOfNodes"),
                        "Status": x.get("ClusterStatus")} for x in ctx.pages(rs, "describe_clusters", "Clusters", r) or []]
    emr = ctx.client("emr", r)
    out["emr"] = [{"Id": x.get("Id"), "Name": x.get("Name"), "State": dig(x, "Status.State"),
                   "Created": dig(x, "Status.Timeline.CreationDateTime")}
                  for x in ctx.pages(emr, "list_clusters", "Clusters", r, ClusterStates=["STARTING", "BOOTSTRAPPING", "RUNNING", "WAITING"]) or []]
    return out


def r_cicd(ctx, r):
    out = {}
    cp = ctx.client("codepipeline", r)
    pipes = []
    for p in ctx.pages(cp, "list_pipelines", "pipelines", r) or []:
        ex = (ctx.call(cp, "list_pipeline_executions", r, pipelineName=p["name"], maxResults=1) or {}).get("pipelineExecutionSummaries", [])
        pipes.append({"Name": p["name"], "Type": p.get("pipelineType", "V1"), "Created": p.get("created"),
                      "LastExecution": ex[0].get("startTime") if ex else None, "LastStatus": ex[0].get("status") if ex else None})
    out["pipelines"] = pipes
    cb = ctx.client("codebuild", r)
    names = ctx.pages(cb, "list_projects", "projects", r) or []
    projs = []
    for ch in chunks(names, 100):
        for p in (ctx.call(cb, "batch_get_projects", r, names=ch) or {}).get("projects", []):
            projs.append({"Name": p.get("name"), "ComputeType": dig(p, "environment.computeType"),
                          "Image": dig(p, "environment.image"), "LastModified": p.get("lastModified")})
    out["codebuild_projects"] = projs
    cc = ctx.client("codecommit", r)
    out["codecommit_repos"] = [x.get("repositoryName") for x in ctx.pages(cc, "list_repositories", "repositories", r) or []]
    return out


def r_governance(ctx, r):
    out = {}
    ct = ctx.client("cloudtrail", r)
    trails = []
    for t in (ctx.call(ct, "describe_trails", r, includeShadowTrails=False) or {}).get("trailList", []):
        es = ctx.call(ct, "get_event_selectors", r, TrailName=t["TrailARN"]) or {}
        trails.append({"Name": t.get("Name"), "MultiRegion": t.get("IsMultiRegionTrail"), "Org": t.get("IsOrganizationTrail"),
                       "EventSelectors": es.get("EventSelectors"), "AdvancedEventSelectors": es.get("AdvancedEventSelectors")})
    out["trails"] = trails
    cfg = ctx.client("config", r)
    out["config_recorders"] = (ctx.call(cfg, "describe_configuration_recorders", r) or {}).get("ConfigurationRecorders", [])
    w = ctx.client("wafv2", r)
    acls = []
    for a in (ctx.call(w, "list_web_acls", r, Scope="REGIONAL") or {}).get("WebACLs", []):
        res = ctx.call(w, "list_resources_for_web_acl", r, WebACLArn=a["ARN"]) or {}
        acls.append({"Name": a.get("Name"), "Arn": a.get("ARN"), "Scope": "REGIONAL", "Resources": len(res.get("ResourceArns", []))})
    if r == "us-east-1":
        for a in (ctx.call(w, "list_web_acls", r, Scope="CLOUDFRONT") or {}).get("WebACLs", []):
            acls.append({"Name": a.get("Name"), "Arn": a.get("ARN"), "Scope": "CLOUDFRONT", "Resources": None})
    out["web_acls"] = acls
    aa = ctx.client("accessanalyzer", r)
    out["analyzers"] = [{"Name": a.get("name"), "Type": a.get("type"), "Status": a.get("status")}
                        for a in ctx.pages(aa, "list_analyzers", "analyzers", r) or []]
    bk = ctx.client("backup", r)
    vaults = []
    for v in ctx.pages(bk, "list_backup_vaults", "BackupVaultList", r) or []:
        vaults.append({"Name": v.get("BackupVaultName"), "RecoveryPoints": v.get("NumberOfRecoveryPoints")})
    out["backup_vaults"] = vaults
    out["backup_plans"] = len(ctx.pages(bk, "list_backup_plans", "BackupPlansList", r) or [])
    r53r = ctx.client("route53resolver", r)
    out["resolver_endpoints"] = [{"Id": e.get("Id"), "Direction": e.get("Direction"), "IpCount": e.get("IpAddressCount"),
                                  "Status": e.get("Status")} for e in ctx.pages(r53r, "list_resolver_endpoints", "ResolverEndpoints", r) or []]
    wa = ctx.client("wellarchitected", r)
    wls = ctx.pages(wa, "list_workloads", "WorkloadSummaries", r)
    out["wa_workloads"] = [{"Name": x.get("WorkloadName"), "Risks": x.get("RiskCounts"), "Lenses": x.get("Lenses"),
                            "Updated": x.get("UpdatedAt")} for x in (wls or [])] if wls is not None else None
    return out


def r_compute_optimizer(ctx, r):
    c = ctx.client("compute-optimizer", r)
    st = ctx.call(c, "get_enrollment_status", r)
    out = {"status": (st or {}).get("status")}
    if out["status"] != "Active":
        return out
    out["ec2"] = ctx.tokens(c, "get_ec2_instance_recommendations", "instanceRecommendations", r)
    out["ebs"] = ctx.tokens(c, "get_ebs_volume_recommendations", "volumeRecommendations", r)
    out["lambda"] = ctx.tokens(c, "get_lambda_function_recommendations", "lambdaFunctionRecommendations", r)
    out["asg"] = ctx.tokens(c, "get_auto_scaling_group_recommendations", "autoScalingGroupRecommendations", r)
    out["ecs"] = ctx.tokens(c, "get_ecs_service_recommendations", "ecsServiceRecommendations", r)
    out["rds"] = ctx.tokens(c, "get_rds_database_recommendations", "rdsDBRecommendations", r)
    out["idle"] = ctx.tokens(c, "get_idle_recommendations", "idleRecommendations", r)
    return out


def r_tagging(ctx, r):
    """Todos os recursos com tags na região (base da aba Jornada e da alocação por tag)."""
    c = ctx.client("resourcegroupstaggingapi", r)
    items = ctx.pages(c, "get_resources", "ResourceTagMappingList", r, limit=50000) or []
    return {"resources": [{"arn": x.get("ResourceARN"), "tags": tags_dict(x.get("Tags"))} for x in items if x.get("ResourceARN")]}


REGIONAL = {
    "ec2": r_ec2, "autoscaling": r_autoscaling, "elb": r_elb, "eks": r_eks, "ecs": r_ecs, "ecr": r_ecr, "rds": r_rds,
    "elasticache": r_elasticache, "opensearch": r_opensearch, "lambda": r_lambda, "apigateway": r_apigateway,
    "sqs": r_sqs, "sns": r_sns, "acm": r_acm, "cloudwatch": r_logs, "kms_secrets": r_kms_secrets, "dynamodb": r_dynamodb,
    "efs": r_efs, "streams": r_streams, "analytics_ml": r_analytics_ml, "cicd": r_cicd, "governance": r_governance,
    "compute_optimizer": r_compute_optimizer, "tagging": r_tagging,
}
GLOBALS = {
    "s3": g_s3, "route53": g_route53, "cloudfront": g_cloudfront, "iam": g_iam, "organizations": g_organizations,
    "shield": g_shield, "cost_explorer": g_cost_explorer, "savingsplans": g_savingsplans, "budgets": g_budgets,
    "trusted_advisor": g_trusted_advisor, "cost_optimization_hub": g_cost_optimization_hub, "health": g_health,
}


# ----------------------------------------------------------------------------------------------
# Metricas CloudWatch (depois do inventario)
# ----------------------------------------------------------------------------------------------

def metric_queries(region, raw, glob):
    """Monta (chave, namespace, metrica, dimensoes, estatistica, janela_dias)."""
    q = []
    R = lambda name: (raw.get(name) or {}).get(region) or {}  # noqa: E731
    for i in R("ec2").get("instances", []):
        if i.get("State") == "running":
            for st in ("Maximum", "Average"):
                q.append((f"ec2|{i['InstanceId']}|CPUUtilization|{st}", "AWS/EC2", "CPUUtilization",
                          {"InstanceId": i["InstanceId"]}, st, None))
    for n in R("ec2").get("nat_gateways", []):
        if n.get("State") == "available":
            for m in ("BytesInFromSource", "BytesInFromDestination"):
                q.append((f"nat|{n['NatGatewayId']}|{m}|Sum", "AWS/NATGateway", m, {"NatGatewayId": n["NatGatewayId"]}, "Sum", None))
    for lb in R("elb").get("load_balancers", []):
        dim = "/".join(lb["Arn"].split(":loadbalancer/")[-1:])
        if lb.get("Type") == "application":
            q.append((f"elb|{lb['Name']}|RequestCount|Sum", "AWS/ApplicationELB", "RequestCount", {"LoadBalancer": dim}, "Sum", None))
        elif lb.get("Type") == "network":
            q.append((f"elb|{lb['Name']}|NewFlowCount|Sum", "AWS/NetworkELB", "NewFlowCount", {"LoadBalancer": dim}, "Sum", None))
    for lb in R("elb").get("classic", []):
        q.append((f"clb|{lb['Name']}|RequestCount|Sum", "AWS/ELB", "RequestCount", {"LoadBalancerName": lb["Name"]}, "Sum", None))
    for d in R("rds").get("instances", []):
        ns = "AWS/DocDB" if "docdb" in (d.get("Engine") or "") else "AWS/RDS"
        q.append((f"rds|{d['Id']}|CPUUtilization|Maximum", ns, "CPUUtilization", {"DBInstanceIdentifier": d["Id"]}, "Maximum", None))
        q.append((f"rds|{d['Id']}|DatabaseConnections|Maximum", ns, "DatabaseConnections", {"DBInstanceIdentifier": d["Id"]}, "Maximum", None))
    for cc in R("elasticache").get("cache_clusters", []):
        q.append((f"cache|{cc['Id']}|CPUUtilization|Maximum", "AWS/ElastiCache", "CPUUtilization", {"CacheClusterId": cc["Id"]}, "Maximum", None))
        q.append((f"cache|{cc['Id']}|CurrConnections|Maximum", "AWS/ElastiCache", "CurrConnections", {"CacheClusterId": cc["Id"]}, "Maximum", None))
    acct = glob.get("account_id")
    for d in R("opensearch").get("domains", []):
        q.append((f"os|{d['Name']}|CPUUtilization|Maximum", "AWS/ES", "CPUUtilization", {"DomainName": d["Name"], "ClientId": acct}, "Maximum", None))
    for s in R("sqs").get("queues", []):
        q.append((f"sqs|{s['Name']}|NumberOfMessagesSent|Sum", "AWS/SQS", "NumberOfMessagesSent", {"QueueName": s["Name"]}, "Sum", None))
        q.append((f"sqs|{s['Name']}|NumberOfEmptyReceives|Sum", "AWS/SQS", "NumberOfEmptyReceives", {"QueueName": s["Name"]}, "Sum", None))
    for t in R("sns").get("topics", []):
        q.append((f"sns|{t['Name']}|NumberOfMessagesPublished|Sum", "AWS/SNS", "NumberOfMessagesPublished", {"TopicName": t["Name"]}, "Sum", None))
    for f in R("lambda").get("functions", []):
        q.append((f"lambda|{f['Name']}|Invocations|Sum", "AWS/Lambda", "Invocations", {"FunctionName": f["Name"]}, "Sum", None))
        q.append((f"lambda|{f['Name']}|Duration|Sum", "AWS/Lambda", "Duration", {"FunctionName": f["Name"]}, "Sum", None))
    for a in R("apigateway").get("rest_apis", []):
        q.append((f"apigw|{a['Id']}|Count|Sum", "AWS/ApiGateway", "Count", {"ApiName": a["Name"]}, "Sum", None))
    for a in R("apigateway").get("http_apis", []):
        q.append((f"apigw|{a['Id']}|Count|Sum", "AWS/ApiGateway", "Count", {"ApiId": a["Id"]}, "Sum", None))
    for t in R("dynamodb").get("tables", []):
        for m in ("ConsumedReadCapacityUnits", "ConsumedWriteCapacityUnits"):
            q.append((f"ddb|{t['Name']}|{m}|Sum", "AWS/DynamoDB", m, {"TableName": t["Name"]}, "Sum", None))
    for s in R("ecs").get("services", []):
        for m in ("CPUUtilization", "MemoryUtilization"):
            for st in ("Maximum", "Average"):
                q.append((f"ecs|{s['Cluster']}/{s['Name']}|{m}|{st}", "AWS/ECS", m, {"ClusterName": s["Cluster"], "ServiceName": s["Name"]}, st, None))
    for d in R("rds").get("instances", []):
        if d.get("AllocatedStorage") and "aurora" not in str(d.get("Engine") or "") and "docdb" not in str(d.get("Engine") or ""):
            q.append((f"rds|{d['Id']}|FreeStorageSpace|Minimum", "AWS/RDS", "FreeStorageSpace", {"DBInstanceIdentifier": d["Id"]}, "Minimum", None))
    inuse = [v for v in R("ec2").get("volumes", []) if v.get("State") == "in-use"][:300]
    for v in inuse:
        for m in ("VolumeReadOps", "VolumeWriteOps"):
            q.append((f"ebs|{v['VolumeId']}|{m}|Sum", "AWS/EBS", m, {"VolumeId": v["VolumeId"]}, "Sum", None))
    for c in R("eks").get("clusters", []):
        ci = c.get("ContainerInsights") or {}
        if not ci.get("enabled"):
            continue
        for m in ("node_cpu_utilization", "node_memory_utilization", "node_cpu_reserved_capacity", "node_memory_reserved_capacity",
                  "cluster_node_count"):
            q.append((f"ci|{c['Name']}|{m}|Average", "ContainerInsights", m, {"ClusterName": c["Name"]}, "Average", None))
            q.append((f"ci|{c['Name']}|{m}|Maximum", "ContainerInsights", m, {"ClusterName": c["Name"]}, "Maximum", None))
        for ns in ci.get("namespaces", []):
            for m in ("pod_cpu_utilization", "pod_memory_utilization", "pod_cpu_reserved_capacity", "pod_memory_reserved_capacity"):
                q.append((f"ci|{c['Name']}/{ns}|{m}|Average", "ContainerInsights", m, {"ClusterName": c["Name"], "Namespace": ns}, "Average", None))
    for b in (glob.get("s3") or {}).get("buckets", []):
        if b.get("Region") == region:
            for stype in ("StandardStorage", "StandardIAStorage", "IntelligentTieringFAStorage", "IntelligentTieringIAStorage",
                          "IntelligentTieringAIAStorage", "GlacierInstantRetrievalStorage", "GlacierStorage", "DeepArchiveStorage"):
                q.append((f"s3|{b['Name']}|BucketSizeBytes:{stype}|Average", "AWS/S3", "BucketSizeBytes",
                          {"BucketName": b["Name"], "StorageType": stype}, "Average", 3))
            q.append((f"s3|{b['Name']}|NumberOfObjects|Average", "AWS/S3", "NumberOfObjects",
                      {"BucketName": b["Name"], "StorageType": "AllStorageTypes"}, "Average", 3))
    if region == "us-east-1":
        for d in (glob.get("cloudfront") or {}).get("distributions", []):
            for m in ("Requests", "BytesDownloaded"):
                q.append((f"cf|{d['Id']}|{m}|Sum", "AWS/CloudFront", m, {"DistributionId": d["Id"], "Region": "Global"}, "Sum", None))
    return q


def collect_metrics(ctx, region, queries):
    c = ctx.client("cloudwatch", region)
    now = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    out = {}
    groups = {}
    for q in queries:
        groups.setdefault(q[5] or ctx.metric_days, []).append(q)
    for days, qs in groups.items():
        for ch in chunks(qs, 500):
            mdq, idmap = [], {}
            for n, (key, ns, metric, dims, stat, _) in enumerate(ch):
                qid = f"m{n}"
                idmap[qid] = key
                mdq.append({"Id": qid, "ReturnData": True, "MetricStat": {
                    "Metric": {"Namespace": ns, "MetricName": metric, "Dimensions": [{"Name": k, "Value": v} for k, v in dims.items()]},
                    "Period": 86400, "Stat": stat}})
            token = None
            for _ in range(20):
                kw = {"MetricDataQueries": mdq, "StartTime": now - dt.timedelta(days=days), "EndTime": now}
                if token:
                    kw["NextToken"] = token
                r = ctx.call(c, "get_metric_data", region, **kw)
                if not r:
                    break
                for res in r.get("MetricDataResults", []):
                    vals = [float(v) for v in res.get("Values", [])]
                    key = idmap.get(res.get("Id"))
                    if key is None:
                        continue
                    prev = out.get(key, {"values": []})
                    prev["values"] = prev["values"] + vals
                    out[key] = prev
                token = r.get("NextToken")
                if not token:
                    break
    summ = {}
    for k, v in out.items():
        vals = v["values"]
        summ[k] = {"n": len(vals), "max": max(vals) if vals else None, "min": min(vals) if vals else None, "sum": sum(vals) if vals else 0.0,
                   "avg": (sum(vals) / len(vals)) if vals else None, "last": vals[0] if vals else None}
    for q in queries:  # metrica sem nenhum ponto = sem atividade no periodo
        summ.setdefault(q[0], {"n": 0, "max": None, "min": None, "sum": 0.0, "avg": None, "last": None})
    return summ


# ----------------------------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Coleta FinOps read-only de UMA conta AWS")
    ap.add_argument("--profile", help="profile da AWS CLI (ou use variaveis de ambiente)")
    ap.add_argument("--out", default="./finops-out")
    ap.add_argument("--regions", help="lista separada por virgula (padrao: todas as habilitadas)")
    ap.add_argument("--ambiente", choices=["DEV", "HML", "PRD", "TOOLS", "SANDBOX", "DESCONHECIDO"],
                    help="classificacao da conta (padrao: inferida do alias)")
    ap.add_argument("--alias", help="nome amigavel da conta (padrao: alias IAM)")
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--max-items", type=int, default=5000)
    ap.add_argument("--metric-days", type=int, default=14)
    ap.add_argument("--cost-months", type=int, default=6)
    ap.add_argument("--cost-metric", default="UnblendedCost", choices=["UnblendedCost", "AmortizedCost", "NetAmortizedCost", "NetUnblendedCost"])
    ap.add_argument("--tag-key", help="tag de alocacao de custo preferida (ex.: CostCenter)")
    ap.add_argument("--tag-keys", help="chaves de alocacao da politica de tags, separadas por virgula (ex.: squad,centro-custo,aplicacao)")
    ap.add_argument("--politica-tags", help="config/politica-tags.json: usa as chaves_alocacao do arquivo")
    ap.add_argument("--only", help="coletores a executar (virgula)")
    ap.add_argument("--skip", help="coletores a pular (virgula), ex.: cost_explorer,iam")
    ap.add_argument("--no-metrics", action="store_true")
    a = ap.parse_args()

    session = boto3.Session(profile_name=a.profile) if a.profile else boto3.Session()
    ident = session.client("sts", region_name="us-east-1").get_caller_identity()
    account = ident["Account"]
    ctx = Ctx(session, account, a.max_items, a.metric_days)
    tag_keys = [x.strip() for x in (a.tag_keys or "").split(",") if x.strip()]
    if a.politica_tags and not tag_keys:
        try:
            with open(a.politica_tags, encoding="utf-8") as fh:
                tag_keys = list(json.load(fh).get("chaves_alocacao") or [])
        except (OSError, ValueError) as e:
            sys.exit(f"nao consegui ler {a.politica_tags}: {e}")
    print(f"[collect] conta {account} ({ident.get('Arn')})", file=sys.stderr)

    if a.regions:
        regions = [x.strip() for x in a.regions.split(",") if x.strip()]
    else:
        er = ctx.call(ctx.client("ec2", "us-east-1"), "describe_regions", "us-east-1",
                      Filters=[{"Name": "opt-in-status", "Values": ["opt-in-not-required", "opted-in"]}])
        regions = sorted(x["RegionName"] for x in (er or {}).get("Regions", [])) or ["us-east-1"]
    only = set(a.only.split(",")) if a.only else None
    skip = set(a.skip.split(",")) if a.skip else set()
    use = lambda n: (only is None or n in only) and n not in skip  # noqa: E731

    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    run = os.path.join(a.out, account, ts)
    os.makedirs(os.path.join(run, "raw"), exist_ok=True)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    t0 = time.time()

    glob = {"account_id": account}
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {}
        for name, fn in GLOBALS.items():
            if not use(name):
                continue
            if name == "cost_explorer":
                futs[ex.submit(fn, ctx, a.cost_months, a.tag_key, a.cost_metric, tag_keys)] = name
            else:
                futs[ex.submit(fn, ctx)] = name
        for f in as_completed(futs):
            name = futs[f]
            try:
                glob[name] = f.result()
            except Exception as e:  # noqa
                ctx.errors.append({"service": name, "region": GLOBAL, "operation": "collector", "code": "Exception",
                                   "kind": "error", "message": str(e)[:300]})
            print(f"[collect] global/{name} ok", file=sys.stderr)

    raw = {}
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {}
        for r in regions:
            for name, fn in REGIONAL.items():
                if use(name):
                    futs[ex.submit(fn, ctx, r)] = (name, r)
        done = 0
        for f in as_completed(futs):
            name, r = futs[f]
            try:
                raw.setdefault(name, {})[r] = f.result()
            except Exception as e:  # noqa
                ctx.errors.append({"service": name, "region": r, "operation": "collector", "code": "Exception",
                                   "kind": "error", "message": str(e)[:300]})
            done += 1
            if done % 25 == 0:
                print(f"[collect] regional {done}/{len(futs)}", file=sys.stderr)

    if not a.no_metrics and use("metrics"):
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            futs = {}
            for r in regions:
                qs = metric_queries(r, raw, glob)
                if qs:
                    futs[ex.submit(collect_metrics, ctx, r, qs)] = r
            for f in as_completed(futs):
                raw.setdefault("metrics", {})[futs[f]] = f.result()
        print("[collect] metricas ok", file=sys.stderr)

    for name, data in raw.items():
        with open(os.path.join(run, "raw", f"{name}.json"), "w") as fh:
            json.dump(scrub(data), fh, default=jdefault)
    for name, data in glob.items():
        if name == "account_id":
            continue
        with open(os.path.join(run, "raw", f"{name}.json"), "w") as fh:
            json.dump({GLOBAL: scrub(data)}, fh, default=jdefault)

    aliases = (glob.get("iam") or {}).get("aliases") or []
    alias = a.alias or (aliases[0] if aliases else account)
    env = a.ambiente or guess_env(alias)
    org = (glob.get("organizations") or {}).get("organization") or {}
    meta = {"tool": "aws-finops-audit", "tool_version": TOOL_VERSION, "account_id": account, "alias": alias,
            "ambiente": env, "profile": a.profile, "caller_arn": ident.get("Arn"), "regions": regions,
            "started": started, "finished": dt.datetime.now(dt.timezone.utc).isoformat(),
            "duration_s": round(time.time() - t0, 1), "cost_metric": a.cost_metric, "metric_days": a.metric_days,
            "organization_master": org.get("MasterAccountId"), "is_management_account": org.get("MasterAccountId") == account,
            "calls": ctx.calls, "errors": ctx.errors}
    with open(os.path.join(run, "meta.json"), "w") as fh:
        json.dump(meta, fh, default=jdefault, indent=1)
    denied = sum(1 for e in ctx.errors if e["kind"] == "access_denied")
    print(f"[collect] fim: {ctx.calls['ok']} chamadas ok, {ctx.calls['failed']} falhas ({denied} access denied)", file=sys.stderr)
    if env == "DESCONHECIDO":
        print("[collect] AVISO: ambiente nao inferido do alias. Rode de novo com --ambiente DEV|HML|PRD|TOOLS "
              "ou edite meta.json -> ambiente.", file=sys.stderr)
    print(f"output_dir={run}")


if __name__ == "__main__":
    main()
