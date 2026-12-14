"""
world.py - Parque AWS FICTICIO usado pela demo offline (gerar_demo.py).

Quatro contas ficticias de um produto ficticio ("Pagamentos"): DEV, HML, PRD e TOOLS, nas regioes
sa-east-1, us-east-1 e us-east-2. Todos os IDs, nomes, dominios e valores sao inventados.
As respostas imitam o formato das APIs reais (boto3) para exercitar collect.py e analyze.py.
"""
import datetime as dt
import random
import zlib

from botocore.exceptions import ClientError

NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
REGIONS = ["sa-east-1", "us-east-1", "us-east-2"]
GB = 1e9


def _h(t):
    return zlib.crc32(repr(t).encode())


def ago(d):
    return (NOW - dt.timedelta(days=d)).isoformat()


def ahead(d):
    return (NOW + dt.timedelta(days=d)).isoformat()


def T(**kw):
    return [{"Key": k, "Value": v} for k, v in kw.items()]


def month_floor(d):
    return d.replace(day=1)


def add_months(d, n):
    y, m = d.year, d.month + n
    while m <= 0:
        m += 12
        y -= 1
    while m > 12:
        m -= 12
        y += 1
    return d.replace(year=y, month=m, day=1)


class Acct:
    def __init__(self, profile, acct_id, alias, env, seed):
        self.profile, self.id, self.alias, self.env = profile, acct_id, alias, env
        self.rnd = random.Random(seed)
        self.R = {r: {} for r in REGIONS}
        self.G = {}
        self.deny = {}        # (svc, op) -> codigo de erro
        self.metric_over = {}  # (metric, dimvalue) -> valor diario (ou (lo, hi))
        self.s3sizes = {}
        self.ce = {}
        self.n = 0

    def nid(self, prefix):
        self.n += 1
        return f"{prefix}-{self.rnd.getrandbits(48):012x}"[:len(prefix) + 18]

    def add(self, region, key, item):
        self.R[region].setdefault(key, []).append(item)
        return item

    def L(self, region, key):
        return self.R.get(region, {}).get(key, [])

    # ------------------------------------------------------------------ builders
    def instance(self, region, itype, name, state="running", az="a", public=False, arch="x86_64", vols=((30, "gp2"),),
                 tags=None, lifecycle=None, stopped_days=None, platform="Linux/UNIX", cpu=None, monitoring="disabled"):
        iid = self.nid("i")
        bdm = []
        for size, vt in vols:
            v = self.volume(region, size, vt, attach=iid, az=az)
            bdm.append({"Ebs": {"VolumeId": v["VolumeId"]}})
        tg = dict(Name=name, **(tags or {}))
        it = {"InstanceId": iid, "InstanceType": itype, "State": {"Name": state}, "LaunchTime": ago(self.rnd.randint(60, 700)),
              "StateTransitionReason": f"User initiated ({(NOW - dt.timedelta(days=stopped_days)).strftime('%Y-%m-%d %H:%M:%S')} GMT)" if stopped_days else "",
              "PlatformDetails": platform, "Architecture": arch, "Placement": {"AvailabilityZone": region + az},
              "VpcId": "vpc-main", "SubnetId": f"subnet-priv-{az}", "ImageId": "ami-base", "Monitoring": {"State": monitoring},
              "BlockDeviceMappings": bdm, "Tags": T(**tg)}
        if lifecycle:
            it["InstanceLifecycle"] = lifecycle
        if public:
            it["PublicIpAddress"] = f"18.{self.rnd.randint(1, 250)}.{self.rnd.randint(1, 250)}.{self.rnd.randint(1, 250)}"
            self.add(region, "enis", {"NetworkInterfaceId": self.nid("eni"), "Status": "in-use", "InterfaceType": "interface",
                                      "Groups": [{"GroupId": "sg-app"}], "Association": {"PublicIp": it["PublicIpAddress"], "IpOwnerId": "amazon"},
                                      "Attachment": {"InstanceId": iid}})
        else:
            self.add(region, "enis", {"NetworkInterfaceId": self.nid("eni"), "Status": "in-use", "InterfaceType": "interface",
                                      "Groups": [{"GroupId": "sg-app"}], "Attachment": {"InstanceId": iid}})
        self.add(region, "instances", it)
        if cpu is not None:
            self.metric_over[("CPUUtilization", iid)] = cpu
        return it

    def volume(self, region, size, vt, attach=None, az="a", iops=None, created=None, name=None):
        vid = self.nid("vol")
        v = {"VolumeId": vid, "Size": size, "VolumeType": vt, "Iops": iops or (3000 if vt == "gp3" else min(16000, max(100, size * 3))),
             "State": "in-use" if attach else "available", "CreateTime": ago(created or self.rnd.randint(30, 600)),
             "Attachments": [{"InstanceId": attach}] if attach else [], "AvailabilityZone": region + az,
             "Tags": T(Name=name) if name else []}
        return self.add(region, "volumes", v)

    def snapshot(self, region, vol_id, size, days):
        return self.add(region, "snapshots", {"SnapshotId": self.nid("snap"), "VolumeId": vol_id, "VolumeSize": size,
                                               "StartTime": ago(days), "Description": "backup manual", "StorageTier": "standard"})

    def sg(self, region, name, used=True, open_port=None):
        gid = self.nid("sg")
        perms = [{"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "10.0.0.0/8"}]}]
        if open_port:
            perms.append({"IpProtocol": "tcp", "FromPort": open_port, "ToPort": open_port, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]})
        self.add(region, "sgs", {"GroupId": gid, "GroupName": name, "VpcId": "vpc-main", "IpPermissions": perms})
        if used:
            self.add(region, "enis", {"NetworkInterfaceId": self.nid("eni"), "Status": "in-use", "InterfaceType": "lambda",
                                      "Groups": [{"GroupId": gid}]})
        return gid

    def alb(self, region, name, typ="application", targets=2, healthy=None, req=50000, listeners=1, tgs=1):
        lid = f"{self.rnd.getrandbits(40):010x}"
        arn = f"arn:aws:elasticloadbalancing:{region}:{self.id}:loadbalancer/{'app' if typ == 'application' else 'net'}/{name}/{lid}"
        self.add(region, "lbs", {"LoadBalancerArn": arn, "LoadBalancerName": name, "Type": typ, "Scheme": "internet-facing",
                                 "State": {"Code": "active"}, "CreatedTime": ago(self.rnd.randint(90, 900)),
                                 "DNSName": f"{name}-{lid[:6]}.{region}.elb.amazonaws.com", "AvailabilityZones": [{}, {}, {}],
                                 "_listeners": listeners})
        for k in range(tgs):
            self.add(region, "tgs", {"TargetGroupArn": f"{arn.replace('loadbalancer', 'targetgroup')}-{k}", "TargetGroupName": f"{name}-tg{k}",
                                     "TargetType": "ip", "LoadBalancerArns": [arn], "_targets": targets,
                                     "_healthy": targets if healthy is None else healthy})
        dim = arn.split(":loadbalancer/")[-1]
        self.metric_over[("RequestCount" if typ == "application" else "NewFlowCount", dim)] = req
        return arn

    def rds(self, region, iid, cls, engine, version, multi=False, storage=("gp3", 100), status="available", cluster=None,
            retention=7, cpu=(20, 60), conns=(5, 80), pi=None, tags=None):
        d = {"DBInstanceIdentifier": iid, "DBInstanceClass": cls, "Engine": engine, "EngineVersion": version,
             "DBInstanceStatus": status, "MultiAZ": multi, "StorageType": storage[0], "AllocatedStorage": storage[1],
             "DBClusterIdentifier": cluster, "BackupRetentionPeriod": retention, "PerformanceInsightsEnabled": bool(pi),
             "PerformanceInsightsRetentionPeriod": pi, "InstanceCreateTime": ago(self.rnd.randint(200, 1500)),
             "TagList": T(**(tags or {"ManagedBy": "terraform"}))}
        self.add(region, "rds", d)
        self.metric_over[("CPUUtilization", iid)] = cpu
        self.metric_over[("DatabaseConnections", iid)] = conns
        return d


# =============================================================================== contas

def build_dev():
    a = Acct("pagamentos-dev", "111111111111", "pagamentos-dev", "DEV", 11)
    r = "sa-east-1"
    a.G["tag_untagged_pct"] = 0.58
    for k in ("a", "b", "c"):
        a.add(r, "subnets", {"SubnetId": f"subnet-priv-{k}", "AvailabilityZone": r + k, "VpcId": "vpc-main"})
    a.add(r, "vpcs", {"VpcId": "vpc-main", "IsDefault": False, "CidrBlock": "10.10.0.0/16"})
    a.instance(r, "t2.medium", "dev-bastion", public=True, cpu=(1, 3))
    a.instance(r, "m4.xlarge", "dev-jenkins-old", state="stopped", stopped_days=131, vols=((200, "gp2"), (500, "gp2")))
    a.instance(r, "m5.xlarge", "dev-api-legacy", cpu=(4, 22), vols=((100, "gp2"),))
    a.instance(r, "c5.large", "dev-worker-batch", cpu=(30, 55), vols=((50, "gp2"),))
    a.instance(r, "r5.large", "dev-ferramentas-dados", cpu=(15, 45), vols=((300, "gp2"),), monitoring="enabled")
    for k in range(3):
        a.instance(r, "m5.large", f"dev-eks-node-{k}", tags={"eks:cluster-name": "dev-eks", "aws:autoscaling:groupName": "eks-ng-general"},
                   cpu=(25, 70), vols=((80, "gp3"),))
    nodes = [i["InstanceId"] for i in a.L(r, "instances") if "eks-node" in str(i["Tags"])]
    a.add(r, "asgs", {"AutoScalingGroupName": "eks-ng-general", "MinSize": 2, "MaxSize": 6, "DesiredCapacity": 3,
                      "Instances": [{"InstanceId": i} for i in nodes], "Tags": T(**{"eks:cluster-name": "dev-eks"})})
    a.volume(r, 500, "gp2", name="dados-antigos-migracao", created=410)
    for k, pvc in enumerate(("data-kafka-dev-0", "data-elastic-dev-1")):
        v = a.volume(r, 100, "gp3", created=150 + k * 40)
        v["Tags"] = T(**{"kubernetes.io/created-for/pvc/name": pvc, "kubernetes.io/created-for/pvc/namespace": "dados",
                         "ebs.csi.aws.com/cluster": "true", "KubernetesCluster": "dev-eks"})
    api_legacy = next(i for i in a.L(r, "instances") if any(t["Value"] == "dev-api-legacy" for t in i["Tags"]))
    vq = a.volume(r, 200, "gp2", attach=api_legacy["InstanceId"], name="dados-teste-2024", created=380)
    a.metric_over[("VolumeReadOps", vq["VolumeId"])] = 0
    a.metric_over[("VolumeWriteOps", vq["VolumeId"])] = 0
    a.volume(r, 100, "gp3", name="teste-performance", created=95)
    a.volume(r, 50, "io1", iops=3000, name="poc-oracle", created=260)
    for k in range(38):
        a.snapshot(r, a.L(r, "volumes")[k % 6]["VolumeId"], a.rnd.choice([100, 200, 300, 500]), a.rnd.randint(190, 900))
    for k in range(14):
        a.snapshot(r, f"vol-removido{k:04d}", a.rnd.choice([50, 100, 250]), a.rnd.randint(60, 700))
    snaps = a.L(r, "snapshots")
    for k in range(7):
        a.add(r, "images", {"ImageId": a.nid("ami"), "Name": f"dev-golden-image-2025-{k+1:02d}", "CreationDate": ago(250 + k * 30),
                            "State": "available", "BlockDeviceMappings": [{"Ebs": {"SnapshotId": snaps[-1 - k]["SnapshotId"]}}]})
    for k in range(3):
        a.add(r, "eips", {"AllocationId": a.nid("eipalloc"), "PublicIp": f"54.94.{k+10}.{k*7+3}"})
    for k in ("a", "b", "c"):
        nid = f"nat-dev{k}0000000000000"
        a.add(r, "nats", {"NatGatewayId": nid, "State": "available", "VpcId": "vpc-main", "SubnetId": f"subnet-priv-{k}",
                          "ConnectivityType": "public", "CreateTime": ago(500), "Tags": T(Name=f"dev-nat-{k}", ManagedBy="terraform")})
        a.metric_over[("BytesInFromSource", nid)] = 18 * GB
        a.metric_over[("BytesInFromDestination", nid)] = 6 * GB
    for s in ("ecr.api", "ecr.dkr", "logs", "sts", "secretsmanager"):
        a.add(r, "vpces", {"VpcEndpointId": a.nid("vpce"), "VpcEndpointType": "Interface", "ServiceName": f"com.amazonaws.{r}.{s}",
                           "VpcId": "vpc-main", "SubnetIds": ["subnet-priv-a", "subnet-priv-b", "subnet-priv-c"], "State": "available"})
    for k in range(12):
        a.sg(r, f"dev-sg-servico-{k}")
    for k in range(11):
        a.sg(r, f"dev-sg-sobra-{k}", used=False)
    a.sg(r, "dev-ssh-aberto", open_port=22)
    a.sg(r, "dev-rdp-poc", open_port=3389)
    for k in range(6):
        a.alb(r, f"dev-alb-svc{k}", req=a.rnd.randint(20000, 400000))
    a.alb(r, "dev-alb-poc-antiga", targets=0, req=0)
    a.alb(r, "dev-alb-hackathon", tgs=0, req=0)
    a.alb(r, "dev-nlb-grpc", typ="network", req=12)
    for k in range(5):
        a.add(r, "tgs", {"TargetGroupArn": f"arn:aws:elasticloadbalancing:{r}:{a.id}:targetgroup/dev-orfa-{k}/x", "TargetGroupName": f"dev-tg-orfa-{k}",
                         "TargetType": "ip", "LoadBalancerArns": [], "_targets": 0, "_healthy": 0})
    a.add(r, "clbs", {"LoadBalancerName": "dev-clb-legado", "DNSName": f"dev-clb-legado.{r}.elb.amazonaws.com", "Instances": [], "ListenerDescriptions": [{}]})
    a.add(r, "eks", {"name": "dev-eks", "version": "1.32", "status": "ACTIVE", "createdAt": ago(700), "upgradePolicy": {"supportType": "EXTENDED"},
                     "logging": {"clusterLogging": [{"enabled": True, "types": ["api", "audit", "authenticator", "controllerManager", "scheduler"]}]},
                     "tags": {"ManagedBy": "terraform"},
                     "_ngs": [{"nodegroupName": "ng-general", "capacityType": "ON_DEMAND", "instanceTypes": ["m5.large"], "amiType": "AL2_x86_64",
                               "version": "1.32", "scalingConfig": {"minSize": 2, "maxSize": 6, "desiredSize": 3}, "status": "ACTIVE"}],
                     "_addons": [("vpc-cni", "v1.18.1-eksbuild.1"), ("coredns", "v1.11.1-eksbuild.4"), ("kube-proxy", "v1.32.0-eksbuild.2")]})
    svcs = [("pix-api", 1024, 2048, 2, (12, 25)), ("boleto-api", 1024, 2048, 2, (20, 35)), ("conciliacao", 2048, 4096, 1, (10, 22)),
            ("notificacoes", 512, 1024, 2, (30, 50)), ("antifraude-mock", 2048, 4096, 1, (5, 12)), ("portal-web", 512, 1024, 2, (40, 60))]
    a.add(r, "ecs_clusters", {"clusterArn": f"arn:aws:ecs:{r}:{a.id}:cluster/dev-apps", "clusterName": "dev-apps", "status": "ACTIVE",
                              "runningTasksCount": 10, "activeServicesCount": 6, "registeredContainerInstancesCount": 0,
                              "settings": [{"name": "containerInsights", "value": "enhanced"}], "_svcs": svcs})
    a.add(r, "ecs_clusters", {"clusterArn": f"arn:aws:ecs:{r}:{a.id}:cluster/dev-legado", "clusterName": "dev-legado", "status": "ACTIVE",
                              "runningTasksCount": 0, "activeServicesCount": 0, "registeredContainerInstancesCount": 0, "settings": [], "_svcs": []})
    for k, (nm, sz) in enumerate([("pix-api", 22), ("boleto-api", 31), ("conciliacao", 18), ("notificacoes", 9), ("antifraude-mock", 40),
                                  ("portal-web", 12), ("base-images", 26), ("jobs", 8), ("poc-ml", 14)]):
        a.add(r, "ecr", {"repositoryName": nm, "createdAt": ago(600), "_lifecycle": k in (0, 1), "_gb": sz, "_imgs": int(sz * 4)})
    a.rds(r, "dev-postgres", "db.m5.large", "postgres", "13.15", multi=True, storage=("gp2", 500), retention=14, cpu=(8, 26), pi=31)
    a.rds(r, "dev-mysql57-legado", "db.t3.medium", "mysql", "5.7.44", storage=("gp2", 100), cpu=(1, 2), conns=(0, 0))
    a.add(r, "rds_clusters", {"DBClusterIdentifier": "dev-aurora-ledger", "Engine": "aurora-postgresql", "EngineVersion": "15.6", "Status": "available",
                              "DBClusterMembers": [{"DBInstanceIdentifier": "dev-aurora-ledger-1"}], "BackupRetentionPeriod": 7, "TagList": T(ManagedBy="terraform")})
    a.rds(r, "dev-aurora-ledger-1", "db.r6g.large", "aurora-postgresql", "15.6", storage=("aurora", 0), cluster="dev-aurora-ledger", cpu=(4, 12))
    a.add(r, "rds_clusters", {"DBClusterIdentifier": "dev-docdb", "Engine": "docdb", "EngineVersion": "3.6.0", "Status": "available",
                              "DBClusterMembers": [{"DBInstanceIdentifier": "dev-docdb-1"}, {"DBInstanceIdentifier": "dev-docdb-2"}],
                              "BackupRetentionPeriod": 7, "TagList": T(ManagedBy="terraform")})
    for k in (1, 2):
        a.rds(r, f"dev-docdb-{k}", "db.r5.large", "docdb", "3.6.0", storage=("docdb", 0), cluster="dev-docdb", cpu=(5, 18))
    for k in range(9):
        a.add(r, "rds_snaps", {"DBSnapshotIdentifier": f"dev-postgres-manual-{k}", "DBInstanceIdentifier": "dev-postgres",
                               "SnapshotCreateTime": ago(200 + k * 40), "AllocatedStorage": 500, "Engine": "postgres"})
    for k in range(4):
        a.add(r, "rds_snaps", {"DBSnapshotIdentifier": f"dev-oracle-poc-final-{k}", "DBInstanceIdentifier": "dev-oracle-poc",
                               "SnapshotCreateTime": ago(320 + k * 15), "AllocatedStorage": 250, "Engine": "oracle-se2"})
    a.add(r, "cache", {"CacheClusterId": "dev-redis-001", "CacheNodeType": "cache.m5.large", "Engine": "redis", "EngineVersion": "6.2.6",
                       "NumCacheNodes": 1, "CacheClusterStatus": "available", "ReplicationGroupId": "dev-redis", "CacheClusterCreateTime": ago(800)})
    a.add(r, "cache", {"CacheClusterId": "dev-redis-002", "CacheNodeType": "cache.m5.large", "Engine": "redis", "EngineVersion": "6.2.6",
                       "NumCacheNodes": 1, "CacheClusterStatus": "available", "ReplicationGroupId": "dev-redis", "CacheClusterCreateTime": ago(800)})
    a.metric_over[("CurrConnections", "dev-redis-001")] = (3, 40)
    a.add(r, "os", {"DomainName": "dev-logs", "EngineVersion": "Elasticsearch_7.4",
                    "ClusterConfig": {"InstanceType": "m5.large.search", "InstanceCount": 3, "DedicatedMasterEnabled": True,
                                      "DedicatedMasterType": "m5.large.search", "DedicatedMasterCount": 3, "ZoneAwarenessEnabled": True},
                    "EBSOptions": {"VolumeType": "gp2", "VolumeSize": 300}})
    a.metric_over[("CPUUtilization", "dev-logs")] = (6, 21)
    buckets = [("pagamentos-dev-data-lake", 3200, 0, None, "Disabled", 2_400_000), ("pagamentos-dev-artefatos", 640, 0, [{"ID": "tmp", "Status": "Enabled", "Expiration": {"Days": 30}, "Filter": {"Prefix": "tmp/"}}], "Enabled", 880_000),
               ("pagamentos-dev-logs-alb", 410, 0, None, "Disabled", 9_100_000), ("pagamentos-dev-uploads", 120, 0, None, "Enabled", 300_000),
               ("pagamentos-dev-terraform-state", 0.2, 0, None, "Enabled", 900), ("pagamentos-dev-poc-ml", 260, 0, None, "Disabled", 41_000),
               ("pagamentos-dev-tmp-2024", 0, 0, None, "Disabled", 0), ("pagamentos-dev-hackathon", 0, 0, None, "Disabled", 0)]
    for name, std, ia, rules, ver, objs in buckets:
        a.G.setdefault("buckets", []).append({"Name": name, "CreationDate": ago(500), "_region": r, "_rules": rules, "_ver": ver,
                                              "_tags": [{"Key": "ManagedBy", "Value": "terraform"}] if "state" in name or "artefatos" in name else []})
        a.s3sizes[name] = {"StandardStorage": std * GB, "StandardIAStorage": ia * GB, "_objs": objs}
    fns = [("pix-webhook", "python3.9", 512, 900000, 180), ("boleto-gerador", "python3.10", 1024, 300000, 900), ("notifica-email", "nodejs18.x", 256, 120000, 120),
           ("autorizador-mock", "nodejs20.x", 1024, 2_500_000, 60), ("etl-conciliacao", "python3.12", 3008, 4000, 120000),
           ("relatorios", "python3.12", 2048, 9000, 20000), ("token-rotacao", "python3.11", 128, 3000, 300), ("poc-chatbot", "python3.9", 1024, 0, 0),
           ("migracao-2024", "nodejs16.x", 512, 0, 0), ("health-checker", "python3.13", 128, 60000, 50)]
    for name, rt, mem, inv, dur in fns:
        a.add(r, "lambdas", {"FunctionName": name, "Runtime": rt, "Architectures": ["x86_64"], "MemorySize": mem, "Timeout": 30,
                             "LastModified": ago(400 if inv == 0 else 60), "PackageType": "Zip", "CodeSize": 5_000_000,
                             "Environment": {"Variables": {"DB_HOST": "valor-secreto-nao-deve-vazar", "LOG_LEVEL": "debug"}}})
        a.metric_over[("Invocations", name)] = inv / 14.0
        a.metric_over[("Duration", name)] = inv * dur / 14.0
    a.add(r, "lambda_pc", {"Function": "autorizador-mock", "AllocatedProvisionedConcurrentExecutions": 20, "RequestedProvisionedConcurrentExecutions": 20,
                           "FunctionArn": f"arn:aws:lambda:{r}:{a.id}:function:autorizador-mock:live"})
    a.add(r, "rest", {"id": "a1b2c3d4e5", "name": "dev-api-pagamentos", "createdDate": ago(700), "_stages": [{"stageName": "dev", "cacheClusterEnabled": True, "cacheClusterSize": "1.6"}], "_count": 2_000_000})
    a.add(r, "rest", {"id": "f6g7h8i9j0", "name": "dev-api-parceiros-v1", "createdDate": ago(900), "_stages": [{"stageName": "v1"}], "_count": 0})
    queues = [("pix-eventos", 400000, 20, True), ("pix-eventos-dlq", 0, 0, False), ("boleto-eventos", 90000, 0, False), ("conciliacao-jobs", 3000, 0, False),
              ("notificacoes", 250000, 0, False), ("poc-kafka-bridge", 0, 0, False), ("migracao-2024", 0, 0, False), ("antifraude-in", 0, 0, False),
              ("relatorios", 1200, 20, False)]
    for q, sent, wait, dlq in queues:
        a.add(r, "sqs", {"url": f"https://sqs.{r}.amazonaws.com/{a.id}/{q}", "attrs": {"ApproximateNumberOfMessages": "0", "ReceiveMessageWaitTimeSeconds": str(wait),
                         "RedrivePolicy": '{"deadLetterTargetArn":"arn:aws:sqs:%s:%s:pix-eventos-dlq","maxReceiveCount":5}' % (r, a.id) if dlq else "",
                         "MessageRetentionPeriod": "345600"}})
        a.metric_over[("NumberOfMessagesSent", q)] = sent / 14.0
        a.metric_over[("NumberOfEmptyReceives", q)] = (900000 if wait == 0 else 2000) / 1.0
    for t, conf, pend, pub in [("alertas-dev", 2, 0, 50), ("eventos-pix", 3, 0, 9000), ("deploy-notify", 0, 0, 0), ("poc-sms", 0, 1, 0), ("billing-alarm", 1, 1, 2)]:
        a.add(r, "sns", {"TopicArn": f"arn:aws:sns:{r}:{a.id}:{t}", "_c": conf, "_p": pend})
        a.metric_over[("NumberOfMessagesPublished", t)] = pub
    a.add(r, "acm", {"CertificateArn": f"arn:aws:acm:{r}:{a.id}:certificate/aaaa-1111", "DomainName": "legacy-api.dev.pagamentos.example",
                     "Status": "EXPIRED", "Type": "IMPORTED", "NotAfter": ago(9), "InUseBy": [f"arn:aws:elasticloadbalancing:{r}:{a.id}:loadbalancer/app/dev-alb-svc0/x"],
                     "CreatedAt": ago(400)})
    a.add(r, "acm", {"CertificateArn": f"arn:aws:acm:{r}:{a.id}:certificate/bbbb-2222", "DomainName": "*.dev.pagamentos.example", "Status": "ISSUED",
                     "Type": "AMAZON_ISSUED", "NotAfter": ahead(200), "InUseBy": ["x"], "RenewalEligibility": "ELIGIBLE", "CreatedAt": ago(160)})
    a.add(r, "acm", {"CertificateArn": f"arn:aws:acm:{r}:{a.id}:certificate/cccc-3333", "DomainName": "poc.dev.pagamentos.example", "Status": "ISSUED",
                     "Type": "AMAZON_ISSUED", "NotAfter": ahead(80), "InUseBy": [], "CreatedAt": ago(300)})
    a.add(r, "acm", {"CertificateArn": f"arn:aws:acm:{r}:{a.id}:certificate/dddd-4444", "DomainName": "novo.dev.pagamentos.example", "Status": "PENDING_VALIDATION",
                     "Type": "AMAZON_ISSUED", "InUseBy": [], "CreatedAt": ago(45)})
    a.add(r, "pca", {"Arn": f"arn:aws:acm-pca:{r}:{a.id}:certificate-authority/1234-dev", "Status": "ACTIVE", "Type": "SUBORDINATE",
                     "UsageMode": "GENERAL_PURPOSE", "CreatedAt": ago(500)})
    for k in range(34):
        big = k < 9
        a.add(r, "logs", {"logGroupName": f"/aws/{'eks/dev-eks/cluster' if k == 0 else ('lambda/' + fns[k % len(fns)][0] + str(k) if k < 20 else 'ecs/dev-apps/svc' + str(k))}",
                          "retentionInDays": None if k < 22 else (7 if k < 30 else 731), "storedBytes": (int(380 * GB / (k + 1)) if big else int(2 * GB) if k < 22 else int(0.3 * GB)),
                          "creationTime": int((NOW - dt.timedelta(days=500)).timestamp() * 1000)})
    for k in range(23):
        a.add(r, "alarms", {"AlarmName": f"dev-alarme-antigo-{k}", "StateValue": "INSUFFICIENT_DATA", "Namespace": "AWS/EC2", "StateUpdatedTimestamp": ago(120)})
    a.G["dashboards"] = 9
    for k in range(10):
        a.add(r, "kms", {"KeyId": f"dev-key-{k:02d}", "KeyManager": "CUSTOMER", "KeyState": "Disabled" if k < 3 else "Enabled", "CreationDate": ago(600),
                         "Description": f"chave {'poc' if k < 3 else 'app'} {k}"})
    for k in range(18):
        a.add(r, "secrets", {"Name": f"dev/app/segredo-{k}", "LastAccessedDate": ago(150 if k < 7 else 2), "LastChangedDate": ago(300), "CreatedDate": ago(600)})
    a.add(r, "ddb", {"TableName": "dev-idempotencia", "BillingModeSummary": {"BillingMode": "PROVISIONED"}, "ProvisionedThroughput": {"ReadCapacityUnits": 200, "WriteCapacityUnits": 200},
                     "TableSizeBytes": int(2 * GB), "_pitr": "ENABLED"})
    a.add(r, "ddb", {"TableName": "dev-poc-ledger", "BillingModeSummary": {"BillingMode": "PROVISIONED"}, "ProvisionedThroughput": {"ReadCapacityUnits": 100, "WriteCapacityUnits": 100},
                     "TableSizeBytes": int(0.1 * GB), "_pitr": "DISABLED"})
    a.metric_over[("ConsumedReadCapacityUnits", "dev-idempotencia")] = 200 * 86400 * 0.05
    a.metric_over[("ConsumedWriteCapacityUnits", "dev-idempotencia")] = 200 * 86400 * 0.04
    a.metric_over[("ConsumedReadCapacityUnits", "dev-poc-ledger")] = 0
    a.metric_over[("ConsumedWriteCapacityUnits", "dev-poc-ledger")] = 0
    a.add(r, "efs", {"FileSystemId": "fs-dev0001", "Name": "dev-compartilhado", "SizeInBytes": {"Value": int(310 * GB)}, "ThroughputMode": "bursting",
                     "NumberOfMountTargets": 3, "_lc": []})
    a.add(r, "efs", {"FileSystemId": "fs-dev0002", "Name": "dev-poc-antiga", "SizeInBytes": {"Value": int(45 * GB)}, "ThroughputMode": "bursting",
                     "NumberOfMountTargets": 0, "_lc": []})
    a.add(r, "msk", {"ClusterName": "dev-kafka", "ClusterType": "PROVISIONED", "State": "ACTIVE",
                     "Provisioned": {"NumberOfBrokerNodes": 3, "BrokerNodeGroupInfo": {"InstanceType": "kafka.m5.large"},
                                     "CurrentBrokerSoftwareInfo": {"KafkaVersion": "2.8.1"}}})
    a.add(r, "sm_notebooks", {"NotebookInstanceName": "dev-analise-fraude", "NotebookInstanceStatus": "InService", "InstanceType": "ml.m5.xlarge"})
    a.add(r, "codecommit", {"repositoryName": "infra-legado"})
    a.add(r, "trails", {"Name": "dev-trail-local", "TrailARN": "arn:trail/dev", "IsMultiRegionTrail": True, "_mgmt": True})
    a.add(r, "trails", {"Name": "org-trail", "TrailARN": "arn:trail/org", "IsMultiRegionTrail": True, "IsOrganizationTrail": True, "_mgmt": True})
    a.add(r, "config", {"name": "default", "recordingGroup": {"allSupported": True}, "recordingMode": {"recordingFrequency": "CONTINUOUS"}})
    a.add(r, "webacls", {"Name": "dev-waf-teste", "ARN": f"arn:aws:wafv2:{r}:{a.id}:regional/webacl/dev-waf-teste/1", "_res": 0})
    a.add(r, "analyzers", {"name": "dev-unused-access", "type": "ACCOUNT_UNUSED_ACCESS", "status": "ACTIVE"})
    a.add(r, "resolver", {"Id": "rslvr-in-dev01", "Direction": "INBOUND", "IpAddressCount": 2, "Status": "OPERATIONAL"})
    a.add(r, "client_vpn", {"ClientVpnEndpointId": "cvpn-endpoint-dev01", "Status": {"Code": "available"}, "_assoc": 2})
    # regiao esquecida
    r2 = "us-east-2"
    a.instance(r2, "t3.large", "teste-latencia-eua", cpu=(1, 4), public=True)
    a.instance(r2, "t3.large", "teste-latencia-eua-2", cpu=(1, 3))
    a.add(r2, "nats", {"NatGatewayId": "nat-useast2-old000000", "State": "available", "VpcId": "vpc-teste", "SubnetId": "subnet-x", "CreateTime": ago(300)})
    a.metric_over[("BytesInFromSource", "nat-useast2-old000000")] = 0.001 * GB
    a.metric_over[("BytesInFromDestination", "nat-useast2-old000000")] = 0.001 * GB
    a.rds(r2, "teste-eua-mysql", "db.t3.small", "mysql", "8.0.39", storage=("gp2", 20), cpu=(1, 3), conns=(0, 1))
    # IAM / globais
    for k in range(70):
        a.G.setdefault("roles", []).append({"RoleName": f"dev-role-{k}", "Path": "/", "CreateDate": ago(700), "_last": None if k < 6 else (200 if k < 28 else 3)})
    for k in range(4):
        a.G.setdefault("users", []).append({"UserName": f"svc-dev-legado-{k}", "CreateDate": ago(900), "_keys": [(ago(500 + k * 30), ago(40 if k else 300))]})
    for k in range(9):
        a.G.setdefault("policies", []).append({"PolicyName": f"dev-policy-sobra-{k}", "AttachmentCount": 0})
    a.G["zones"] = [
        {"Id": "/hostedzone/ZDEV001", "Name": "dev.pagamentos.example.", "Config": {"PrivateZone": False}, "ResourceRecordSetCount": 24,
         "_recs": [{"Name": "api.dev.pagamentos.example.", "Type": "A", "AliasTarget": {"DNSName": "dualstack.dev-alb-svc1-xxxxxx.sa-east-1.elb.amazonaws.com."}},
                   {"Name": "antigo.dev.pagamentos.example.", "Type": "A", "AliasTarget": {"DNSName": "dualstack.dev-alb-removido-123.sa-east-1.elb.amazonaws.com."}},
                   {"Name": "cdn.dev.pagamentos.example.", "Type": "A", "AliasTarget": {"DNSName": "d1removido.cloudfront.net."}}]},
        {"Id": "/hostedzone/ZDEV002", "Name": "poc-2023.pagamentos.example.", "Config": {"PrivateZone": False}, "ResourceRecordSetCount": 2, "_recs": []},
        {"Id": "/hostedzone/ZDEV003", "Name": "hackathon.internal.", "Config": {"PrivateZone": True}, "ResourceRecordSetCount": 2, "_recs": []},
    ]
    a.G["health_checks"] = [{"Id": f"hc-dev-{k}"} for k in range(3)]
    a.G["distributions"] = [{"Id": "EDEVCDN0001", "DomainName": "d111devcdn.cloudfront.net", "Enabled": True, "PriceClass": "PriceClass_All",
                             "Compress": False, "Aliases": ["static.dev.pagamentos.example"], "_req": 30000, "_bytes": 40 * GB}]
    # ferramentas nativas
    a.deny[("trustedadvisor", "list_recommendations")] = "AccessDeniedException"
    a.deny[("support", "describe_trusted_advisor_checks")] = "SubscriptionRequiredException"
    a.deny[("cost-optimization-hub", "list_enrollment_statuses")] = "AccessDeniedException"
    a.deny[("cost-optimization-hub", "list_recommendations")] = "AccessDeniedException"
    a.deny[("health", "describe_events")] = "SubscriptionRequiredException"
    a.G["co_status"] = "Inactive"
    a.G["budgets"] = []
    a.G["anomaly_monitors"] = []
    # custos
    a.ce = {"services": {"Amazon Elastic Compute Cloud - Compute": 1830, "EC2 - Other": 2160, "Amazon Relational Database Service": 1910,
                         "Amazon DocumentDB (with MongoDB compatibility)": 1180, "Amazon Elastic Container Service for Kubernetes": 438,
                         "Amazon Elastic Container Service": 690, "Amazon OpenSearch Service": 1420, "Amazon ElastiCache": 612,
                         "AmazonCloudWatch": 1340, "Amazon Simple Storage Service": 980, "Amazon Elastic Load Balancing": 520,
                         "Amazon Virtual Private Cloud": 610, "AWS Lambda": 260, "Amazon Managed Streaming for Apache Kafka": 690,
                         "Amazon SageMaker": 310, "AWS Private Certificate Authority": 400, "Amazon API Gateway": 52, "Amazon DynamoDB": 120,
                         "AWS Key Management Service": 34, "AWS Secrets Manager": 9, "Amazon Elastic File System": 112, "Amazon Route 53": 41,
                         "AWS Config": 215, "Amazon GuardDuty": 160, "AWS Security Hub": 88, "Amazon EC2 Container Registry (ECR)": 18,
                         "AWS Glue": 140, "Amazon Athena": 65, "AWS Step Functions": 22, "AWS CloudTrail": 46, "AWS WAF": 8},
            "growth": {"AmazonCloudWatch": 1.45, "Amazon OpenSearch Service": 1.08},
            "regions": {"sa-east-1": 0.93, "us-east-2": 0.04, "us-east-1": 0.02, "global": 0.01},
            "usage": [("EC2 - Other", "SAE1-NatGateway-Bytes", 880, 9500), ("EC2 - Other", "SAE1-NatGateway-Hours", 205, 2190),
                      ("EC2 - Other", "SAE1-DataTransfer-Regional-Bytes", 190, 19000), ("EC2 - Other", "SAE1-EBS:VolumeUsage.gp2", 410, 2150),
                      ("EC2 - Other", "SAE1-EBS:SnapshotUsage", 330, 4800), ("Amazon Virtual Private Cloud", "SAE1-PublicIPv4:InUseAddress", 51, 14000),
                      ("Amazon Virtual Private Cloud", "SAE1-VpcEndpoint-Hours", 240, 10950), ("AmazonCloudWatch", "SAE1-DataProcessing-Bytes", 760, 840),
                      ("AmazonCloudWatch", "SAE1-TimedStorage-ByteHrs", 390, 9500),
                      ("Amazon Elastic Container Service for Kubernetes", "SAE1-AmazonEKS-Hours:extendedSupport", 438, 730),
                      ("Amazon DocumentDB (with MongoDB compatibility)", "SAE1-ExtendedSupport:Yr1-Yr2:DocDB3.6", 410, 1460),
                      ("Amazon Relational Database Service", "SAE1-ExtendedSupport:Yr1-Yr2:PostgreSQL13", 464, 2920),
                      ("Amazon Relational Database Service", "SAE1-ExtendedSupport:Yr3:MySQL5.7", 464, 1460),
                      ("Amazon Elastic Compute Cloud - Compute", "SAE1-DataTransfer-Out-Bytes", 95, 610)],
            "anomalies": [], "sp": None, "tag_key": "CostCenter"}
    a.ce["week_bump"] = {"AmazonCloudWatch": 1.45}
    a.ce["forecast_growth"] = 1.03
    return a


def build_hml():
    a = Acct("pagamentos-hml", "222222222222", "pagamentos-hml", "HML", 22)
    r = "sa-east-1"
    a.G["tag_untagged_pct"] = 0.27
    for k in ("a", "b"):
        a.add(r, "subnets", {"SubnetId": f"subnet-priv-{k}", "AvailabilityZone": r + k, "VpcId": "vpc-main"})
        nid = f"nat-hml{k}0000000000000"
        a.add(r, "nats", {"NatGatewayId": nid, "State": "available", "VpcId": "vpc-main", "SubnetId": f"subnet-priv-{k}", "CreateTime": ago(400),
                          "Tags": T(ManagedBy="terraform")})
        a.metric_over[("BytesInFromSource", nid)] = 9 * GB
    a.add(r, "vpces", {"VpcEndpointId": "vpce-hml-s3", "VpcEndpointType": "Gateway", "ServiceName": f"com.amazonaws.{r}.s3", "VpcId": "vpc-main", "State": "available"})
    for k in range(4):
        a.instance(r, "m6i.xlarge", f"hml-eks-node-{k}", tags={"eks:cluster-name": "hml-eks", "karpenter.sh/nodepool": "default"}, cpu=(20, 65), vols=((80, "gp3"),))
    a.G["ci"] = {"hml-eks": {"node_cpu_reserved_capacity": 55, "node_memory_reserved_capacity": 61, "node_cpu_utilization": 31,
                             "node_memory_utilization": 52, "cluster_node_count": 4,
                             "ns": {"pix": (18, 9, 20, 16), "boleto": (14, 8, 15, 12), "conciliacao": (10, 6, 12, 10), "kube-system": (6, 4, 7, 6)}}}
    a.instance(r, "m5.2xlarge", "hml-carga-performance", cpu=(2, 9), vols=((200, "gp2"),))
    a.volume(r, 1000, "gp2", name="hml-dump-prd-2025", created=230)
    for k in range(10):
        a.snapshot(r, f"vol-hmlremovido{k}", 300, a.rnd.randint(100, 500))
    for k in range(4):
        a.alb(r, f"hml-alb-{k}", req=a.rnd.randint(5000, 80000))
    a.alb(r, "hml-alb-carga-2025", targets=3, healthy=0, req=4)
    a.add(r, "eks", {"name": "hml-eks", "version": "1.33", "status": "ACTIVE", "createdAt": ago(500), "upgradePolicy": {"supportType": "EXTENDED"},
                     "logging": {"clusterLogging": [{"enabled": True, "types": ["audit"]}]}, "tags": {"ManagedBy": "terraform"},
                     "_ngs": [{"nodegroupName": "ng-apps", "capacityType": "ON_DEMAND", "instanceTypes": ["m6i.xlarge"], "amiType": "AL2023_x86_64_STANDARD",
                               "version": "1.33", "scalingConfig": {"minSize": 3, "maxSize": 8, "desiredSize": 4}, "status": "ACTIVE"}],
                     "_addons": [("vpc-cni", "v1.19.0-eksbuild.1"), ("coredns", "v1.11.4-eksbuild.2")]})
    svcs = [("pix-api", 1024, 2048, 2, (15, 30)), ("boleto-api", 1024, 2048, 2, (18, 33)), ("conciliacao", 2048, 4096, 2, (10, 25)), ("portal-web", 512, 1024, 2, (35, 55))]
    a.add(r, "ecs_clusters", {"clusterArn": f"arn:aws:ecs:{r}:{a.id}:cluster/hml-apps", "clusterName": "hml-apps", "status": "ACTIVE", "runningTasksCount": 8,
                              "activeServicesCount": 4, "registeredContainerInstancesCount": 0, "settings": [{"name": "containerInsights", "value": "disabled"}], "_svcs": svcs})
    a.rds(r, "hml-postgres", "db.r5.xlarge", "postgres", "14.12", multi=True, storage=("gp3", 400), cpu=(10, 24), retention=7)
    a.add(r, "cache", {"CacheClusterId": "hml-valkey-001", "CacheNodeType": "cache.t4g.medium", "Engine": "valkey", "EngineVersion": "8.0",
                       "NumCacheNodes": 1, "CacheClusterStatus": "available", "ReplicationGroupId": "hml-valkey"})
    a.add(r, "os", {"DomainName": "hml-busca", "EngineVersion": "OpenSearch_2.11", "ClusterConfig": {"InstanceType": "r6g.large.search", "InstanceCount": 2,
                                                                                                         "ZoneAwarenessEnabled": True, "MultiAZWithStandbyEnabled": False},
                    "EBSOptions": {"VolumeType": "gp3", "VolumeSize": 200}})
    for name, std in [("pagamentos-hml-artefatos", 220), ("pagamentos-hml-uploads", 60), ("pagamentos-hml-dumps", 1400)]:
        a.G.setdefault("buckets", []).append({"Name": name, "CreationDate": ago(400), "_region": r,
                                              "_rules": [{"ID": "mpu", "Status": "Enabled", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}] if "uploads" in name else None,
                                              "_ver": "Disabled", "_tags": [{"Key": "ManagedBy", "Value": "terraform"}]})
        a.s3sizes[name] = {"StandardStorage": std * GB, "_objs": 50000}
    for name, rt, mem, inv, dur in [("pix-webhook", "python3.12", 512, 300000, 150), ("boleto-gerador", "python3.10", 1024, 90000, 800),
                                    ("autorizador", "nodejs20.x", 1024, 900000, 70), ("relatorios", "python3.12", 2048, 3000, 15000)]:
        a.add(r, "lambdas", {"FunctionName": name, "Runtime": rt, "Architectures": ["x86_64"], "MemorySize": mem, "LastModified": ago(40), "PackageType": "Zip"})
        a.metric_over[("Invocations", name)] = inv / 14.0
        a.metric_over[("Duration", name)] = inv * dur / 14.0
    for k in range(14):
        a.add(r, "logs", {"logGroupName": f"/aws/ecs/hml-apps/svc{k}", "retentionInDays": None if k < 6 else 30, "storedBytes": int((60 if k < 6 else 5) * GB)})
    for q in ("pix-eventos", "boleto-eventos", "notificacoes"):
        a.add(r, "sqs", {"url": f"https://sqs.{r}.amazonaws.com/{a.id}/{q}", "attrs": {"ReceiveMessageWaitTimeSeconds": "20"}})
        a.metric_over[("NumberOfMessagesSent", q)] = 5000
    a.add(r, "config", {"name": "default", "recordingGroup": {"allSupported": True}, "recordingMode": {"recordingFrequency": "DAILY"}})
    for k in range(40):
        a.G.setdefault("roles", []).append({"RoleName": f"hml-role-{k}", "Path": "/", "CreateDate": ago(500), "_last": 150 if k < 9 else 5})
    a.G["zones"] = [{"Id": "/hostedzone/ZHML001", "Name": "hml.pagamentos.example.", "Config": {"PrivateZone": False}, "ResourceRecordSetCount": 14, "_recs": []}]
    a.G["co_status"] = "Active"
    a.G["co_ec2"] = [("hml-carga-performance", "m5.2xlarge", "m5.large", 210.0)]
    a.G["budgets"] = [{"BudgetName": "hml-mensal", "BudgetLimit": {"Amount": "12000", "Unit": "USD"}, "BudgetType": "COST",
                       "CalculatedSpend": {"ActualSpend": {"Amount": "4300"}, "ForecastedSpend": {"Amount": "11800"}}}]
    a.G["anomaly_monitors"] = [{"MonitorName": "servicos"}]
    a.G["ta"] = [("Low Utilization Amazon EC2 Instances", "warning", 1, 230.0), ("Idle Load Balancers", "warning", 1, 25.0),
                 ("Underutilized Amazon EBS Volumes", "warning", 1, 190.0), ("Savings Plan", "ok", 0, 0.0)]
    a.deny[("trustedadvisor", "list_recommendations")] = "AccessDeniedException"
    a.deny[("cost-optimization-hub", "list_recommendations")] = "AccessDeniedException"
    a.deny[("cost-optimization-hub", "list_enrollment_statuses")] = "AccessDeniedException"
    a.deny[("ce", "get_rightsizing_recommendation")] = "AccessDeniedException"
    a.ce = {"services": {"Amazon Elastic Compute Cloud - Compute": 2420, "EC2 - Other": 1210, "Amazon Relational Database Service": 1730,
                         "Amazon Elastic Container Service for Kubernetes": 438, "Amazon Elastic Container Service": 560, "Amazon OpenSearch Service": 740,
                         "Amazon ElastiCache": 74, "AmazonCloudWatch": 610, "Amazon Simple Storage Service": 520, "Amazon Elastic Load Balancing": 330,
                         "Amazon Virtual Private Cloud": 310, "AWS Lambda": 90, "Amazon Route 53": 12, "AWS Config": 70, "Amazon GuardDuty": 120,
                         "AWS Security Hub": 60, "AWS Key Management Service": 18, "Amazon EC2 Container Registry (ECR)": 11, "AWS Glue": 95},
            "growth": {"Amazon Elastic Compute Cloud - Compute": 1.12},
            "regions": {"sa-east-1": 0.98, "us-east-1": 0.01, "global": 0.01},
            "usage": [("EC2 - Other", "SAE1-NatGateway-Bytes", 310, 3300), ("EC2 - Other", "SAE1-DataTransfer-Regional-Bytes", 120, 12000),
                      ("Amazon Elastic Container Service for Kubernetes", "SAE1-AmazonEKS-Hours:extendedSupport", 438, 730),
                      ("AmazonCloudWatch", "SAE1-DataProcessing-Bytes", 320, 355)],
            "anomalies": [], "tag_key": "CostCenter"}
    return a


def build_prd():
    a = Acct("pagamentos-prd", "333333333333", "pagamentos-prd", "PRD", 33)
    r = "sa-east-1"
    a.G["tag_untagged_pct"] = 0.12
    for k in ("a", "b", "c"):
        a.add(r, "subnets", {"SubnetId": f"subnet-priv-{k}", "AvailabilityZone": r + k, "VpcId": "vpc-main"})
        nid = f"nat-prd{k}0000000000000"
        a.add(r, "nats", {"NatGatewayId": nid, "State": "available", "VpcId": "vpc-main", "SubnetId": f"subnet-priv-{k}", "CreateTime": ago(900),
                          "Tags": T(ManagedBy="terraform")})
        a.metric_over[("BytesInFromSource", nid)] = 160 * GB
        a.metric_over[("BytesInFromDestination", nid)] = 55 * GB
    for k in range(12):
        a.instance(r, "m5.2xlarge", f"prd-eks-node-{k}", tags={"eks:cluster-name": "prd-eks"}, cpu=(30, 75), vols=((100, "gp3"),), az="abc"[k % 3])
    pnodes = [i["InstanceId"] for i in a.L(r, "instances") if "prd-eks-node" in str(i["Tags"])]
    a.add(r, "asgs", {"AutoScalingGroupName": "eks-ng-core-prd", "MinSize": 12, "MaxSize": 24, "DesiredCapacity": 12,
                      "Instances": [{"InstanceId": i} for i in pnodes],
                      "Tags": T(**{"eks:cluster-name": "prd-eks", "eks:nodegroup-name": "ng-core", "k8s.io/cluster-autoscaler/enabled": "true",
                                   "k8s.io/cluster-autoscaler/prd-eks": "owned"})})
    a.G["ci"] = {"prd-eks": {"node_cpu_reserved_capacity": 52, "node_memory_reserved_capacity": 45, "node_cpu_utilization": 21,
                             "node_memory_utilization": 41, "cluster_node_count": 12,
                             "ns": {"pix": (14, 5, 12, 10), "boleto": (9, 3, 8, 6), "conciliacao": (8, 2, 7, 6), "portal": (6, 4, 5, 4),
                                    "observabilidade": (6, 2, 6, 5), "kube-system": (5, 4, 4, 4), "antifraude": (4, 1, 3, 3)}}}
    a.G["k8s_lbs"] = {"prd-alb-0": "prd-eks", "prd-alb-1": "prd-eks", "prd-alb-2": "prd-eks"}
    for k in range(3):
        a.instance(r, "c5.xlarge", f"prd-gateway-adquirente-{k}", tags={"ManagedBy": "terraform"}, cpu=(35, 70), vols=((50, "gp2"),), public=True, az="abc"[k % 3])
    for k in range(8):
        a.alb(r, f"prd-alb-{k}", req=a.rnd.randint(2_000_000, 40_000_000))
    a.add(r, "eks", {"name": "prd-eks", "version": "1.33", "status": "ACTIVE", "createdAt": ago(900), "upgradePolicy": {"supportType": "EXTENDED"},
                     "logging": {"clusterLogging": [{"enabled": True, "types": ["audit", "api"]}]}, "tags": {"ManagedBy": "terraform"},
                     "_ngs": [{"nodegroupName": "ng-core", "capacityType": "ON_DEMAND", "instanceTypes": ["m5.2xlarge"], "amiType": "AL2_x86_64",
                               "version": "1.33", "scalingConfig": {"minSize": 12, "maxSize": 24, "desiredSize": 12}, "status": "ACTIVE"}],
                     "_addons": [("vpc-cni", "v1.18.3-eksbuild.1"), ("coredns", "v1.11.3-eksbuild.1")]})
    a.rds(r, "prd-postgres-main", "db.r5.2xlarge", "postgres", "14.12", multi=True, storage=("gp2", 2000), cpu=(25, 62), retention=35, pi=731)
    a.metric_over[("FreeStorageSpace", "prd-postgres-main")] = 1350 * 1024 ** 3
    a.add(r, "rds_clusters", {"DBClusterIdentifier": "prd-aurora-ledger", "Engine": "aurora-mysql", "EngineVersion": "8.0.mysql_aurora.3.08.0",
                              "Status": "available", "StorageType": "aurora", "DBClusterMembers": [{"DBInstanceIdentifier": f"prd-aurora-ledger-{k}"} for k in (1, 2, 3)],
                              "BackupRetentionPeriod": 35, "TagList": T(ManagedBy="terraform")})
    for k in (1, 2, 3):
        a.rds(r, f"prd-aurora-ledger-{k}", "db.r6g.2xlarge", "aurora-mysql", "8.0.mysql_aurora.3.08.0", storage=("aurora", 0), cluster="prd-aurora-ledger", cpu=(30, 70))
    for k in range(6):
        a.add(r, "rds_snaps", {"DBSnapshotIdentifier": f"prd-postgres-pre-gmud-{k}", "DBInstanceIdentifier": "prd-postgres-main",
                               "SnapshotCreateTime": ago(190 + k * 60), "AllocatedStorage": 2000, "Engine": "postgres"})
    for k in (1, 2, 3):
        a.add(r, "cache", {"CacheClusterId": f"prd-redis-00{k}", "CacheNodeType": "cache.r6g.large", "Engine": "redis", "EngineVersion": "7.1.0",
                           "NumCacheNodes": 1, "CacheClusterStatus": "available", "ReplicationGroupId": "prd-redis"})
    a.add(r, "os", {"DomainName": "prd-busca-transacoes", "EngineVersion": "OpenSearch_2.13",
                    "ClusterConfig": {"InstanceType": "r6g.large.search", "InstanceCount": 6, "DedicatedMasterEnabled": True,
                                      "DedicatedMasterType": "m6g.large.search", "DedicatedMasterCount": 3, "ZoneAwarenessEnabled": True},
                    "EBSOptions": {"VolumeType": "gp3", "VolumeSize": 500}})
    a.metric_over[("CPUUtilization", "prd-busca-transacoes")] = (8, 13)
    for name, std, rules, ver in [("pagamentos-prd-logs-auditoria", 12400, None, "Enabled"), ("pagamentos-prd-comprovantes", 3100,
                                  [{"ID": "it", "Status": "Enabled", "Transitions": [{"Days": 0, "StorageClass": "INTELLIGENT_TIERING"}],
                                    "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}], "Enabled"),
                                  ("pagamentos-prd-static", 18, None, "Disabled"), ("pagamentos-prd-backups-db", 5200, None, "Enabled")]:
        a.G.setdefault("buckets", []).append({"Name": name, "CreationDate": ago(900), "_region": r, "_rules": rules, "_ver": ver,
                                              "_tags": [{"Key": "ManagedBy", "Value": "terraform"}]})
        a.s3sizes[name] = {"StandardStorage": std * GB, "_objs": 40_000_000}
    for name, rt, mem, inv, dur in [("pix-webhook", "python3.12", 1024, 30_000_000, 120), ("autorizador-callback", "nodejs20.x", 1536, 18_000_000, 90),
                                    ("boleto-gerador", "python3.12", 1024, 4_000_000, 700), ("conciliacao-etl", "python3.11", 3008, 60000, 110000)]:
        a.add(r, "lambdas", {"FunctionName": name, "Runtime": rt, "Architectures": ["x86_64"], "MemorySize": mem, "LastModified": ago(20), "PackageType": "Zip"})
        a.metric_over[("Invocations", name)] = inv / 14.0
        a.metric_over[("Duration", name)] = inv * dur / 14.0
    a.add(r, "rest", {"id": "prdapi0001", "name": "prd-api-parceiros", "createdDate": ago(900),
                      "_stages": [{"stageName": "v1", "methodSettings": {"*/*": {"loggingLevel": "INFO", "dataTraceEnabled": True}}}], "_count": 30_000_000})
    for k in range(40):
        a.add(r, "logs", {"logGroupName": f"/aws/eks/prd-eks/app{k}", "retentionInDays": None if k < 8 else 90, "storedBytes": int((900 / (k + 1) if k < 8 else 30) * GB)})
    for q in ("pix-eventos", "boleto-eventos", "liquidacao", "notificacoes"):
        a.add(r, "sqs", {"url": f"https://sqs.{r}.amazonaws.com/{a.id}/{q}", "attrs": {"ReceiveMessageWaitTimeSeconds": "0" if q == "liquidacao" else "20"}})
        a.metric_over[("NumberOfMessagesSent", q)] = 2_000_000
        a.metric_over[("NumberOfEmptyReceives", q)] = 3_500_000 if q == "liquidacao" else 1000
    a.add(r, "acm", {"CertificateArn": f"arn:aws:acm:{r}:{a.id}:certificate/prd-parceiro", "DomainName": "parceiros.pagamentos.example", "Status": "ISSUED",
                     "Type": "IMPORTED", "NotAfter": ahead(21), "InUseBy": ["arn:alb"], "RenewalEligibility": "INELIGIBLE", "CreatedAt": ago(345)})
    a.add(r, "config", {"name": "default", "recordingGroup": {"allSupported": True}, "recordingMode": {"recordingFrequency": "CONTINUOUS"}})
    r1 = "us-east-1"
    a.add(r1, "acm", {"CertificateArn": f"arn:aws:acm:{r1}:{a.id}:certificate/prd-cdn", "DomainName": "*.pagamentos.example", "Status": "ISSUED",
                      "Type": "AMAZON_ISSUED", "NotAfter": ahead(250), "InUseBy": ["arn:cf"], "RenewalEligibility": "ELIGIBLE", "CreatedAt": ago(110)})
    a.G["distributions"] = [
        {"Id": "EPRDCDN0001", "DomainName": "d1prdstatic.cloudfront.net", "Enabled": True, "PriceClass": "PriceClass_All", "Compress": True,
         "Aliases": ["static.pagamentos.example"], "_req": 90_000_000, "_bytes": 7000 * GB},
        {"Id": "EPRDCDN0002", "DomainName": "d2prdcheckout.cloudfront.net", "Enabled": True, "PriceClass": "PriceClass_All", "Compress": False,
         "Aliases": ["checkout.pagamentos.example"], "_req": 40_000_000, "_bytes": 2600 * GB},
        {"Id": "EPRDCDN0003", "DomainName": "d3prdold.cloudfront.net", "Enabled": False, "PriceClass": "PriceClass_100", "Compress": True,
         "Aliases": [], "_req": 0, "_bytes": 0}]
    a.G["zones"] = [{"Id": "/hostedzone/ZPRD001", "Name": "pagamentos.example.", "Config": {"PrivateZone": False}, "ResourceRecordSetCount": 64, "_recs": []}]
    for k in range(60):
        a.G.setdefault("roles", []).append({"RoleName": f"prd-role-{k}", "Path": "/", "CreateDate": ago(800), "_last": 120 if k < 7 else 1})
    a.G["co_status"] = "Active"
    a.G["co_ec2"] = [("prd-gateway-adquirente-1", "c5.xlarge", "c6g.large", 118.0)]
    a.G["co_lambda"] = [("conciliacao-etl", "3008", "1769", 46.0)]
    a.G["budgets"] = [{"BudgetName": "prd-mensal", "BudgetLimit": {"Amount": "50000", "Unit": "USD"}, "BudgetType": "COST",
                       "CalculatedSpend": {"ActualSpend": {"Amount": "17100"}, "ForecastedSpend": {"Amount": "47900"}}}]
    a.G["anomaly_monitors"] = [{"MonitorName": "servicos-prd"}]
    a.G["ta"] = [("Low Utilization Amazon EC2 Instances", "ok", 0, 0.0), ("Savings Plan", "warning", 1, 2950.0),
                 ("Amazon RDS Reserved Instance Optimization", "warning", 1, 1380.0), ("Inactive NAT Gateways", "ok", 0, 0.0)]
    a.G["coh"] = True
    a.G["sp_active"] = [{"savingsPlanId": "sp-prd-0001", "savingsPlanType": "Compute", "paymentOption": "No Upfront", "commitment": "6.50",
                         "start": ago(330), "end": ahead(35), "state": "active"}]
    a.G["cache_ri"] = [{"ReservedCacheNodeId": "ri-cache-prd-01", "CacheNodeType": "cache.r6g.large", "CacheNodeCount": 3, "StartTime": ago(342),
                        "Duration": 31536000, "State": "active"}]
    a.ce = {"services": {"Amazon Elastic Compute Cloud - Compute": 11800, "EC2 - Other": 6900, "Amazon Relational Database Service": 9600,
                         "Amazon Elastic Container Service for Kubernetes": 438, "Amazon OpenSearch Service": 3900, "Amazon ElastiCache": 1250,
                         "AmazonCloudWatch": 3400, "Amazon Simple Storage Service": 6100, "Amazon CloudFront": 1950, "Amazon Elastic Load Balancing": 1400,
                         "Amazon Virtual Private Cloud": 980, "AWS Lambda": 1680, "Amazon API Gateway": 360, "Amazon DynamoDB": 820, "AWS WAF": 290,
                         "Amazon Route 53": 95, "AWS Config": 340, "Amazon GuardDuty": 610, "AWS Security Hub": 220, "AWS Key Management Service": 120,
                         "AWS Secrets Manager": 48, "Amazon Simple Queue Service": 140, "Amazon Simple Notification Service": 85,
                         "AWS Backup": 760, "Savings Plans for AWS Compute usage": 0, "Amazon Kinesis": 410, "AWS Glue": 520,
                         "Amazon EC2 Container Registry (ECR)": 64, "AWS Step Functions": 130, "Amazon EventBridge": 40, "Amazon Cognito": 210},
            "growth": {"Amazon Simple Storage Service": 1.06, "AmazonCloudWatch": 1.09},
            "regions": {"sa-east-1": 0.92, "us-east-1": 0.06, "global": 0.02},
            "usage": [("EC2 - Other", "SAE1-NatGateway-Bytes", 2350, 25300), ("EC2 - Other", "SAE1-NatGateway-Hours", 205, 2190),
                      ("EC2 - Other", "SAE1-DataTransfer-Regional-Bytes", 1150, 115000), ("Amazon Elastic Compute Cloud - Compute", "SAE1-DataTransfer-Out-Bytes", 740, 4800),
                      ("Amazon Relational Database Service", "SAE1-Aurora:StorageIOUsage", 1720, 8.6e9), ("Amazon Relational Database Service", "SAE1-Aurora:StorageUsage", 610, 4800),
                      ("Amazon Relational Database Service", "SAE1-Aurora:Multi-AZUsage:db.r6g.2xl", 3100, 2190),
                      ("Amazon CloudFront", "SA-DataTransfer-Out-Bytes", 1380, 9600), ("Amazon Virtual Private Cloud", "SAE1-PublicIPv4:InUseAddress", 88, 24000),
                      ("AmazonCloudWatch", "SAE1-DataProcessing-Bytes", 1810, 2000),
                      ("Amazon Elastic Container Service for Kubernetes", "SAE1-AmazonEKS-Hours:extendedSupport", 438, 730),
                      ("EC2 - Other", "SAE1-USE1-AWS-Out-Bytes", 160, 1100)],
            "anomalies": [{"AnomalyStartDate": ago(23)[:10], "AnomalyEndDate": ago(19)[:10], "Impact": {"TotalImpact": 1240.0},
                           "RootCauses": [{"Service": "AmazonCloudWatch", "Region": "sa-east-1", "UsageType": "SAE1-DataProcessing-Bytes"}]}],
            "sp": {"coverage": 38.0, "utilization": 99.2, "rec": 2950.0, "hourly": 9.8, "od": 13200.0},
            "ri_rec": {"Amazon Relational Database Service": 1380.0, "Amazon OpenSearch Service": 610.0},
            "tag_key": "CostCenter"}
    a.ce["week_bump"] = {"EC2 - Other": 1.11}
    a.ce["forecast_growth"] = 1.02
    return a


def build_tools():
    a = Acct("pagamentos-tools", "444444444444", "pagamentos-tools", "TOOLS", 44)
    r = "sa-east-1"
    a.G["tag_untagged_pct"] = 0.71
    a.add(r, "subnets", {"SubnetId": "subnet-priv-a", "AvailabilityZone": r + "a", "VpcId": "vpc-main"})
    a.add(r, "nats", {"NatGatewayId": "nat-tools000000000000", "State": "available", "VpcId": "vpc-main", "SubnetId": "subnet-priv-a", "CreateTime": ago(1400)})
    a.metric_over[("BytesInFromSource", "nat-tools000000000000")] = 0.4 * GB
    a.instance(r, "m4.large", "jenkins-agente-legado", state="stopped", stopped_days=260, vols=((300, "gp2"),))
    a.instance(r, "t3.medium", "sonarqube", cpu=(3, 18), vols=((100, "gp2"),))
    for k in range(18):
        a.add(r, "pipelines", {"name": f"pagamentos-{['pix', 'boleto', 'portal', 'conciliacao', 'antifraude', 'infra'][k % 6]}-pipeline-{k}", "pipelineType": "V1",
                               "created": ago(1300), "_last": 400 - k * 25 if k < 15 else 10})
    for k in range(22):
        a.add(r, "codebuild", {"name": f"build-{k}", "environment": {"computeType": "BUILD_GENERAL1_LARGE" if k < 6 else "BUILD_GENERAL1_MEDIUM",
                                                                       "image": "aws/codebuild/standard:5.0"}, "lastModified": ago(500)})
    for k in range(9):
        a.add(r, "codecommit", {"repositoryName": f"repo-legado-{k}"})
    for name, std in [("pagamentos-tools-artefatos-pipeline", 1100), ("pagamentos-tools-cache-build", 380), ("pagamentos-tools-logs", 90)]:
        a.G.setdefault("buckets", []).append({"Name": name, "CreationDate": ago(1400), "_region": r, "_rules": None, "_ver": "Enabled", "_tags": []})
        a.s3sizes[name] = {"StandardStorage": std * GB, "_objs": 1_200_000}
    for k in range(9):
        a.add(r, "kms", {"KeyId": f"tools-key-{k}", "KeyManager": "CUSTOMER", "KeyState": "Enabled", "CreationDate": ago(1300), "Description": f"artefatos pipeline {k}"})
    for k in range(10):
        a.add(r, "logs", {"logGroupName": f"/aws/codebuild/build-{k}", "retentionInDays": None, "storedBytes": int(25 * GB)})
    for k in range(35):
        a.G.setdefault("roles", []).append({"RoleName": f"tools-cross-account-deploy-{k}", "Path": "/", "CreateDate": ago(1300), "_last": 300 if k < 25 else 8})
    a.add(r, "trails", {"Name": "tools-trail", "TrailARN": "arn:trail/tools", "IsMultiRegionTrail": True, "_mgmt": True})
    a.add(r, "trails", {"Name": "org-trail", "TrailARN": "arn:trail/org", "IsMultiRegionTrail": True, "IsOrganizationTrail": True, "_mgmt": True})
    a.G["co_status"] = "Inactive"
    a.G["budgets"] = []
    a.G["anomaly_monitors"] = []
    a.deny[("trustedadvisor", "list_recommendations")] = "AccessDeniedException"
    a.deny[("support", "describe_trusted_advisor_checks")] = "SubscriptionRequiredException"
    a.deny[("cost-optimization-hub", "list_recommendations")] = "AccessDeniedException"
    a.deny[("cost-optimization-hub", "list_enrollment_statuses")] = "AccessDeniedException"
    a.deny[("compute-optimizer", "get_enrollment_status")] = "AccessDeniedException"
    a.ce = {"services": {"AWS CodePipeline": 18, "CodeBuild": 410, "Amazon Simple Storage Service": 52, "EC2 - Other": 290,
                         "Amazon Elastic Compute Cloud - Compute": 260, "AWS Key Management Service": 9, "AmazonCloudWatch": 140,
                         "AWS Config": 95, "AWS CloudTrail": 38, "Amazon GuardDuty": 41, "AWS CodeArtifact": 66, "Amazon Virtual Private Cloud": 35},
            "growth": {}, "regions": {"sa-east-1": 0.97, "global": 0.03},
            "usage": [("EC2 - Other", "SAE1-NatGateway-Hours", 68, 730), ("EC2 - Other", "SAE1-EBS:VolumeUsage.gp2", 76, 400)],
            "anomalies": [], "tag_key": "CostCenter"}
    a.G["squad_mix"] = {"sre": 1.0}
    a.ce["forecast_growth"] = 1.0
    return a


# =============================================================================== API falsa

def biz(name, env):
    """Tags de negócio fictícias por padrão de nome (para a aba Jornada da demo)."""
    n = (name or "").lower()
    base = {"ambiente": env, "produto": "pagamentos"}
    rules = [(("pix", "autorizador", "antifraude"), {"jornada": "pix", "departamento": "meios-de-pagamento", "setor": "01", "centro-custo": "00021", "squad": "squad-pix"}),
             (("boleto", "liquidacao"), {"jornada": "boleto", "departamento": "cobranca", "setor": "03", "centro-custo": "00027", "squad": "squad-boleto"}),
             (("concilia", "ledger", "relatorio", "contabil", "etl", "dados"), {"jornada": "conciliacao", "departamento": "contabil", "setor": "02", "centro-custo": "00031", "squad": "squad-backoffice"}),
             (("portal", "static", "checkout", "cdn", "web", "uploads", "comprovantes", "notifica"), {"jornada": "portal", "departamento": "canais-digitais", "setor": "07", "centro-custo": "00051", "squad": "squad-canais"}),
             (("eks", "nat", "logs", "bastion", "jenkins", "sonar", "pipeline", "build", "artefatos", "tools", "terraform", "redis", "busca", "kafka", "gateway"),
              {"jornada": "plataforma", "departamento": "tecnologia", "setor": "09", "centro-custo": "00010", "squad": "sre"})]
    for keys, tags in rules:
        if any(k in n for k in keys):
            base.update(tags)
            return base
    return base if _h(n) % 3 else None


class World:
    def __init__(self):
        self.acc = {}
        for b in (build_dev, build_hml, build_prd, build_tools):
            a = b()
            self.acc[a.profile] = a

    def handle(self, profile, svc, region, op, kw):
        a = self.acc.get(profile)
        if a is None:
            raise ClientError({"Error": {"Code": "InvalidClientTokenId", "Message": "profile desconhecido"}}, op)
        if (svc, op) in a.deny and a.deny[(svc, op)]:
            raise ClientError({"Error": {"Code": a.deny[(svc, op)], "Message": "simulado"}}, op)
        fn = getattr(self, "h_" + svc.replace("-", "_") + "__" + op, None)
        if fn is None:
            return {}
        return fn(a, region, kw)

    # ---------------------------------------------------------------- globais
    def h_sts__get_caller_identity(self, a, r, kw):
        return {"Account": a.id, "Arn": f"arn:aws:sts::{a.id}:assumed-role/celula-pagamentos-readonly/sre"}

    def h_ec2__describe_regions(self, a, r, kw):
        return {"Regions": [{"RegionName": x} for x in REGIONS]}

    def h_iam__list_account_aliases(self, a, r, kw):
        return {"AccountAliases": [a.alias]}

    def h_iam__list_roles(self, a, r, kw):
        return {"Roles": [{"RoleName": x["RoleName"], "Path": x["Path"], "CreateDate": x["CreateDate"]} for x in a.G.get("roles", [])]}

    def h_iam__get_role(self, a, r, kw):
        x = next((x for x in a.G.get("roles", []) if x["RoleName"] == kw["RoleName"]), {})
        return {"Role": {"RoleLastUsed": {"LastUsedDate": ago(x["_last"]), "Region": "sa-east-1"} if x.get("_last") is not None else {}}}

    def h_iam__list_users(self, a, r, kw):
        return {"Users": [{"UserName": u["UserName"], "CreateDate": u["CreateDate"]} for u in a.G.get("users", [])]}

    def h_iam__list_access_keys(self, a, r, kw):
        u = next((u for u in a.G.get("users", []) if u["UserName"] == kw["UserName"]), {"_keys": []})
        return {"AccessKeyMetadata": [{"AccessKeyId": f"AKIAFAKE{kw['UserName'][-1]}{i}XYZ", "Status": "Active", "CreateDate": c, "_lu": lu}
                                      for i, (c, lu) in enumerate(u["_keys"])]}

    def h_iam__get_access_key_last_used(self, a, r, kw):
        return {"AccessKeyLastUsed": {"LastUsedDate": ago(40)}}

    def h_iam__list_policies(self, a, r, kw):
        return {"Policies": a.G.get("policies", [])}

    def h_organizations__describe_organization(self, a, r, kw):
        return {"Organization": {"MasterAccountId": "999999999999", "Id": "o-ficticio"}}

    def h_shield__get_subscription_state(self, a, r, kw):
        return {"SubscriptionState": "INACTIVE"}

    def h_s3__list_buckets(self, a, r, kw):
        return {"Buckets": [{"Name": b["Name"], "CreationDate": b["CreationDate"]} for b in a.G.get("buckets", [])]}

    def _bucket(self, a, name):
        return next(b for b in a.G.get("buckets", []) if b["Name"] == name)

    def h_s3__get_bucket_location(self, a, r, kw):
        return {"LocationConstraint": self._bucket(a, kw["Bucket"])["_region"]}

    def h_s3__get_bucket_lifecycle_configuration(self, a, r, kw):
        b = self._bucket(a, kw["Bucket"])
        if not b["_rules"]:
            raise ClientError({"Error": {"Code": "NoSuchLifecycleConfiguration"}}, "GetBucketLifecycleConfiguration")
        return {"Rules": b["_rules"]}

    def h_s3__get_bucket_versioning(self, a, r, kw):
        return {"Status": self._bucket(a, kw["Bucket"])["_ver"]}

    def h_s3__list_bucket_intelligent_tiering_configurations(self, a, r, kw):
        return {"IntelligentTieringConfigurationList": []}

    def h_s3__get_bucket_tagging(self, a, r, kw):
        t = self._bucket(a, kw["Bucket"])["_tags"]
        if not t:
            raise ClientError({"Error": {"Code": "NoSuchTagSet"}}, "GetBucketTagging")
        return {"TagSet": t}

    def h_route53__list_hosted_zones(self, a, r, kw):
        return {"HostedZones": [{k: v for k, v in z.items() if not k.startswith("_")} for z in a.G.get("zones", [])]}

    def h_route53__list_resource_record_sets(self, a, r, kw):
        z = next(z for z in a.G["zones"] if z["Id"].endswith(kw["HostedZoneId"]))
        return {"ResourceRecordSets": [{"Name": z["Name"], "Type": "NS"}, {"Name": z["Name"], "Type": "SOA"}] + z["_recs"]}

    def h_route53__get_hosted_zone(self, a, r, kw):
        return {"VPCs": []}

    def h_route53__list_health_checks(self, a, r, kw):
        return {"HealthChecks": a.G.get("health_checks", [])}

    def h_cloudfront__list_distributions(self, a, r, kw):
        items = []
        for d in a.G.get("distributions", []):
            items.append({"Id": d["Id"], "DomainName": d["DomainName"], "Enabled": d["Enabled"], "Status": "Deployed", "PriceClass": d["PriceClass"],
                          "Aliases": {"Items": d["Aliases"]}, "Origins": {"Items": [{"Id": "s3", "DomainName": "origem.s3.amazonaws.com"}]},
                          "DefaultCacheBehavior": {"Compress": d["Compress"], "CachePolicyId": "658327ea-f89d-4fab-a63d-7e88639e58f6"}})
        return {"DistributionList": {"Items": items}}

    # ---------------------------------------------------------------- Cost Explorer
    def _months(self):
        today = NOW.date()
        cur = month_floor(today)
        return [add_months(cur, -k) for k in range(6, 0, -1)], cur, today

    def _svc_amount(self, a, svc, k_back):
        base = a.ce["services"][svc]
        g = a.ce.get("growth", {}).get(svc)
        if k_back == 0:
            return base
        if g and k_back >= 1:
            base = base / g
        noise = 1 + ((_h((a.id, svc, k_back)) % 7) - 3) / 100.0
        return base * (1 - 0.025 * (k_back - 1)) * noise

    def h_ce__get_cost_and_usage(self, a, r, kw):
        gb = [g["Key"] for g in kw.get("GroupBy", [])]
        start = kw["TimePeriod"]["Start"]
        months, cur, today = self._months()
        metric = kw["Metrics"][0]
        if kw.get("Granularity") == "DAILY" and gb == ["SERVICE"]:
            d0 = dt.date.fromisoformat(start)
            d1 = dt.date.fromisoformat(kw["TimePeriod"]["End"])
            out = []
            d = d0
            while d < d1:
                k = (d1 - d).days
                groups = []
                for svc, amt in a.ce["services"].items():
                    bump = a.ce.get("week_bump", {}).get(svc, 1.0) if k <= 7 else 1.0
                    v = amt / 30.0 * bump * (0.93 if d.weekday() >= 5 else 1.0) * (1 + (_h((a.id, svc, k)) % 7 - 3) / 100)
                    groups.append({"Keys": [svc], "Metrics": {metric: {"Amount": f"{v:.2f}", "Unit": "USD"}}})
                out.append({"TimePeriod": {"Start": d.isoformat(), "End": (d + dt.timedelta(days=1)).isoformat()}, "Groups": groups})
                d += dt.timedelta(days=1)
            return {"ResultsByTime": out}
        if kw.get("Granularity") == "DAILY":
            total = sum(a.ce["services"].values()) / 30.0
            out = []
            for k in range(30, 0, -1):
                d = today - dt.timedelta(days=k)
                spike = 1.35 if 19 <= k <= 23 and a.env == "PRD" else 1.0
                wk = 0.93 if d.weekday() >= 5 else 1.0
                out.append({"TimePeriod": {"Start": d.isoformat(), "End": (d + dt.timedelta(days=1)).isoformat()},
                            "Total": {metric: {"Amount": f"{total * spike * wk * (1 + (_h((a.id, k)) % 9 - 4) / 100):.2f}", "Unit": "USD"}}})
            return {"ResultsByTime": out}
        if gb == ["SERVICE"]:
            res = []
            for i, m in enumerate(months + [cur]):
                k_back = len(months) - 1 - i
                frac = 1.0
                if m == cur:
                    frac = (today.day - 1) / 30.0
                    k_back = 0
                groups = [{"Keys": [s], "Metrics": {metric: {"Amount": f"{self._svc_amount(a, s, max(0, k_back)) * frac:.2f}", "Unit": "USD"}}}
                          for s in a.ce["services"]]
                res.append({"TimePeriod": {"Start": m.isoformat()}, "Groups": groups, "Estimated": m == cur})
            return {"ResultsByTime": res}
        total = sum(a.ce["services"].values())
        if gb == ["REGION"]:
            return {"ResultsByTime": [{"TimePeriod": {"Start": start}, "Groups": [
                {"Keys": [rg if rg != "global" else "NoRegion"], "Metrics": {metric: {"Amount": f"{total * p:.2f}"}}} for rg, p in a.ce["regions"].items()]}]}
        if gb == ["SERVICE", "USAGE_TYPE"]:
            groups = [{"Keys": [s, u], "Metrics": {metric: {"Amount": f"{amt:.2f}"}, "UsageQuantity": {"Amount": f"{q}", "Unit": "GB"}}}
                      for s, u, amt, q in a.ce["usage"]]
            return {"ResultsByTime": [{"TimePeriod": {"Start": start}, "Groups": groups}]}
        if [g["Type"] for g in kw.get("GroupBy", [])] == ["TAG"] and kw["GroupBy"][0]["Key"] in ("squad", "centro-custo", "aws:createdBy"):
            key = kw["GroupBy"][0]["Key"]
            un = a.G.get("tag_untagged_pct", 0.3)
            frac = 1.0
            if start == month_floor(NOW.date()).isoformat():
                frac = (NOW.date().day - 1) / 30.0
            tot = total * frac
            if key == "aws:createdBy":
                who = a.G.get("creators", [("AssumedRole:AROAEXEMPLO:joao.silva", 0.5), ("AssumedRole:AROAEXEMPLO:terraform-ci", 0.3), ("IAMUser:999:jenkins", 0.2)])
                return {"ResultsByTime": [{"TimePeriod": {"Start": start}, "Groups": [
                    {"Keys": [f"aws:createdBy${n}"], "Metrics": {metric: {"Amount": f"{tot * un * p:.2f}"}}} for n, p in who]}]}
            mix = a.G.get("squad_mix", {"squad-pix": 0.34, "sre": 0.30, "squad-boleto": 0.14, "squad-backoffice": 0.12, "squad-canais": 0.10})
            cc = {"squad-pix": "00021", "sre": "00010", "squad-boleto": "00027", "squad-backoffice": "00031", "squad-canais": "00051"}
            groups = [{"Keys": [f"{key}$"], "Metrics": {metric: {"Amount": f"{tot * un:.2f}"}}}]
            for sq, p in mix.items():
                val = sq if key == "squad" else cc[sq]
                groups.append({"Keys": [f"{key}${val}"], "Metrics": {metric: {"Amount": f"{tot * (1 - un) * p:.2f}"}}})
            return {"ResultsByTime": [{"TimePeriod": {"Start": start}, "Groups": groups}]}
        if [g["Type"] for g in kw.get("GroupBy", [])] == ["TAG"]:
            key = kw["GroupBy"][0]["Key"]
            un = a.G.get("tag_untagged_pct", 0.3)
            return {"ResultsByTime": [{"TimePeriod": {"Start": start}, "Groups": [
                {"Keys": [f"{key}$"], "Metrics": {metric: {"Amount": f"{total * un:.2f}"}}},
                {"Keys": [f"{key}$pagamentos"], "Metrics": {metric: {"Amount": f"{total * (1 - un) * 0.8:.2f}"}}},
                {"Keys": [f"{key}$plataforma"], "Metrics": {metric: {"Amount": f"{total * (1 - un) * 0.2:.2f}"}}}]}]}
        return {"ResultsByTime": []}

    def h_ce__list_cost_allocation_tags(self, a, r, kw):
        return {"CostAllocationTags": [{"TagKey": k, "Status": "Active"} for k in ("CostCenter", "Ambiente", "squad", "centro-custo", "aws:createdBy")]}

    def h_ce__get_savings_plans_coverage(self, a, r, kw):
        sp = a.ce.get("sp") or {"coverage": 0.0, "od": sum(a.ce["services"].values()) * 0.25}
        return {"SavingsPlansCoverages": [{"Coverage": {"CoveragePercentage": str(sp["coverage"]), "OnDemandCost": str(sp.get("od", 0)),
                                                         "SpendCoveredBySavingsPlans": str(sp.get("od", 0) * sp["coverage"] / 100)}}]}

    def h_ce__get_savings_plans_utilization(self, a, r, kw):
        sp = a.ce.get("sp")
        if not sp:
            raise ClientError({"Error": {"Code": "DataUnavailableException"}}, "GetSavingsPlansUtilization")
        return {"Total": {"Utilization": {"UtilizationPercentage": str(sp["utilization"]), "UnusedCommitment": "38.0", "TotalCommitment": "4745"},
                          "Savings": {"NetSavings": "1610"}}}

    def h_ce__get_reservation_coverage(self, a, r, kw):
        svc = kw["Filter"]["Dimensions"]["Values"][0]
        pct = {"Amazon ElastiCache": 100.0}.get(svc, 0.0) if a.env == "PRD" else 0.0
        return {"Total": {"CoverageHours": {"CoverageHoursPercentage": str(pct)}}}

    def h_ce__get_reservation_utilization(self, a, r, kw):
        if a.env != "PRD":
            raise ClientError({"Error": {"Code": "DataUnavailableException"}}, "GetReservationUtilization")
        return {"Total": {"UtilizationPercentage": "100", "NetRISavings": "380"}}

    def h_ce__get_savings_plans_purchase_recommendation(self, a, r, kw):
        sp = a.ce.get("sp")
        if not sp:
            return {"SavingsPlansPurchaseRecommendation": {}}
        return {"SavingsPlansPurchaseRecommendation": {"SavingsPlansPurchaseRecommendationSummary": {
            "EstimatedMonthlySavingsAmount": str(sp["rec"]), "EstimatedSavingsPercentage": "22.3", "HourlyCommitmentToPurchase": str(sp["hourly"]),
            "CurrentOnDemandSpend": str(sp["od"])}}}

    def h_ce__get_reservation_purchase_recommendation(self, a, r, kw):
        v = (a.ce.get("ri_rec") or {}).get(kw["Service"])
        if not v:
            return {"Recommendations": []}
        return {"Recommendations": [{"RecommendationSummary": {"TotalEstimatedMonthlySavingsAmount": str(v), "TotalEstimatedMonthlySavingsPercentage": "31"},
                                     "RecommendationDetails": [{"InstanceDetails": {"Family": "r5" if "Relational" in kw["Service"] else "r6g"},
                                                                "RecommendedNumberOfInstancesToPurchase": "2"}]}]}

    def h_ce__get_anomaly_monitors(self, a, r, kw):
        return {"AnomalyMonitors": a.G.get("anomaly_monitors", [])}

    def h_ce__get_anomalies(self, a, r, kw):
        return {"Anomalies": a.ce.get("anomalies", [])}

    def h_savingsplans__describe_savings_plans(self, a, r, kw):
        return {"savingsPlans": a.G.get("sp_active", [])}

    def h_budgets__describe_budgets(self, a, r, kw):
        return {"Budgets": a.G.get("budgets", [])}

    def h_trustedadvisor__list_recommendations(self, a, r, kw):
        return {"recommendationSummaries": [{"name": n, "status": st, "pillars": ["cost_optimizing"],
                                             "resourcesAggregates": {"errorCount": 0, "okCount": 5, "warningCount": fl},
                                             "pillarSpecificAggregates": {"costOptimizing": {"estimatedMonthlySavings": sv}}}
                                            for n, st, fl, sv in a.G.get("ta", [])]}

    def h_support__describe_trusted_advisor_checks(self, a, r, kw):
        return {"checks": [{"id": f"chk{i}", "name": n, "category": "cost_optimizing"} for i, (n, *_r) in enumerate(a.G.get("ta", []))]}

    def h_support__describe_trusted_advisor_check_summaries(self, a, r, kw):
        return {"summaries": [{"checkId": f"chk{i}", "status": st, "resourcesSummary": {"resourcesFlagged": fl},
                               "categorySpecificSummary": {"costOptimizing": {"estimatedMonthlySavings": sv}}}
                              for i, (n, st, fl, sv) in enumerate(a.G.get("ta", []))]}

    def h_cost_optimization_hub__list_enrollment_statuses(self, a, r, kw):
        return {"items": [{"status": "Active"}]} if a.G.get("coh") else {"items": []}

    def h_cost_optimization_hub__list_recommendations(self, a, r, kw):
        return {"items": [{"resourceId": "prd-postgres-main", "actionType": "Rightsize", "estimatedMonthlySavings": 610.0, "region": "sa-east-1",
                           "currentResourceType": "RdsDbInstance"}]} if a.G.get("coh") else {"items": []}

    def h_health__describe_events(self, a, r, kw):
        return {"events": [{"eventTypeCode": "AWS_EKS_PLANNED_LIFECYCLE_EVENT", "service": "EKS", "region": "sa-east-1", "statusCode": "upcoming"}]}

    # ---------------------------------------------------------------- EC2 / VPC
    def h_resourcegroupstaggingapi__get_resources(self, a, r, kw):
        out = []

        def add(arn, name, extra=None):
            t = biz(name, a.env)
            if t is None and not extra:
                return
            t = dict(t or {}, **(extra or {}))
            out.append({"ResourceARN": arn, "Tags": [{"Key": k, "Value": v} for k, v in t.items()]})
        for i in a.L(r, "instances"):
            tg = {x["Key"]: x["Value"] for x in i["Tags"]}
            add(f"arn:aws:ec2:{r}:{a.id}:instance/{i['InstanceId']}", tg.get("Name", ""), {k: v for k, v in tg.items() if k == "Name"})
        for v in a.L(r, "volumes"):
            if v["Attachments"]:
                inst = next((i for i in a.L(r, "instances") if i["InstanceId"] == v["Attachments"][0]["InstanceId"]), None)
                nm = next((x["Value"] for x in (inst or {}).get("Tags", []) if x["Key"] == "Name"), "")
                add(f"arn:aws:ec2:{r}:{a.id}:volume/{v['VolumeId']}", nm)
        for n in a.L(r, "nats"):
            add(f"arn:aws:ec2:{r}:{a.id}:natgateway/{n['NatGatewayId']}", "nat")
        for lb in a.L(r, "lbs"):
            cl = a.G.get("k8s_lbs", {}).get(lb["LoadBalancerName"])
            add(lb["LoadBalancerArn"], lb["LoadBalancerName"], {"elbv2.k8s.aws/cluster": cl, "ingress.k8s.aws/stack": "apps"} if cl else None)
        for d in a.L(r, "rds"):
            add(f"arn:aws:rds:{r}:{a.id}:db:{d['DBInstanceIdentifier']}", d["DBInstanceIdentifier"])
        for f in a.L(r, "lambdas"):
            add(f"arn:aws:lambda:{r}:{a.id}:function:{f['FunctionName']}", f["FunctionName"])
        for q in a.L(r, "sqs"):
            nm = q["url"].rsplit("/", 1)[-1]
            add(f"arn:aws:sqs:{r}:{a.id}:{nm}", nm)
        for c in a.L(r, "eks"):
            add(f"arn:aws:eks:{r}:{a.id}:cluster/{c['name']}", c["name"])
            for ng in c["_ngs"]:
                add(f"arn:aws:eks:{r}:{a.id}:nodegroup/{c['name']}/{ng['nodegroupName']}/0000", c["name"])
        for c in a.L(r, "ecs_clusters"):
            for sv in c["_svcs"]:
                add(f"arn:aws:ecs:{r}:{a.id}:service/{c['clusterName']}/{sv[0]}", sv[0])
        for c in a.L(r, "cache"):
            add(f"arn:aws:elasticache:{r}:{a.id}:replicationgroup:{c['ReplicationGroupId']}", c["ReplicationGroupId"])
        for d in a.L(r, "os"):
            add(f"arn:aws:es:{r}:{a.id}:domain/{d['DomainName']}", d["DomainName"])
        for t in a.L(r, "ddb"):
            add(f"arn:aws:dynamodb:{r}:{a.id}:table/{t['TableName']}", t["TableName"])
        for x in a.L(r, "rest"):
            add(f"arn:aws:apigateway:{r}::/restapis/{x['id']}", x["name"])
        if r == "sa-east-1":
            for b in a.G.get("buckets", []):
                add(f"arn:aws:s3:::{b['Name']}", b["Name"])
        if r == "us-east-1":
            for d in a.G.get("distributions", []):
                add(f"arn:aws:cloudfront::{a.id}:distribution/{d['Id']}", " ".join(d["Aliases"]) or "cdn")
        seen = set()
        uniq = [x for x in out if not (x["ResourceARN"] in seen or seen.add(x["ResourceARN"]))]
        return {"ResourceTagMappingList": uniq}

    def h_ec2__describe_instances(self, a, r, kw):
        return {"Reservations": [{"Instances": a.L(r, "instances")}]}

    def h_ec2__describe_instance_types(self, a, r, kw):
        prev = {"t2", "m4", "c4", "r4", "m3"}
        return {"InstanceTypes": [{"InstanceType": t, "CurrentGeneration": t.split(".")[0] not in prev, "VCpuInfo": {"DefaultVCpus": 2},
                                   "ProcessorInfo": {"SupportedArchitectures": ["x86_64"]}} for t in kw.get("InstanceTypes", [])]}

    def h_ec2__describe_volumes(self, a, r, kw):
        return {"Volumes": a.L(r, "volumes")}

    def h_ec2__describe_snapshots(self, a, r, kw):
        return {"Snapshots": a.L(r, "snapshots")}

    def h_ec2__describe_images(self, a, r, kw):
        return {"Images": a.L(r, "images")}

    def h_ec2__describe_addresses(self, a, r, kw):
        return {"Addresses": a.L(r, "eips")}

    def h_ec2__describe_nat_gateways(self, a, r, kw):
        return {"NatGateways": a.L(r, "nats")}

    def h_ec2__describe_vpc_endpoints(self, a, r, kw):
        return {"VpcEndpoints": a.L(r, "vpces")}

    def h_ec2__describe_network_interfaces(self, a, r, kw):
        return {"NetworkInterfaces": a.L(r, "enis")}

    def h_ec2__describe_security_groups(self, a, r, kw):
        return {"SecurityGroups": a.L(r, "sgs")}

    def h_ec2__describe_subnets(self, a, r, kw):
        return {"Subnets": a.L(r, "subnets")}

    def h_ec2__describe_vpcs(self, a, r, kw):
        return {"Vpcs": a.L(r, "vpcs")}

    def h_ec2__describe_client_vpn_endpoints(self, a, r, kw):
        return {"ClientVpnEndpoints": a.L(r, "client_vpn")}

    def h_ec2__describe_client_vpn_target_networks(self, a, r, kw):
        e = next(x for x in a.L(r, "client_vpn") if x["ClientVpnEndpointId"] == kw["ClientVpnEndpointId"])
        return {"ClientVpnTargetNetworks": [{}] * e["_assoc"]}

    def h_autoscaling__describe_auto_scaling_groups(self, a, r, kw):
        return {"AutoScalingGroups": a.L(r, "asgs")}

    # ---------------------------------------------------------------- ELB
    def h_elbv2__describe_load_balancers(self, a, r, kw):
        return {"LoadBalancers": [{k: v for k, v in x.items() if not k.startswith("_")} for x in a.L(r, "lbs")]}

    def h_elbv2__describe_listeners(self, a, r, kw):
        lb = next(x for x in a.L(r, "lbs") if x["LoadBalancerArn"] == kw["LoadBalancerArn"])
        return {"Listeners": [{}] * lb["_listeners"]}

    def h_elbv2__describe_target_groups(self, a, r, kw):
        return {"TargetGroups": [{k: v for k, v in x.items() if not k.startswith("_")} for x in a.L(r, "tgs")]}

    def h_elbv2__describe_target_health(self, a, r, kw):
        tg = next(x for x in a.L(r, "tgs") if x["TargetGroupArn"] == kw["TargetGroupArn"])
        return {"TargetHealthDescriptions": [{"TargetHealth": {"State": "healthy" if i < tg["_healthy"] else "unhealthy"}} for i in range(tg["_targets"])]}

    def h_elb__describe_load_balancers(self, a, r, kw):
        return {"LoadBalancerDescriptions": a.L(r, "clbs")}

    # ---------------------------------------------------------------- EKS / ECS / ECR
    def h_eks__list_clusters(self, a, r, kw):
        return {"clusters": [c["name"] for c in a.L(r, "eks")]}

    def h_eks__describe_cluster(self, a, r, kw):
        c = next(c for c in a.L(r, "eks") if c["name"] == kw["name"])
        return {"cluster": {k: v for k, v in c.items() if not k.startswith("_")}}

    def h_eks__list_nodegroups(self, a, r, kw):
        c = next(c for c in a.L(r, "eks") if c["name"] == kw["clusterName"])
        return {"nodegroups": [n["nodegroupName"] for n in c["_ngs"]]}

    def h_eks__describe_nodegroup(self, a, r, kw):
        c = next(c for c in a.L(r, "eks") if c["name"] == kw["clusterName"])
        return {"nodegroup": next(n for n in c["_ngs"] if n["nodegroupName"] == kw["nodegroupName"])}

    def h_eks__list_addons(self, a, r, kw):
        c = next(c for c in a.L(r, "eks") if c["name"] == kw["clusterName"])
        return {"addons": [x for x, _ in c["_addons"]]}

    def h_eks__describe_addon(self, a, r, kw):
        c = next(c for c in a.L(r, "eks") if c["name"] == kw["clusterName"])
        return {"addon": {"addonVersion": dict(c["_addons"])[kw["addonName"]], "status": "ACTIVE"}}

    def h_eks__describe_cluster_versions(self, a, r, kw):
        rows = [("1.31", "2025-11-26", "2026-11-26", "UNSUPPORTED"), ("1.32", "2026-03-23", "2027-03-23", "EXTENDED_SUPPORT"),
                ("1.33", "2026-07-29", "2027-07-29", "EXTENDED_SUPPORT"), ("1.34", "2026-12-02", "2027-12-02", "EXTENDED_SUPPORT"),
                ("1.35", "2027-03-27", "2028-03-27", "STANDARD_SUPPORT"), ("1.36", "2027-07-28", "2028-07-28", "STANDARD_SUPPORT")]
        return {"clusterVersions": [{"clusterVersion": v, "endOfStandardSupportDate": s + "T00:00:00Z", "endOfExtendedSupportDate": e + "T00:00:00Z",
                                     "versionStatus": st} for v, s, e, st in rows]}

    def h_ecs__list_clusters(self, a, r, kw):
        return {"clusterArns": [c["clusterArn"] for c in a.L(r, "ecs_clusters")]}

    def h_ecs__describe_clusters(self, a, r, kw):
        return {"clusters": [{k: v for k, v in c.items() if not k.startswith("_")} for c in a.L(r, "ecs_clusters") if c["clusterArn"] in kw["clusters"]]}

    def h_ecs__list_services(self, a, r, kw):
        c = next(c for c in a.L(r, "ecs_clusters") if c["clusterArn"] == kw["cluster"])
        return {"serviceArns": [f"{c['clusterArn'].replace(':cluster/', ':service/')}/{s[0]}" for s in c["_svcs"]]}

    def h_ecs__describe_services(self, a, r, kw):
        c = next(c for c in a.L(r, "ecs_clusters") if c["clusterArn"] == kw["cluster"])
        out = []
        for arn in kw["services"]:
            nm = arn.rsplit("/", 1)[-1]
            s = next(s for s in c["_svcs"] if s[0] == nm)
            out.append({"serviceName": nm, "launchType": "FARGATE", "desiredCount": s[3], "runningCount": s[3], "createdAt": ago(400),
                        "taskDefinition": f"arn:aws:ecs:{r}:{a.id}:task-definition/{c['clusterName']}-{nm}:7"})
            self_key = (c["clusterName"], nm)
            a.metric_over[("CPUUtilization", f"{self_key[0]}/{self_key[1]}")] = s[4]
            a.metric_over[("MemoryUtilization", f"{self_key[0]}/{self_key[1]}")] = (s[4][0] + 5, s[4][1] + 8)
        return {"services": out}

    def h_ecs__describe_task_definition(self, a, r, kw):
        nm = kw["taskDefinition"].split("/")[-1].split(":")[0]
        for c in a.L(r, "ecs_clusters"):
            for s in c["_svcs"]:
                if f"{c['clusterName']}-{s[0]}" == nm:
                    return {"taskDefinition": {"cpu": str(s[1]), "memory": str(s[2]), "requiresCompatibilities": ["FARGATE"],
                                               "containerDefinitions": [{"image": f"{a.id}.dkr.ecr.{r}.amazonaws.com/{s[0]}:latest",
                                                                         "environment": [{"name": "SENHA", "value": "nao-deve-vazar"}]}]}}
        return {"taskDefinition": {}}

    def h_ecr__describe_repositories(self, a, r, kw):
        return {"repositories": [{"repositoryName": x["repositoryName"], "createdAt": x["createdAt"]} for x in a.L(r, "ecr")]}

    def h_ecr__get_lifecycle_policy(self, a, r, kw):
        x = next(x for x in a.L(r, "ecr") if x["repositoryName"] == kw["repositoryName"])
        if not x["_lifecycle"]:
            raise ClientError({"Error": {"Code": "LifecyclePolicyNotFoundException"}}, "GetLifecyclePolicy")
        return {"lifecyclePolicyText": "{}"}

    def h_ecr__describe_images(self, a, r, kw):
        x = next(x for x in a.L(r, "ecr") if x["repositoryName"] == kw["repositoryName"])
        n = x["_imgs"]
        return {"imageDetails": [{"imageSizeInBytes": int(x["_gb"] * GB / n), "imageTags": ["v"] if i % 3 else []} for i in range(n)]}

    # ---------------------------------------------------------------- dados
    def h_rds__describe_db_instances(self, a, r, kw):
        return {"DBInstances": a.L(r, "rds")}

    def h_rds__describe_db_clusters(self, a, r, kw):
        return {"DBClusters": a.L(r, "rds_clusters")}

    def h_rds__describe_db_snapshots(self, a, r, kw):
        return {"DBSnapshots": a.L(r, "rds_snaps")}

    def h_rds__describe_db_major_engine_versions(self, a, r, kw):
        def lc(std_end, ext_end):
            return [{"LifecycleSupportName": "open-source-rds-standard-support", "LifecycleSupportStartDate": "2020-01-01", "LifecycleSupportEndDate": std_end},
                    {"LifecycleSupportName": "open-source-rds-extended-support", "LifecycleSupportStartDate": std_end, "LifecycleSupportEndDate": ext_end}]
        return {"DBMajorEngineVersions": [
            {"Engine": "mysql", "MajorEngineVersion": "5.7", "SupportedEngineLifecycles": lc("2024-02-29", "2027-02-28")},
            {"Engine": "mysql", "MajorEngineVersion": "8.0", "SupportedEngineLifecycles": lc("2026-07-31", "2029-07-31")},
            {"Engine": "postgres", "MajorEngineVersion": "13", "SupportedEngineLifecycles": lc("2026-02-28", "2029-02-28")},
            {"Engine": "postgres", "MajorEngineVersion": "14", "SupportedEngineLifecycles": lc("2027-02-28", "2030-02-28")},
            {"Engine": "aurora-postgresql", "MajorEngineVersion": "15", "SupportedEngineLifecycles": lc("2028-02-29", "2031-02-28")},
            {"Engine": "aurora-mysql", "MajorEngineVersion": "8.0", "SupportedEngineLifecycles": lc("2028-04-30", "2031-04-30")}]}

    def h_rds__describe_reserved_db_instances(self, a, r, kw):
        return {"ReservedDBInstances": []}

    def h_elasticache__describe_cache_clusters(self, a, r, kw):
        return {"CacheClusters": a.L(r, "cache")}

    def h_elasticache__describe_reserved_cache_nodes(self, a, r, kw):
        return {"ReservedCacheNodes": a.G.get("cache_ri", []) if r == "sa-east-1" else []}

    def h_opensearch__list_domain_names(self, a, r, kw):
        return {"DomainNames": [{"DomainName": d["DomainName"]} for d in a.L(r, "os")]}

    def h_opensearch__describe_domains(self, a, r, kw):
        return {"DomainStatusList": [d for d in a.L(r, "os") if d["DomainName"] in kw["DomainNames"]]}

    def h_lambda__list_functions(self, a, r, kw):
        return {"Functions": a.L(r, "lambdas")}

    def h_lambda__list_provisioned_concurrency_configs(self, a, r, kw):
        return {"ProvisionedConcurrencyConfigs": [p for p in a.L(r, "lambda_pc") if p["Function"] == kw["FunctionName"]]}

    def h_apigateway__get_rest_apis(self, a, r, kw):
        out = []
        for x in a.L(r, "rest"):
            out.append({k: v for k, v in x.items() if not k.startswith("_")})
            a.metric_over[("Count", x["name"])] = x["_count"] / 14.0
        return {"items": out}

    def h_apigateway__get_stages(self, a, r, kw):
        x = next(x for x in a.L(r, "rest") if x["id"] == kw["restApiId"])
        return {"item": x["_stages"]}

    def h_sqs__list_queues(self, a, r, kw):
        return {"QueueUrls": [q["url"] for q in a.L(r, "sqs")]}

    def h_sqs__get_queue_attributes(self, a, r, kw):
        q = next(q for q in a.L(r, "sqs") if q["url"] == kw["QueueUrl"])
        return {"Attributes": q["attrs"]}

    def h_sns__list_topics(self, a, r, kw):
        return {"Topics": [{"TopicArn": t["TopicArn"]} for t in a.L(r, "sns")]}

    def h_sns__get_topic_attributes(self, a, r, kw):
        t = next(t for t in a.L(r, "sns") if t["TopicArn"] == kw["TopicArn"])
        return {"Attributes": {"SubscriptionsConfirmed": str(t["_c"]), "SubscriptionsPending": str(t["_p"])}}

    def h_acm__list_certificates(self, a, r, kw):
        return {"CertificateSummaryList": [{"CertificateArn": c["CertificateArn"], "DomainName": c["DomainName"]} for c in a.L(r, "acm")]}

    def h_acm__describe_certificate(self, a, r, kw):
        return {"Certificate": next(c for c in a.L(r, "acm") if c["CertificateArn"] == kw["CertificateArn"])}

    def h_acm_pca__list_certificate_authorities(self, a, r, kw):
        return {"CertificateAuthorities": a.L(r, "pca")}

    def h_logs__describe_log_groups(self, a, r, kw):
        return {"logGroups": a.L(r, "logs")}

    def h_cloudwatch__describe_alarms(self, a, r, kw):
        return {"MetricAlarms": a.L(r, "alarms")}

    def h_cloudwatch__list_dashboards(self, a, r, kw):
        return {"DashboardEntries": [{}] * (a.G.get("dashboards", 0) if r == "sa-east-1" else 0)}

    def h_kms__list_keys(self, a, r, kw):
        return {"Keys": [{"KeyId": k["KeyId"]} for k in a.L(r, "kms")]}

    def h_kms__describe_key(self, a, r, kw):
        return {"KeyMetadata": next(k for k in a.L(r, "kms") if k["KeyId"] == kw["KeyId"])}

    def h_secretsmanager__list_secrets(self, a, r, kw):
        return {"SecretList": a.L(r, "secrets")}

    def h_dynamodb__list_tables(self, a, r, kw):
        return {"TableNames": [t["TableName"] for t in a.L(r, "ddb")]}

    def h_dynamodb__describe_table(self, a, r, kw):
        return {"Table": next(t for t in a.L(r, "ddb") if t["TableName"] == kw["TableName"])}

    def h_dynamodb__describe_continuous_backups(self, a, r, kw):
        t = next(t for t in a.L(r, "ddb") if t["TableName"] == kw["TableName"])
        return {"ContinuousBackupsDescription": {"PointInTimeRecoveryDescription": {"PointInTimeRecoveryStatus": t["_pitr"]}}}

    def h_efs__describe_file_systems(self, a, r, kw):
        return {"FileSystems": a.L(r, "efs")}

    def h_efs__describe_lifecycle_configuration(self, a, r, kw):
        return {"LifecyclePolicies": []}

    def h_kafka__list_clusters_v2(self, a, r, kw):
        return {"ClusterInfoList": a.L(r, "msk")}

    def h_sagemaker__list_notebook_instances(self, a, r, kw):
        return {"NotebookInstances": a.L(r, "sm_notebooks")}

    def h_codepipeline__list_pipelines(self, a, r, kw):
        return {"pipelines": [{"name": p["name"], "pipelineType": p["pipelineType"], "created": p["created"]} for p in a.L(r, "pipelines")]}

    def h_codepipeline__list_pipeline_executions(self, a, r, kw):
        p = next(p for p in a.L(r, "pipelines") if p["name"] == kw["pipelineName"])
        return {"pipelineExecutionSummaries": [{"startTime": ago(p["_last"]), "status": "Succeeded"}]}

    def h_codebuild__list_projects(self, a, r, kw):
        return {"projects": [p["name"] for p in a.L(r, "codebuild")]}

    def h_codebuild__batch_get_projects(self, a, r, kw):
        return {"projects": [p for p in a.L(r, "codebuild") if p["name"] in kw["names"]]}

    def h_codecommit__list_repositories(self, a, r, kw):
        return {"repositories": a.L(r, "codecommit")}

    def h_cloudtrail__describe_trails(self, a, r, kw):
        return {"trailList": a.L(r, "trails")}

    def h_cloudtrail__get_event_selectors(self, a, r, kw):
        return {"EventSelectors": [{"IncludeManagementEvents": True, "ReadWriteType": "All", "DataResources": []}]}

    def h_config__describe_configuration_recorders(self, a, r, kw):
        return {"ConfigurationRecorders": a.L(r, "config")}

    def h_wafv2__list_web_acls(self, a, r, kw):
        return {"WebACLs": a.L(r, "webacls") if kw.get("Scope") == "REGIONAL" else []}

    def h_wafv2__list_resources_for_web_acl(self, a, r, kw):
        return {"ResourceArns": []}

    def h_accessanalyzer__list_analyzers(self, a, r, kw):
        return {"analyzers": a.L(r, "analyzers")}

    def h_route53resolver__list_resolver_endpoints(self, a, r, kw):
        return {"ResolverEndpoints": a.L(r, "resolver")}

    def h_wellarchitected__list_workloads(self, a, r, kw):
        if a.env == "PRD" and r == "sa-east-1":
            return {"WorkloadSummaries": [{"WorkloadName": "pagamentos-prd", "RiskCounts": {"HIGH": 9, "MEDIUM": 14, "NONE": 31}, "Lenses": ["wellarchitected"],
                                           "UpdatedAt": ago(410)}]}
        return {"WorkloadSummaries": []}

    def h_compute_optimizer__get_enrollment_status(self, a, r, kw):
        return {"status": a.G.get("co_status", "Inactive")}

    def h_compute_optimizer__get_ec2_instance_recommendations(self, a, r, kw):
        out = []
        if r != "sa-east-1":
            return {"instanceRecommendations": []}
        for nm, cur, tgt, sv in a.G.get("co_ec2", []):
            iid = next((i["InstanceId"] for i in a.L(r, "instances") if {"Key": "Name", "Value": nm} in i["Tags"]), nm)
            out.append({"instanceArn": f"arn:aws:ec2:{r}:{a.id}:instance/{iid}", "currentInstanceType": cur, "finding": "OVER_PROVISIONED",
                        "recommendationOptions": [{"instanceType": tgt, "savingsOpportunity": {"estimatedMonthlySavings": {"value": sv}}}]})
        return {"instanceRecommendations": out}

    def h_compute_optimizer__get_lambda_function_recommendations(self, a, r, kw):
        if r != "sa-east-1":
            return {"lambdaFunctionRecommendations": []}
        return {"lambdaFunctionRecommendations": [
            {"functionArn": f"arn:aws:lambda:{r}:{a.id}:function:{nm}", "finding": "NotOptimized",
             "memorySizeRecommendationOptions": [{"memorySize": tgt, "savingsOpportunity": {"estimatedMonthlySavings": {"value": sv}}}]}
            for nm, cur, tgt, sv in a.G.get("co_lambda", [])]}

    def h_cloudwatch__list_metrics(self, a, r, kw):
        cl = {d["Name"]: d["Value"] for d in kw.get("Dimensions", [])}.get("ClusterName")
        ci = (a.G.get("ci") or {}).get(cl) if r == "sa-east-1" else None
        if not ci:
            return {"Metrics": []}
        if kw.get("MetricName", "").startswith("pod_"):
            return {"Metrics": [{"Namespace": "ContainerInsights", "MetricName": kw["MetricName"],
                                 "Dimensions": [{"Name": "ClusterName", "Value": cl}, {"Name": "Namespace", "Value": ns}]} for ns in ci["ns"]]}
        return {"Metrics": [{"Namespace": "ContainerInsights", "MetricName": kw.get("MetricName"), "Dimensions": [{"Name": "ClusterName", "Value": cl}]}]}

    def h_autoscaling__describe_scaling_activities(self, a, r, kw):
        return {"Activities": a.G.get("asg_activities", {}).get(kw.get("AutoScalingGroupName"), [])}

    def h_organizations__describe_effective_policy(self, a, r, kw):
        raise ClientError({"Error": {"Code": "EffectivePolicyNotFoundException", "Message": "simulado"}}, "DescribeEffectivePolicy")

    def h_ce__get_cost_and_usage_with_resources(self, a, r, kw):
        raise ClientError({"Error": {"Code": "DataUnavailableException", "Message": "dados por recurso desligados"}}, "GetCostAndUsageWithResources")

    def h_ce__list_cost_category_definitions(self, a, r, kw):
        return {"CostCategoryReferences": []}

    def h_ce__get_cost_forecast(self, a, r, kw):
        start = dt.date.fromisoformat(kw["TimePeriod"]["Start"])
        end = dt.date.fromisoformat(kw["TimePeriod"]["End"])
        total = sum(a.ce["services"].values())
        grow = a.ce.get("forecast_growth", 1.02)
        rows, acc = [], 0.0
        m = start
        while m < end:
            nm = add_months(month_floor(m), 1)
            stop = min(nm, end)
            days = (stop - m).days
            k = (m.year - NOW.date().year) * 12 + m.month - NOW.date().month
            mean = total / 30.0 * days * (grow ** (max(0, k) + 1))
            rows.append({"TimePeriod": {"Start": m.isoformat(), "End": stop.isoformat()}, "MeanValue": f"{mean:.2f}",
                         "PredictionIntervalLowerBound": f"{mean * 0.93:.2f}", "PredictionIntervalUpperBound": f"{mean * 1.08:.2f}"})
            acc += mean
            m = stop
        return {"Total": {"Amount": f"{acc:.2f}", "Unit": "USD"}, "ForecastResultsByTime": rows}

    def _ci(self, a, ms, dims, stat):
        ci = (a.G.get("ci") or {}).get(dims.get("ClusterName"))
        if not ci:
            return []
        name = ms["Metric"]["MetricName"]
        if dims.get("Namespace"):
            t = ci["ns"].get(dims["Namespace"])
            if not t:
                return []
            v = {"pod_cpu_reserved_capacity": t[0], "pod_cpu_utilization": t[1], "pod_memory_reserved_capacity": t[2], "pod_memory_utilization": t[3]}.get(name)
        else:
            v = ci.get(name)
        if v is None:
            return []
        rnd = random.Random(_h((a.id, name, str(dims))))
        f = 1.25 if stat == "Maximum" else 1.0
        return [v * f * (0.95 + 0.1 * rnd.random()) for _ in range(14)]

    def h_cloudwatch__get_metric_data(self, a, r, kw):
        res = []
        for q in kw["MetricDataQueries"]:
            ms = q["MetricStat"]
            name = ms["Metric"]["MetricName"]
            dims = {d["Name"]: d["Value"] for d in ms["Metric"]["Dimensions"]}
            if ms["Metric"].get("Namespace") == "ContainerInsights":
                res.append({"Id": q["Id"], "Values": self._ci(a, ms, dims, ms["Stat"])})
                continue
            key = dims.get("InstanceId") or dims.get("NatGatewayId") or dims.get("LoadBalancer") or dims.get("LoadBalancerName") \
                or dims.get("DBInstanceIdentifier") or dims.get("CacheClusterId") or dims.get("DomainName") or dims.get("QueueName") \
                or dims.get("TopicName") or dims.get("FunctionName") or dims.get("ApiName") or dims.get("ApiId") or dims.get("TableName") \
                or dims.get("BucketName") or dims.get("DistributionId") or dims.get("VolumeId")
            if dims.get("ClusterName") and dims.get("ServiceName"):
                key = f"{dims['ClusterName']}/{dims['ServiceName']}"
            vals = self._metric(a, name, key, ms["Stat"], dims)
            res.append({"Id": q["Id"], "Values": vals})
        return {"MetricDataResults": res}

    def _metric(self, a, name, key, stat, dims):
        if name == "BucketSizeBytes":
            v = a.s3sizes.get(key, {}).get(dims.get("StorageType"))
            return [v] if v else []
        if name == "NumberOfObjects":
            return [a.s3sizes.get(key, {}).get("_objs", 0)]
        if name in ("Requests", "BytesDownloaded"):
            d = next((d for d in a.G.get("distributions", []) if d["Id"] == key), None)
            if d is None:
                return []
            tot = d["_req"] if name == "Requests" else d["_bytes"] / 30 * 14
            return [tot / 14.0] * 14 if tot else []
        ov = a.metric_over.get((name, key))
        rnd = random.Random(_h((a.id, name, key)))
        if ov is None:
            ov = {"CPUUtilization": (20, 60), "DatabaseConnections": (5, 60), "CurrConnections": (10, 80), "MemoryUtilization": (40, 70)}.get(name, 1000)
        if isinstance(ov, tuple):
            lo, hi = ov
            if stat == "Maximum":
                return [hi * (0.8 + 0.2 * rnd.random()) for _ in range(13)] + [hi]
            return [lo + (hi - lo) * 0.3 * rnd.random() for _ in range(14)]
        if ov == 0:
            return [0.0] * 14 if name in ("VolumeReadOps", "VolumeWriteOps") else []
        return [ov * (0.9 + 0.2 * rnd.random()) for _ in range(14)]
