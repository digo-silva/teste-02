"""
resource_index.py - Índices de recursos da v3, montados a partir de raw/*.json.

taggable(run, est)  recursos que aceitam tags, COM e SEM tags (tags.json). Base da política de tags, da página Jornada,
                    da alocação estimada e dos recursos mais caros quando não há custo por recurso no Cost Explorer.
index(run)          ids de todos os recursos vistos e uma impressão da configuração (resources.json). O histórico usa
                    isso para saber se um item sumiu porque o recurso foi excluído ou porque a configuração mudou.
"""

SKIP = {"metrics", "cost_explorer", "budgets", "trusted_advisor", "cost_optimization_hub", "health", "compute_optimizer",
        "savingsplans", "organizations", "shield", "iam"}
ID_FIELDS = ("InstanceId", "VolumeId", "SnapshotId", "ImageId", "NatGatewayId", "AllocationId", "GroupId", "VpcEndpointId",
             "FileSystemId", "NetworkInterfaceId", "Id", "Name", "Arn", "logGroupName", "QueueUrl", "TopicArn")
FP_FIELDS = ("InstanceType", "Class", "NodeType", "VolumeType", "Size", "Iops", "State", "Status", "Engine", "EngineVersion",
             "Runtime", "Architectures", "MemorySize", "StorageType", "AllocatedStorage", "MultiAZ", "InstanceCount", "CapacityType",
             "InstanceTypes", "Version", "retentionInDays", "RetentionInDays", "Desired", "Min", "Max", "Lifecycle", "Tiering",
             "LaunchType", "BillingMode", "Scaling", "Type", "Listeners", "Targets")
# rótulos de tipo para a política de tags (lista do raw -> tipo)
TYPE_OF = {"instances": "instance", "volumes": "volume", "snapshots": "snapshot", "images": "image", "nat_gateways": "natgateway",
           "addresses": "elastic-ip", "vpc_endpoints": "vpc-endpoint", "security_groups": "security-group", "load_balancers": "loadbalancer",
           "target_groups": "targetgroup", "clusters": "cluster", "services": "service", "functions": "function", "queues": "queue",
           "topics": "topic", "tables": "table", "file_systems": "filesystem", "domains": "domain", "buckets": "bucket",
           "cache_clusters": "cache-cluster", "replication_groups": "replication-group", "repositories": "repository",
           "groups": "autoscaling-group", "log_groups": "log-group", "distributions": "distribution", "hosted_zones": "hosted-zone",
           "rest_apis": "api", "http_apis": "api", "certificates": "certificate", "keys": "kms-key", "secrets": "secret",
           "streams": "stream"}
SERVICE_OF = {"ec2": "EC2", "autoscaling": "Auto Scaling", "elb": "ELB", "eks": "EKS", "ecs": "ECS", "ecr": "ECR", "rds": "RDS",
              "elasticache": "ElastiCache", "opensearch": "OpenSearch", "lambda": "Lambda", "apigateway": "API Gateway", "sqs": "SQS",
              "sns": "SNS", "acm": "ACM", "cloudwatch": "CloudWatch", "kms_secrets": "KMS", "dynamodb": "DynamoDB", "efs": "EFS",
              "streams": "Kinesis", "analytics_ml": "Analytics", "cicd": "CI/CD", "governance": "Governança", "s3": "S3",
              "route53": "Route 53", "cloudfront": "CloudFront", "tagging": "Tagging"}


def _tags(x):
    t = x.get("Tags") if "Tags" in x else x.get("tags")
    if isinstance(t, dict):
        return {str(k): str(v) for k, v in t.items()}
    if isinstance(t, list):
        out = {}
        for it in t:
            if isinstance(it, dict) and ("Key" in it or "key" in it):
                out[str(it.get("Key", it.get("key")))] = str(it.get("Value", it.get("value", "")))
        return out
    return None


def _rid(x):
    for f in ID_FIELDS:
        v = x.get(f)
        if isinstance(v, str) and v:
            return v
    return None


def _walk(run, fn):
    for name in sorted(run_names(run)):
        if name in SKIP:
            continue
        data = run.raw(name)
        for region, d in (data or {}).items():
            if not isinstance(d, dict):
                continue
            for lst_key, lst in d.items():
                if not isinstance(lst, list):
                    continue
                for x in lst:
                    if isinstance(x, dict):
                        fn(name, region, lst_key, x)


def run_names(run):
    import os
    return [f[:-5] for f in os.listdir(os.path.join(run.rd, "raw")) if f.endswith(".json")]


def taggable(run, est):
    out = {}

    def add(name, region, lst_key, x):
        t = _tags(x)
        if t is None:
            return
        rid = _rid(x)
        if not rid:
            return
        typ = TYPE_OF.get(lst_key, lst_key.rstrip("s"))
        reg = region if region != "global" else (x.get("Region") or "global")
        key = (reg, rid)
        user = {k: v for k, v in t.items() if not k.startswith("aws:")}
        out[key] = {"account_id": run.account, "region": reg, "arn": x.get("Arn"), "service": SERVICE_OF.get(name, name), "type": typ,
                    "id": rid, "name": t.get("Name") or x.get("Name") if isinstance(x.get("Name"), str) else t.get("Name"),
                    "tags": user, "est_monthly": None if est.get(rid) is None else round(est[rid], 2), "source": "inventario"}
    _walk(run, add)
    # recursos que só aparecem na Tagging API (serviços sem coletor dedicado)
    for region, d in sorted(run.raw("tagging").items()):
        for x in (d or {}).get("resources", []):
            arn = x.get("arn") or ""
            parts = arn.split(":")
            if len(parts) < 6:
                continue
            svc, reg = parts[2], parts[3] or region
            res = parts[5]
            typ, rid = (res.split("/", 1) + [""])[:2] if "/" in res else (res, parts[6] if len(parts) > 6 else res)
            rid = rid.split("/")[-1] if svc not in ("eks",) else rid
            tags = {k: v for k, v in (x.get("tags") or {}).items() if not k.startswith("aws:")}
            hit = out.get((reg, rid))
            if hit:
                hit["arn"] = hit.get("arn") or arn
                if not hit["tags"] and tags:
                    hit["tags"] = tags
                continue
            out[(reg, rid)] = {"account_id": run.account, "region": reg, "arn": arn, "service": svc.upper() if len(svc) <= 4 else svc,
                               "type": typ, "id": rid, "name": tags.get("Name"), "tags": tags,
                               "est_monthly": None if est.get(rid) is None else round(est[rid], 2), "source": "tagging"}
    return sorted(out.values(), key=lambda r: (r["service"], r["type"], r["id"]))


def index(run):
    ids, fp = set(), {}

    def add(name, region, lst_key, x):
        rid = _rid(x)
        if not rid:
            return
        ids.add(rid)
        parts = []
        for f in FP_FIELDS:
            if f in x and x[f] is not None and not isinstance(x[f], (dict,)):
                v = x[f]
                parts.append(f"{f}={','.join(map(str, v)) if isinstance(v, list) else v}")
        fp[rid] = "|".join(parts)
    _walk(run, add)
    # ids compostos usados pelos achados
    for r, d in run.reg("eks"):
        for c in d.get("clusters", []):
            for n in c.get("Nodegroups", []):
                k = f"{c['Name']}/{n['Name']}"
                ids.add(k)
                fp[k] = f"InstanceTypes={','.join(n.get('InstanceTypes') or [])}|Scaling={n.get('Scaling')}|CapacityType={n.get('CapacityType')}|AmiType={n.get('AmiType')}"
    for r, d in run.reg("ecs"):
        for s in d.get("services", []):
            k = f"{s['Cluster']}/{s['Name']}"
            ids.add(k)
            fp[k] = f"Desired={s.get('Desired')}|LaunchType={s.get('LaunchType')}|TaskDefinition={s.get('TaskDefinition')}"
    for r, d in run.reg("tagging"):
        for x in d.get("resources", []):
            arn = x.get("arn") or ""
            ids.add(arn)
            ids.add(arn.split(":")[-1].split("/")[-1])
    ids.add(run.account)
    return {"account_id": run.account, "ids": sorted(ids), "fp": fp}
