#!/usr/bin/env python3
"""
playbooks.py - "Como aplicar": comandos e trechos de IaC para executar cada recomendação.

Cada função recebe (r, ids, f) e devolve uma lista de strings (passos ou blocos de código):
  r   = região do achado
  ids = ids dos recursos do achado (até 25)
  f   = o próprio achado (dict), para usar title/resources/detail

IMPORTANTE: a skill NUNCA executa estes comandos (ela é somente leitura). Eles aparecem no relatório
para quem for aplicar a mudança via esteira/IaC, GMUD (produção) ou manualmente (DEV/HML).
Para adicionar o "Como aplicar" de uma regra nova, registre aqui com o mesmo rule_id (docs/RULES-ENGINE.md).
"""

PB = {}


def pb(*rules):
    def deco(fn):
        for r in rules:
            PB[r] = fn
        return fn
    return deco


def L(ids, n=25):
    return " ".join(ids[:n])


def get(rule, r, ids, f):
    fn = PB.get(rule)
    if not fn:
        return []
    try:
        return fn(r, [i for i in ids if i], f)
    except Exception:  # noqa - playbook nunca derruba a analise
        return []


# ------------------------------------------------------------------ EC2 / EBS / AMI / IP
@pb("EC2-STOPPED-LONG", "EC2-IDLE-CPU", "EMR-LONG-RUNNING-NONPROD")
def _ec2_terminate(r, ids, f):
    return [f"# 1) imagem final (rollback)\nfor i in {L(ids)}; do aws ec2 create-image --region {r} --instance-id $i --name \"$i-final-$(date +%F)\" --no-reboot; done",
            f"# 2) teste do grito: parar e aguardar 7 dias\naws ec2 stop-instances --region {r} --instance-ids {L(ids)}",
            f"# 3) encerrar (volumes com DeleteOnTermination=true saem juntos; confira os demais)\naws ec2 terminate-instances --region {r} --instance-ids {L(ids)}",
            "# Terraform: remova o bloco aws_instance/aws_launch_template do módulo e rode plan/apply na esteira"]


@pb("EC2-RIGHTSIZE", "EC2-PREV-GEN", "EC2-GRAVITON", "CO-EC2")
def _ec2_type(r, ids, f):
    tgt = ""
    for x in f.get("resources", []):
        d = x.get("detail", "")
        if "→" in d:
            tgt = d.split("→")[-1].strip().split(" ")[0]
            break
    tgt = tgt or "<novo-tipo>"
    out = [f"# Terraform / launch template\ninstance_type = \"{tgt}\"   # antes: ver detalhe do recurso"]
    if f.get("rule_id") == "EC2-GRAVITON":
        out.append("# imagem multi-arch (containers)\ndocker buildx build --platform linux/amd64,linux/arm64 -t <repo>:<tag> --push .\n"
                   "# AMI: use a variante arm64 (ex.: SSM /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64)")
    out.append(f"# mudança manual (janela/GMUD): exige parada\nfor i in {L(ids)}; do\n  aws ec2 stop-instances --region {r} --instance-ids $i && aws ec2 wait instance-stopped --region {r} --instance-ids $i\n"
               f"  aws ec2 modify-instance-attribute --region {r} --instance-id $i --instance-type '{{\"Value\":\"{tgt}\"}}'\n"
               f"  aws ec2 start-instances --region {r} --instance-ids $i\ndone")
    return out


@pb("EC2-SCHEDULE-NONPROD", "ASG-STATIC-NONPROD", "SAGEMAKER-NOTEBOOK-RUNNING", "REDSHIFT-NONPROD-RUNNING")
def _schedule(r, ids, f):
    if f.get("rule_id") == "ASG-STATIC-NONPROD":
        return [f"aws autoscaling put-scheduled-update-group-action --region {r} --auto-scaling-group-name {ids[0] if ids else '<asg>'} "
                "--scheduled-action-name desligar-noite --recurrence \"0 20 * * 1-5\" --time-zone America/Sao_Paulo --min-size 0 --max-size 0 --desired-capacity 0",
                f"aws autoscaling put-scheduled-update-group-action --region {r} --auto-scaling-group-name {ids[0] if ids else '<asg>'} "
                "--scheduled-action-name ligar-manha --recurrence \"0 8 * * 1-5\" --time-zone America/Sao_Paulo --min-size 1 --max-size 3 --desired-capacity 1"]
    return [f"# EventBridge Scheduler (08h-20h, seg-sex, horário de Brasília)\naws scheduler create-schedule --region {r} --name parar-{ids[0] if ids else 'recurso'} "
            "--schedule-expression \"cron(0 20 ? * MON-FRI *)\" --schedule-expression-timezone America/Sao_Paulo --flexible-time-window Mode=OFF "
            f"--target '{{\"Arn\":\"arn:aws:scheduler:::aws-sdk:ec2:stopInstances\",\"RoleArn\":\"<role-scheduler>\",\"Input\":\"{{\\\"InstanceIds\\\":[\\\"{ids[0] if ids else 'i-...'}\\\"]}}\"}}'",
            "# repita com startInstances às 08h (cron(0 8 ? * MON-FRI *)). Alternativa: Instance Scheduler on AWS com a tag Schedule=horario-comercial"]


@pb("EBS-UNATTACHED")
def _ebs_del(r, ids, f):
    return [f"for v in {L(ids)}; do aws ec2 create-snapshot --region {r} --volume-id $v --description \"final $v\" \\\n  --tag-specifications 'ResourceType=snapshot,Tags=[{{Key=Expira,Value=90d}}]'; done",
            f"for v in {L(ids)}; do aws ec2 delete-volume --region {r} --volume-id $v; done"]


@pb("EBS-GP2-TO-GP3", "EBS-IO1-REVIEW")
def _gp3(r, ids, f):
    return [f"# sem downtime (Elastic Volumes); uma modificação por volume a cada 6 h\nfor v in {L(ids)}; do aws ec2 modify-volume --region {r} --volume-id $v --volume-type gp3 --iops 3000 --throughput 125; done",
            "# Terraform: ebs_block_device / root_block_device { volume_type = \"gp3\" }  e  aws_ebs_volume { type = \"gp3\" }",
            "# Karpenter/EKS: EC2NodeClass.spec.blockDeviceMappings[].ebs.volumeType: gp3"]


@pb("EBS-SNAPSHOT-OLD", "EBS-SNAPSHOT-ORPHAN")
def _snap(r, ids, f):
    return [f"for s in {L(ids)}; do aws ec2 delete-snapshot --region {r} --snapshot-id $s; done",
            "# guarda longa sem acesso: aws ec2 modify-snapshot-tier --snapshot-id <id> --storage-tier archive  (75% mais barato, restore em 24-72 h)",
            "# política daqui para frente: Data Lifecycle Manager (aws dlm create-lifecycle-policy) com retenção por idade/contagem"]


@pb("AMI-UNUSED-OLD")
def _ami(r, ids, f):
    return [f"for a in {L(ids)}; do\n  snaps=$(aws ec2 describe-images --region {r} --image-ids $a --query 'Images[].BlockDeviceMappings[].Ebs.SnapshotId' --output text)\n"
            f"  aws ec2 deregister-image --region {r} --image-id $a\n  for s in $snaps; do aws ec2 delete-snapshot --region {r} --snapshot-id $s; done\ndone",
            "# daqui para frente: EC2 Image Builder com lifecycle policy (manter as N últimas AMIs)"]


@pb("EIP-UNASSOCIATED")
def _eip(r, ids, f):
    return [f"for a in {L(ids)}; do aws ec2 release-address --region {r} --allocation-id $a; done"]


@pb("NAT-IDLE")
def _nat_del(r, ids, f):
    return [f"# remova antes as rotas 0.0.0.0/0 que apontam para o NAT\naws ec2 describe-route-tables --region {r} --filters Name=route.nat-gateway-id,Values={ids[0] if ids else 'nat-...'}",
            f"aws ec2 delete-nat-gateway --region {r} --nat-gateway-id {ids[0] if ids else 'nat-...'}",
            "aws ec2 release-address --allocation-id <eipalloc do NAT>"]


@pb("NAT-PER-AZ-NONPROD")
def _nat_single(r, ids, f):
    return ["# terraform-aws-modules/vpc\nenable_nat_gateway     = true\nsingle_nat_gateway     = true\none_nat_gateway_per_az = false",
            "# CloudFormation/manual: aponte as route tables privadas de todas as AZs para um único NAT e exclua os demais"]


@pb("VPC-NO-GATEWAY-ENDPOINT", "DT-NAT-PROCESSING")
def _vpce(r, ids, f):
    vpc = next((i for i in ids if str(i).startswith("vpc-")), "<vpc-id>")
    rg = r if r != "global" else "<regiao>"
    return [f"aws ec2 create-vpc-endpoint --region {rg} --vpc-id {vpc} --vpc-endpoint-type Gateway --service-name com.amazonaws.{rg}.s3 --route-table-ids <rtb-privadas>",
            f"aws ec2 create-vpc-endpoint --region {rg} --vpc-id {vpc} --vpc-endpoint-type Gateway --service-name com.amazonaws.{rg}.dynamodb --route-table-ids <rtb-privadas>",
            "# Terraform\nresource \"aws_vpc_endpoint\" \"s3\" {\n  vpc_id            = module.vpc.vpc_id\n  service_name      = \"com.amazonaws.${var.region}.s3\"\n"
            "  vpc_endpoint_type = \"Gateway\"\n  route_table_ids   = module.vpc.private_route_table_ids\n}",
            "# maiores destinos do NAT: VPC Flow Logs → Athena: SELECT dstaddr, sum(bytes) ... WHERE interface_id = '<eni do NAT>' GROUP BY 1 ORDER BY 2 DESC",
            "# ECR: interface endpoints ecr.api + ecr.dkr (+ S3 gateway para as camadas) ou ECR pull-through cache"]


@pb("VPCE-INTERFACE-MULTI-AZ-NONPROD")
def _vpce_az(r, ids, f):
    return [f"for e in {L(ids)}; do aws ec2 modify-vpc-endpoint --region {r} --vpc-endpoint-id $e --remove-subnet-ids <subnets das AZs b/c>; done"]


@pb("ELB-NO-TARGETS", "ELB-IDLE-TRAFFIC", "CLB-NO-INSTANCES")
def _elb_del(r, ids, f):
    return [f"# confirme registros DNS que apontam para o LB antes\naws route53 list-resource-record-sets --hosted-zone-id <zona> --query \"ResourceRecordSets[?AliasTarget && contains(AliasTarget.DNSName, '{ids[0] if ids else ''}')]\"",
            f"aws elbv2 modify-load-balancer-attributes --region {r} --load-balancer-arn <arn> --attributes Key=deletion_protection.enabled,Value=false",
            f"aws elbv2 delete-load-balancer --region {r} --load-balancer-arn <arn de {ids[0] if ids else 'LB'}>",
            "# Classic: aws elb delete-load-balancer --load-balancer-name <nome>"]


@pb("TG-ORPHAN")
def _tg(r, ids, f):
    return [f"aws elbv2 describe-target-groups --region {r} --names {L(ids, 20)} --query 'TargetGroups[].TargetGroupArn' --output text | xargs -n1 aws elbv2 delete-target-group --region {r} --target-group-arn"]


@pb("ALB-CONSOLIDATE-NONPROD")
def _alb_cons(r, ids, f):
    return ["# EKS + AWS Load Balancer Controller: um ALB para vários Ingress\nmetadata:\n  annotations:\n    alb.ingress.kubernetes.io/group.name: dev-compartilhado\n    alb.ingress.kubernetes.io/group.order: \"10\"",
            "# ECS/EC2: um ALB por ambiente com regras de listener por host-header (svc.dev.dominio) apontando para target groups distintos"]


# ------------------------------------------------------------------ EKS / ECS / ECR
@pb("EKS-EXTENDED-SUPPORT", "EKS-STANDARD-ENDING")
def _eks_up(r, ids, f):
    c = (ids[0] if ids else "<cluster>").split("/")[0]
    return [f"# 1) pré-checagem: APIs depreciadas e add-ons\naws eks list-insights --region {r} --cluster-name {c} --filter categories=UPGRADE_READINESS",
            f"aws eks describe-addon-versions --region {r} --kubernetes-version <proxima-minor> --query 'addons[].{{n:addonName,v:addonVersions[0].addonVersion}}'",
            f"# 2) control plane: uma minor por vez\naws eks update-cluster-version --region {r} --name {c} --kubernetes-version <proxima-minor>",
            f"# 3) add-ons e nós\naws eks update-addon --region {r} --cluster-name {c} --addon-name vpc-cni --addon-version <versao> --resolve-conflicts PRESERVE\n"
            f"aws eks update-nodegroup-version --region {r} --cluster-name {c} --nodegroup-name <ng>",
            "# Terraform (módulo EKS): cluster_version = \"<proxima-minor>\" e upgrade_policy = { support_type = \"STANDARD\" } para nunca cair em Extended Support"]


@pb("EKS-NODEGROUP-SPOT-NONPROD")
def _eks_spot(r, ids, f):
    return ["# terraform-aws-modules/eks\neks_managed_node_groups = {\n  spot = {\n    capacity_type  = \"SPOT\"\n"
            "    instance_types = [\"m5.large\", \"m5a.large\", \"m6i.large\", \"m6a.large\", \"m7i.large\"]  # 4+ famílias\n    min_size = 0\n    max_size = 6\n  }\n}",
            "# mova os workloads stateless com nodeSelector eks.amazonaws.com/capacityType=SPOT e PodDisruptionBudget; com Karpenter: karpenter.sh/capacity-type In [spot]"]


@pb("EKS-NODEGROUP-GRAVITON")
def _eks_arm(r, ids, f):
    return ["# novo nodegroup ARM ao lado do x86\nami_type       = \"AL2023_ARM_64_STANDARD\"\ninstance_types = [\"m7g.2xlarge\", \"m6g.2xlarge\"]",
            "# imagens multi-arch: docker buildx build --platform linux/amd64,linux/arm64 ...; depois cordon/drain do nodegroup x86"]


@pb("EKS-NODEGROUP-AL2")
def _eks_al2(r, ids, f):
    return ["# Terraform: ami_type = \"AL2023_x86_64_STANDARD\" (ou BOTTLEROCKET_x86_64) em um nodegroup novo; migre com cordon/drain e remova o antigo",
            "# userdata AL2 (bootstrap.sh) não funciona no AL2023: use NodeConfig (nodeadm)"]


@pb("EKS-NODEGROUP-SCHEDULE-NONPROD")
def _eks_sched(r, ids, f):
    c = (ids[0] if ids else "cluster/ng").split("/")
    return [f"aws eks update-nodegroup-config --region {r} --cluster-name {c[0]} --nodegroup-name {c[-1]} --scaling-config minSize=0,maxSize=6,desiredSize=0   # 20h",
            f"aws eks update-nodegroup-config --region {r} --cluster-name {c[0]} --nodegroup-name {c[-1]} --scaling-config minSize=2,maxSize=6,desiredSize=2   # 08h",
            "# agende as duas chamadas com EventBridge Scheduler (alvo aws-sdk:eks:updateNodegroupConfig) ou use Karpenter + kube-downscaler"]


@pb("EKS-CONTROL-PLANE-LOGS-NONPROD")
def _eks_logs(r, ids, f):
    return [f"aws eks update-cluster-config --region {r} --name {ids[0] if ids else '<cluster>'} --logging '{{\"clusterLogging\":[{{\"types\":[\"api\",\"authenticator\",\"controllerManager\",\"scheduler\"],\"enabled\":false}},{{\"types\":[\"audit\"],\"enabled\":true}}]}}'",
            f"aws logs put-retention-policy --region {r} --log-group-name /aws/eks/{ids[0] if ids else '<cluster>'}/cluster --retention-in-days 7"]


@pb("ECS-FARGATE-SPOT-NONPROD")
def _ecs_spot(r, ids, f):
    c, s = ((ids[0] if ids else "cluster/servico").split("/") + [""])[:2]
    return [f"aws ecs put-cluster-capacity-providers --region {r} --cluster {c} --capacity-providers FARGATE FARGATE_SPOT --default-capacity-provider-strategy capacityProvider=FARGATE_SPOT,weight=1",
            f"aws ecs update-service --region {r} --cluster {c} --service {s} --capacity-provider-strategy capacityProvider=FARGATE_SPOT,weight=4 capacityProvider=FARGATE,weight=1,base=1 --force-new-deployment",
            "# Terraform: capacity_provider_strategy { capacity_provider = \"FARGATE_SPOT\" weight = 4 }  +  { capacity_provider = \"FARGATE\" weight = 1 base = 1 }"]


@pb("ECS-FARGATE-ARM64")
def _ecs_arm(r, ids, f):
    return ["# task definition\n\"runtimePlatform\": { \"cpuArchitecture\": \"ARM64\", \"operatingSystemFamily\": \"LINUX\" }",
            "docker buildx build --platform linux/amd64,linux/arm64 -t <conta>.dkr.ecr.<regiao>.amazonaws.com/<repo>:<tag> --push ."]


@pb("ECS-TASK-RIGHTSIZE")
def _ecs_size(r, ids, f):
    return ["# task definition: reduza à metade e acompanhe CPUUtilization/MemoryUtilization por 7 dias\n\"cpu\": \"512\", \"memory\": \"1024\"",
            "# ECS Service Auto Scaling: target tracking em ECSServiceAverageCPUUtilization = 60"]


@pb("ECS-SCHEDULE-NONPROD")
def _ecs_sched(r, ids, f):
    c, s = ((ids[0] if ids else "cluster/servico").split("/") + [""])[:2]
    return [f"aws application-autoscaling register-scalable-target --region {r} --service-namespace ecs --resource-id service/{c}/{s} --scalable-dimension ecs:service:DesiredCount --min-capacity 0 --max-capacity 4",
            f"aws application-autoscaling put-scheduled-action --region {r} --service-namespace ecs --resource-id service/{c}/{s} --scalable-dimension ecs:service:DesiredCount "
            "--scheduled-action-name noite --schedule \"cron(0 20 ? * MON-FRI *)\" --timezone America/Sao_Paulo --scalable-target-action MinCapacity=0,MaxCapacity=0",
            "# repita com 'manha' às 08h (MinCapacity=1)"]


@pb("ECS-CONTAINER-INSIGHTS-NONPROD")
def _ecs_ci(r, ids, f):
    return [f"aws ecs update-cluster-settings --region {r} --cluster {ids[0] if ids else '<cluster>'} --settings name=containerInsights,value=disabled"]


@pb("ECR-NO-LIFECYCLE")
def _ecr(r, ids, f):
    pol = '{"rules":[{"rulePriority":1,"description":"sem tag > 7 dias","selection":{"tagStatus":"untagged","countType":"sinceImagePushed","countUnit":"days","countNumber":7},"action":{"type":"expire"}},' \
          '{"rulePriority":2,"description":"manter 30 últimas","selection":{"tagStatus":"any","countType":"imageCountMoreThan","countNumber":30},"action":{"type":"expire"}}]}'
    return [f"for repo in {L(ids)}; do aws ecr put-lifecycle-policy --region {r} --repository-name $repo --lifecycle-policy-text '{pol}'; done"]


# ------------------------------------------------------------------ RDS / Aurora / DocumentDB / ElastiCache / OpenSearch
@pb("RDS-EXTENDED-SUPPORT", "RDS-STANDARD-ENDING")
def _rds_up(r, ids, f):
    i = ids[0] if ids else "<db>"
    return [f"# 1) teste em cópia: restore do snapshot e upgrade\naws rds describe-db-engine-versions --region {r} --engine <engine> --engine-version <atual> --query 'DBEngineVersions[].ValidUpgradeTarget[?IsMajorVersionUpgrade].EngineVersion'",
            f"# 2) Blue/Green (downtime de ~1 min no switchover)\naws rds create-blue-green-deployment --region {r} --blue-green-deployment-name {i}-upgrade --source <arn de {i}> --target-engine-version <alvo> --target-db-parameter-group-name <pg-da-nova-versao>",
            "aws rds switchover-blue-green-deployment --blue-green-deployment-identifier <id> --switchover-timeout 300",
            "# Terraform: engine_version = \"<alvo>\" + allow_major_version_upgrade = true + parameter group da nova família"]


@pb("RDS-MULTIAZ-NONPROD")
def _rds_maz(r, ids, f):
    return [f"for d in {L(ids)}; do aws rds modify-db-instance --region {r} --db-instance-identifier $d --no-multi-az --apply-immediately; done",
            "# Terraform: multi_az = false (só em DEV/HML)"]


@pb("RDS-RIGHTSIZE", "RDS-GRAVITON", "RDS-PREV-GEN", "CO-RDS")
def _rds_class(r, ids, f):
    tgt = next((x.get("detail", "").split("→")[-1].strip() for x in f.get("resources", []) if "→" in x.get("detail", "")), "<nova-classe>")
    return [f"for d in {L(ids)}; do aws rds modify-db-instance --region {r} --db-instance-identifier $d --db-instance-class {tgt}; done   # aplica na janela de manutenção",
            f"# Terraform: instance_class = \"{tgt}\" (com apply_immediately = false)"]


@pb("RDS-IDLE", "RDS-STOPPED")
def _rds_del(r, ids, f):
    return [f"for d in {L(ids)}; do aws rds delete-db-instance --region {r} --db-instance-identifier $d --final-db-snapshot-identifier $d-final-$(date +%F); done"]


@pb("RDS-SNAPSHOT-OLD", "RDS-SNAPSHOT-ORPHAN")
def _rds_snap(r, ids, f):
    return [f"for s in {L(ids)}; do aws rds delete-db-snapshot --region {r} --db-snapshot-identifier $s; done",
            "# cluster: aws rds delete-db-cluster-snapshot --db-cluster-snapshot-identifier <id>",
            "# guarda longa: aws rds start-export-task (Parquet no S3 + Glacier) antes de excluir"]


@pb("RDS-BACKUP-RETENTION-NONPROD")
def _rds_ret(r, ids, f):
    return [f"for d in {L(ids)}; do aws rds modify-db-instance --region {r} --db-instance-identifier $d --backup-retention-period 3 --apply-immediately; done"]


@pb("RDS-PI-LONG-RETENTION-NONPROD")
def _rds_pi(r, ids, f):
    return [f"for d in {L(ids)}; do aws rds modify-db-instance --region {r} --db-instance-identifier $d --performance-insights-retention-period 7; done"]


@pb("AURORA-SERVERLESS-NONPROD")
def _aur_sl(r, ids, f):
    return ["aws rds modify-db-cluster --db-cluster-identifier <cluster> --serverless-v2-scaling-configuration MinCapacity=0,MaxCapacity=8",
            f"aws rds modify-db-instance --region {r} --db-instance-identifier {ids[0] if ids else '<instancia>'} --db-instance-class db.serverless --apply-immediately"]


@pb("AURORA-IO-OPTIMIZED")
def _aur_io(r, ids, f):
    return ["aws rds modify-db-cluster --db-cluster-identifier <cluster> --storage-type aurora-iopt1 --apply-immediately   # pode voltar a 'aurora' 1x a cada 30 dias"]


@pb("DOCDB-REPLICAS-NONPROD")
def _docdb_rep(r, ids, f):
    return [f"aws docdb describe-db-clusters --region {r} --db-cluster-identifier {ids[0] if ids else '<cluster>'} --query 'DBClusters[].DBClusterMembers[?!IsClusterWriter].DBInstanceIdentifier'",
            f"aws docdb delete-db-instance --region {r} --db-instance-identifier <replica>"]


@pb("DOCDB-EXTENDED-SUPPORT")
def _docdb_up(r, ids, f):
    return [f"# 3.6 → 5.0: não há upgrade in-place de major; use mongodump/restore ou AWS DMS para um cluster 5.0\naws docdb create-db-cluster --region {r} --db-cluster-identifier {ids[0] if ids else 'cluster'}-50 --engine docdb --engine-version 5.0.0 ...",
            "# valide drivers (wire protocol), índices e operadores com o DocumentDB compatibility tool antes do corte"]


@pb("CACHE-VALKEY", "CACHE-EXTENDED-SUPPORT", "CACHE-STANDARD-ENDING")
def _valkey(r, ids, f):
    return [f"aws elasticache modify-replication-group --region {r} --replication-group-id {ids[0] if ids else '<rg>'} --engine valkey --engine-version 8.0 --cache-parameter-group-name default.valkey8 --apply-immediately",
            "# Terraform: engine = \"valkey\", engine_version = \"8.0\", parameter_group_name = \"default.valkey8\""]


@pb("CACHE-GRAVITON", "CACHE-REPLICAS-NONPROD")
def _cache_node(r, ids, f):
    if f.get("rule_id") == "CACHE-REPLICAS-NONPROD":
        return [f"aws elasticache decrease-replica-count --region {r} --replication-group-id {ids[0] if ids else '<rg>'} --new-replica-count 0 --apply-immediately",
                f"aws elasticache modify-replication-group --region {r} --replication-group-id {ids[0] if ids else '<rg>'} --no-multi-az-enabled --no-automatic-failover-enabled"]
    tgt = next((x.get("detail", "").split("→")[-1].strip() for x in f.get("resources", []) if "→" in x.get("detail", "")), "<novo-tipo>")
    return [f"aws elasticache modify-replication-group --region {r} --replication-group-id {ids[0] if ids else '<rg>'} --cache-node-type {tgt} --apply-immediately"]


@pb("OS-EXTENDED-SUPPORT")
def _os_up(r, ids, f):
    d = ids[0] if ids else "<dominio>"
    return [f"aws opensearch get-compatible-versions --region {r} --domain-name {d}",
            f"aws opensearch upgrade-domain --region {r} --domain-name {d} --target-version OpenSearch_2.19 --perform-check-only   # pré-checagem",
            f"aws opensearch upgrade-domain --region {r} --domain-name {d} --target-version OpenSearch_2.19",
            "# de Elasticsearch 7.4: passe por 7.10 → OpenSearch 1.3 → 2.x (um salto por vez); ou recrie e reindexe a partir de snapshot"]


@pb("OS-GRAVITON", "OS-GP2-TO-GP3", "OS-DEDICATED-MASTER-NONPROD", "OS-MULTIAZ-NONPROD", "OS-RIGHTSIZE")
def _os_cfg(r, ids, f):
    d = ids[0] if ids else "<dominio>"
    rule = f.get("rule_id")
    if rule == "OS-GP2-TO-GP3":
        return [f"aws opensearch update-domain-config --region {r} --domain-name {d} --ebs-options EBSEnabled=true,VolumeType=gp3,VolumeSize=<GiB>"]
    if rule == "OS-DEDICATED-MASTER-NONPROD":
        return [f"aws opensearch update-domain-config --region {r} --domain-name {d} --cluster-config DedicatedMasterEnabled=false"]
    if rule == "OS-MULTIAZ-NONPROD":
        return [f"aws opensearch update-domain-config --region {r} --domain-name {d} --cluster-config ZoneAwarenessEnabled=false,MultiAZWithStandbyEnabled=false,InstanceCount=1"]
    tgt = next((x.get("detail", "").split("→")[-1].strip() for x in f.get("resources", []) if "→" in x.get("detail", "")), "<tipo>.search")
    return [f"aws opensearch update-domain-config --region {r} --domain-name {d} --cluster-config InstanceType={tgt},InstanceCount=<n>   # blue/green automático"]


# ------------------------------------------------------------------ S3 / CloudFront / API GW / Lambda / logs
@pb("S3-NO-TIERING", "S3-VERSIONING-NO-EXPIRATION", "S3-NO-MPU-ABORT")
def _s3(r, ids, f):
    lc = ('{"Rules":[{"ID":"tiering","Status":"Enabled","Filter":{},"Transitions":[{"Days":0,"StorageClass":"INTELLIGENT_TIERING"}],'
          '"NoncurrentVersionExpiration":{"NoncurrentDays":30},"AbortIncompleteMultipartUpload":{"DaysAfterInitiation":7}},'
          '{"ID":"delete-markers","Status":"Enabled","Filter":{},"Expiration":{"ExpiredObjectDeleteMarker":true}}]}')
    return [f"# ATENÇÃO: put-bucket-lifecycle-configuration SUBSTITUI as regras existentes; junte com as atuais (get-bucket-lifecycle-configuration)\n"
            f"for b in {L(ids)}; do aws s3api put-bucket-lifecycle-configuration --bucket $b --lifecycle-configuration '{lc}'; done",
            "# Terraform: aws_s3_bucket_lifecycle_configuration com transition (INTELLIGENT_TIERING), noncurrent_version_expiration e abort_incomplete_multipart_upload"]


@pb("CF-NO-COMPRESSION", "CF-CACHING-DISABLED")
def _cf(r, ids, f):
    return [f"aws cloudfront get-distribution-config --id {ids[0] if ids else '<id>'} > dist.json   # anote o ETag",
            "# edite DistributionConfig.DefaultCacheBehavior: \"Compress\": true e CachePolicyId = 658327ea-f89d-4fab-a63d-7e88639e58f6 (Managed-CachingOptimized)",
            f"aws cloudfront update-distribution --id {ids[0] if ids else '<id>'} --if-match <ETag> --distribution-config file://dist-config.json"]


@pb("APIGW-CACHE-NONPROD")
def _apigw_cache(r, ids, f):
    a, s = ((ids[0] if ids else "api/stage").split("/") + [""])[:2]
    return [f"aws apigateway update-stage --region {r} --rest-api-id {a} --stage-name {s} --patch-operations op=replace,path=/cacheClusterEnabled,value=false"]


@pb("APIGW-FULL-REQUEST-LOGGING")
def _apigw_log(r, ids, f):
    a, s = ((ids[0] if ids else "api/stage").split("/") + [""])[:2]
    return [f"aws apigateway update-stage --region {r} --rest-api-id {a} --stage-name {s} --patch-operations op=replace,path=/*/*/logging/dataTrace,value=false op=replace,path=/*/*/logging/loglevel,value=ERROR"]


@pb("LAMBDA-ARM64")
def _lambda_arm(r, ids, f):
    return [f"# arquitetura muda junto com o pacote\naws lambda update-function-code --region {r} --function-name {ids[0] if ids else '<funcao>'} --architectures arm64 --zip-file fileb://pacote-arm64.zip",
            "# SAM/Serverless/Terraform: Architectures: [arm64] / architectures = [\"arm64\"]; recompile dependências nativas (numpy, cryptography, sharp) para aarch64"]


@pb("LAMBDA-DEPRECATED-RUNTIME", "LAMBDA-RUNTIME-ENDING")
def _lambda_rt(r, ids, f):
    return [f"for fn in {L(ids)}; do aws lambda get-function-configuration --region {r} --function-name $fn --query '[FunctionName,Runtime]' --output text; done",
            f"aws lambda update-function-configuration --region {r} --function-name <funcao> --runtime <runtime-alvo>   # depois de testar o código no runtime novo",
            "# em escala: AWS Transform custom (transformação de upgrade de runtime) ou o template IaC (Runtime: python3.13 / nodejs22.x)"]


@pb("LAMBDA-PROVISIONED-CONCURRENCY-NONPROD")
def _lambda_pc(r, ids, f):
    fn, q = ((ids[0] if ids else "funcao:alias").split(":") + [""])[:2]
    return [f"aws lambda delete-provisioned-concurrency-config --region {r} --function-name {fn} --qualifier {q}"]


@pb("LOGS-NO-RETENTION", "LOGS-LONG-RETENTION-NONPROD")
def _logs(r, ids, f):
    days = 14 if "DEV" in (f.get("env") or "") or "HML" in (f.get("env") or "") else 90
    return [f"for g in {L(ids, 40)}; do aws logs put-retention-policy --region {r} --log-group-name \"$g\" --retention-in-days {days}; done",
            "# padrão para novos grupos: Terraform aws_cloudwatch_log_group { retention_in_days = 30 } ou Lambda LoggingConfig + regra do AWS Config (cw-loggroup-retention-period-check)"]


@pb("LOGS-INGESTION-HIGH")
def _logs_ing(r, ids, f):
    return ["# maiores emissores\naws logs describe-log-groups --query 'reverse(sort_by(logGroups,&storedBytes))[:20].[logGroupName,storedBytes]'",
            "# grupos de consulta rara: aws logs create-log-group --log-group-name <novo> --log-group-class INFREQUENT_ACCESS (classe definida na criação)",
            "# reduza na origem: LOG_LEVEL=INFO/WARN em produção, filtre health checks no Fluent Bit (Grep/Exclude)"]


@pb("CW-ALARMS-INSUFFICIENT-DATA")
def _alarms(r, ids, f):
    return [f"aws cloudwatch delete-alarms --region {r} --alarm-names {L(ids, 100)}"]


@pb("KMS-DISABLED-KEYS")
def _kms(r, ids, f):
    return [f"for k in {L(ids)}; do aws kms schedule-key-deletion --region {r} --key-id $k --pending-window-in-days 30; done   # cancelável no período"]


@pb("SECRETS-UNUSED")
def _secrets(r, ids, f):
    return [f"for s in {L(ids)}; do aws secretsmanager delete-secret --region {r} --secret-id \"$s\" --recovery-window-in-days 30; done"]


@pb("DDB-IDLE-PROVISIONED", "DDB-LOW-UTILIZATION")
def _ddb(r, ids, f):
    return [f"for t in {L(ids)}; do aws dynamodb update-table --region {r} --table-name $t --billing-mode PAY_PER_REQUEST; done   # 1 troca de modo a cada 24 h",
            "# Terraform: billing_mode = \"PAY_PER_REQUEST\" (remova read_capacity/write_capacity)"]


@pb("DDB-STANDARD-IA")
def _ddb_ia(r, ids, f):
    return [f"aws dynamodb update-table --region {r} --table-name {ids[0] if ids else '<tabela>'} --table-class STANDARD_INFREQUENT_ACCESS"]


@pb("DDB-PITR-NONPROD")
def _ddb_pitr(r, ids, f):
    return [f"aws dynamodb update-continuous-backups --region {r} --table-name {ids[0] if ids else '<tabela>'} --point-in-time-recovery-specification PointInTimeRecoveryEnabled=false"]


@pb("EFS-NO-LIFECYCLE")
def _efs(r, ids, f):
    return [f"aws efs put-lifecycle-configuration --region {r} --file-system-id {ids[0] if ids else '<fs>'} --lifecycle-policies TransitionToIA=AFTER_30_DAYS TransitionToPrimaryStorageClass=AFTER_1_ACCESS"]


@pb("EFS-NO-MOUNT-TARGETS")
def _efs_del(r, ids, f):
    return [f"aws backup start-backup-job --region {r} --backup-vault-name Default --resource-arn <arn do {ids[0] if ids else 'fs'}> --iam-role-arn <role-backup>",
            f"aws efs delete-file-system --region {r} --file-system-id {ids[0] if ids else '<fs>'}"]


@pb("EFS-PROVISIONED-THROUGHPUT")
def _efs_tp(r, ids, f):
    return [f"aws efs update-file-system --region {r} --file-system-id {ids[0] if ids else '<fs>'} --throughput-mode elastic"]


@pb("R53-EMPTY-ZONE")
def _r53(r, ids, f):
    return [f"for z in {L(ids)}; do aws route53 delete-hosted-zone --id $z; done"]


@pb("R53-HEALTHCHECK-UNUSED")
def _r53hc(r, ids, f):
    return [f"for h in {L(ids)}; do aws route53 delete-health-check --health-check-id $h; done"]


@pb("ACM-EXPIRED-IN-USE", "ACM-EXPIRING-NO-RENEWAL")
def _acm(r, ids, f):
    return [f"aws acm request-certificate --region {r} --domain-name <dominio> --validation-method DNS --subject-alternative-names <sans>",
            "# crie o CNAME de validação no Route 53 e troque o certificado no listener HTTPS:",
            f"aws elbv2 modify-listener --region {r} --listener-arn <listener-443> --certificates CertificateArn=<novo-arn>",
            "# certificado importado de CA externa: renove na CA e reimporte com aws acm import-certificate --certificate-arn <arn-atual> (mantém o ARN)"]


@pb("ACM-EXPIRED", "ACM-UNUSED", "ACM-PENDING-FAILED")
def _acm_del(r, ids, f):
    return [f"for c in {L(ids)}; do aws acm delete-certificate --region {r} --certificate-arn arn:aws:acm:{r}:<conta>:certificate/$c; done"]


@pb("ACM-PCA-REVIEW")
def _pca(r, ids, f):
    return [f"aws acm-pca update-certificate-authority --region {r} --certificate-authority-arn <arn> --status DISABLED",
            f"aws acm-pca delete-certificate-authority --region {r} --certificate-authority-arn <arn> --permanent-deletion-time-in-days 7",
            "# se ainda emitir certificados: compartilhe uma CA central via AWS RAM ou recrie em modo SHORT_LIVED_CERTIFICATE (US$ 50/mês)"]


@pb("SQS-SHORT-POLLING")
def _sqs(r, ids, f):
    return [f"for q in {L(ids)}; do aws sqs set-queue-attributes --region {r} --queue-url $(aws sqs get-queue-url --region {r} --queue-name $q --query QueueUrl --output text) --attributes ReceiveMessageWaitTimeSeconds=20; done",
            "# no consumidor: ReceiveMessage com WaitTimeSeconds=20 e MaxNumberOfMessages=10"]


@pb("SQS-NO-DLQ")
def _sqs_dlq(r, ids, f):
    return ["aws sqs set-queue-attributes --queue-url <url> --attributes '{\"RedrivePolicy\":\"{\\\"deadLetterTargetArn\\\":\\\"<arn-dlq>\\\",\\\"maxReceiveCount\\\":\\\"5\\\"}\"}'"]


@pb("SG-UNUSED")
def _sg(r, ids, f):
    return [f"for g in {L(ids, 40)}; do aws ec2 delete-security-group --region {r} --group-id $g; done   # falha se ainda referenciado por outra regra (seguro)"]


@pb("WAF-ACL-UNASSOCIATED")
def _waf(r, ids, f):
    return [f"aws wafv2 delete-web-acl --region {r} --scope REGIONAL --name {ids[0] if ids else '<acl>'} --id <id> --lock-token <token>"]


@pb("GOV-NO-BUDGET")
def _budget(r, ids, f):
    return ["aws budgets create-budget --account-id <conta> --budget '{\"BudgetName\":\"mensal-conta\",\"BudgetLimit\":{\"Amount\":\"<valor>\",\"Unit\":\"USD\"},\"TimeUnit\":\"MONTHLY\",\"BudgetType\":\"COST\"}' "
            "--notifications-with-subscribers '[{\"Notification\":{\"NotificationType\":\"FORECASTED\",\"ComparisonOperator\":\"GREATER_THAN\",\"Threshold\":100},\"Subscribers\":[{\"SubscriptionType\":\"EMAIL\",\"Address\":\"<email-do-time>\"}]}]'",
            "# Terraform: aws_budgets_budget com notification em 80/100/120% (ACTUAL e FORECASTED)"]


@pb("GOV-NO-ANOMALY-MONITOR")
def _anom(r, ids, f):
    return ["aws ce create-anomaly-monitor --anomaly-monitor '{\"MonitorName\":\"servicos\",\"MonitorType\":\"DIMENSIONAL\",\"MonitorDimension\":\"SERVICE\"}'",
            "aws ce create-anomaly-subscription --anomaly-subscription '{\"SubscriptionName\":\"alerta-time\",\"MonitorArnList\":[\"<arn-monitor>\"],\"Subscribers\":[{\"Type\":\"SNS\",\"Address\":\"<arn-topico>\"}],\"Frequency\":\"IMMEDIATE\",\"ThresholdExpression\":{\"Dimensions\":{\"Key\":\"ANOMALY_TOTAL_IMPACT_ABSOLUTE\",\"Values\":[\"50\"],\"MatchOptions\":[\"GREATER_THAN_OR_EQUAL\"]}}}'"]


@pb("GOV-UNTAGGED-SPEND", "GOV-NO-COST-ALLOCATION-TAGS")
def _tags(r, ids, f):
    return ["# Terraform (provider AWS)\nprovider \"aws\" {\n  default_tags { tags = { CostCenter = var.cost_center, Produto = var.produto, Squad = var.squad, Ambiente = var.ambiente, ManagedBy = \"terraform\" } }\n}",
            "aws ce update-cost-allocation-tags-status --cost-allocation-tags-status TagKey=CostCenter,Status=Active TagKey=Produto,Status=Active   # na conta pagadora",
            "# recursos existentes sem tag: aws resourcegroupstaggingapi tag-resources --resource-arn-list <arns> --tags CostCenter=<cc>"]


@pb("COMPUTE-OPTIMIZER-NOT-ACTIVE")
def _co(r, ids, f):
    return ["aws compute-optimizer update-enrollment-status --status Active   # gratuito; recomendações em ~12 h",
            "aws cost-optimization-hub update-enrollment-status --status Active --include-member-accounts",
            "# memória nas recomendações de EC2: instale o CloudWatch Agent (métrica mem_used_percent)"]


@pb("CONFIG-CONTINUOUS-NONPROD")
def _config(r, ids, f):
    return [f"aws configservice put-configuration-recorder --region {r} --configuration-recorder '{{\"name\":\"default\",\"roleARN\":\"<role>\",\"recordingGroup\":{{\"allSupported\":true}},\"recordingMode\":{{\"recordingFrequency\":\"DAILY\"}}}}'"]


@pb("CLOUDTRAIL-DUPLICATE-MGMT")
def _ct(r, ids, f):
    return [f"aws cloudtrail delete-trail --region {r} --name <trail-local-duplicado>   # mantenha o trail organizacional"]


@pb("CLOUDTRAIL-S3-DATA-EVENTS-ALL")
def _ct_data(r, ids, f):
    return ["aws cloudtrail put-event-selectors --trail-name <trail> --advanced-event-selectors '[{\"Name\":\"S3 sensiveis\",\"FieldSelectors\":[{\"Field\":\"eventCategory\",\"Equals\":[\"Data\"]},{\"Field\":\"resources.type\",\"Equals\":[\"AWS::S3::Object\"]},{\"Field\":\"resources.ARN\",\"StartsWith\":[\"arn:aws:s3:::<bucket-sensivel>/\"]}]}]'"]


@pb("CODEPIPELINE-STALE")
def _cp(r, ids, f):
    return [f"for p in {L(ids)}; do aws codepipeline delete-pipeline --region {r} --name $p; done   # depois: bucket de artefatos, role e chave KMS do pipeline"]


@pb("REGION-UNEXPECTED-RESOURCES")
def _region(r, ids, f):
    return [f"aws resourcegroupstaggingapi get-resources --region {r} --query 'ResourceTagMappingList[].ResourceARN'",
            "# guardrail: SCP com Condition StringNotEquals aws:RequestedRegion [sa-east-1, us-east-1] (exceto serviços globais)"]


@pb("TOOLS-ACCOUNT-DECOMMISSION")
def _tools(r, ids, f):
    return ["# 1) quem ainda assume roles da conta Tools (rodar nas contas DEV/HML/PRD)\naws cloudtrail lookup-events --lookup-attributes AttributeKey=EventName,AttributeValue=AssumeRole --start-time $(date -d '-90 days' +%F) "
            "--query \"Events[?contains(CloudTrailEvent, '<id-conta-tools>')].[EventTime,Username]\"",
            "# 2) pipelines ainda ativos → migrar para a nova esteira\naws codepipeline list-pipeline-executions --pipeline-name <p> --max-items 1",
            "# 3) congelar: SCP deny-all (exceto leitura/billing) na conta Tools por 30 dias",
            "# 4) limpar: lifecycle de expiração nos buckets de artefatos, schedule-key-deletion nas chaves KMS, remover roles cross-account nas contas de destino",
            "# 5) fechar a conta: aws organizations close-account --account-id <id-conta-tools> (na conta de gerenciamento) ou Account → Close account"]


@pb("COMMIT-SP", "COMMIT-STEADY-EC2")
def _sp(r, ids, f):
    return ["# 1) ofertas disponíveis (Compute SP, 1 ano, sem upfront)\naws savingsplans describe-savings-plans-offerings --plan-types Compute --durations 31536000 --payment-options \"No Upfront\" --currencies USD --query 'searchResults[].offeringId'",
            "# 2) compra (valor por hora = compromisso recomendado; comece com 70-80% se houver migração Graviton/rightsizing em curso)\naws savingsplans create-savings-plan --savings-plan-offering-id <offering-id> --commitment <USD-por-hora>",
            "# 3) acompanhe: aws ce get-savings-plans-utilization e get-savings-plans-coverage (meta: utilização > 95%, cobertura 70-80%)"]


@pb("COMMIT-RI-RDS", "COMMIT-STEADY-RDS")
def _ri_rds(r, ids, f):
    return ["aws rds describe-reserved-db-instances-offerings --product-description postgresql --db-instance-class <classe> --duration 31536000 --offering-type \"No Upfront\" --multi-az --query 'ReservedDBInstancesOfferings[].ReservedDBInstancesOfferingId'",
            "aws rds purchase-reserved-db-instances-offering --reserved-db-instances-offering-id <offering-id> --db-instance-count <n> --reserved-db-instance-id <nome>",
            "# RIs de RDS são flexíveis de tamanho dentro da família (ex.: 1x r7g.2xlarge = 2x r7g.xlarge), não entre famílias: reserve depois da troca para Graviton"]


@pb("COMMIT-RI-ELASTICACHE", "COMMIT-RI-OPENSEARCH", "COMMIT-RI-REDSHIFT", "COMMIT-EXPIRING")
def _ri_other(r, ids, f):
    return ["# ElastiCache\naws elasticache describe-reserved-cache-nodes-offerings --cache-node-type <tipo> --duration 31536000 --offering-type \"No Upfront\"\n"
            "aws elasticache purchase-reserved-cache-nodes-offering --reserved-cache-nodes-offering-id <id> --cache-node-count <n>",
            "# OpenSearch\naws opensearch describe-reserved-instance-offerings\naws opensearch purchase-reserved-instance-offering --reserved-instance-offering-id <id> --reservation-name <nome> --instance-count <n>",
            "# Savings Plan vencendo: compre o novo com início agendado para o dia seguinte ao fim (create-savings-plan --purchase-time <data>)"]


# ------------------------------------------------------------------ demais regras (cobertura completa)
@pb("TG-ALL-UNHEALTHY")
def _tg_unhealthy(r, ids, f):
    return [f"# 1) confirmar que ninguém usa (sem tráfego e sem regra de listener ativa)\nfor tg in {L(ids)}; do aws elbv2 describe-target-health --region {r} --target-group-arn $tg --query 'TargetHealthDescriptions[].TargetHealth.State'; done",
            "# 2) remover listener rule/LB que aponta para o target group e depois o target group\naws elbv2 delete-target-group --region " + r + " --target-group-arn <arn>",
            "# Terraform: remova aws_lb_target_group/aws_lb_listener_rule do módulo; se o serviço deve existir, corrija o health check (path/porta/matcher)"]


@pb("SG-OPEN-WORLD")
def _sg_open(r, ids, f):
    return [f"# trocar acesso administrativo por Session Manager e remover a regra 0.0.0.0/0\naws ec2 revoke-security-group-ingress --region {r} --group-id <sg-id> --ip-permissions IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{{CidrIp=0.0.0.0/0}}]",
            "aws ssm start-session --target <instance-id>   # acesso sem porta aberta (requer SSM Agent + AmazonSSMManagedInstanceCore)",
            "# rode a skill aws-security-audit para a visão completa de exposição"]


@pb("LAMBDA-UNUSED")
def _lambda_unused(r, ids, f):
    return [f"# confirmar zero invocações em 90 dias\nfor fn in {L(ids)}; do aws cloudwatch get-metric-statistics --region {r} --namespace AWS/Lambda --metric-name Invocations --dimensions Name=FunctionName,Value=$fn --start-time $(date -d '-90 days' +%FT%T) --end-time $(date +%FT%T) --period 7776000 --statistics Sum; done",
            f"for fn in {L(ids)}; do aws lambda delete-function --region {r} --function-name $fn; done",
            "# remova também gatilhos (EventBridge rules, SQS event source mappings) e log groups /aws/lambda/<nome>"]


@pb("SQS-IDLE")
def _sqs_idle(r, ids, f):
    return [f"for q in {L(ids)}; do aws sqs get-queue-url --region {r} --queue-name $q; done",
            "aws sqs delete-queue --region " + r + " --queue-url <url>   # depois de confirmar que nenhum produtor/consumidor referencia a fila (busque o nome no IaC)"]


@pb("SNS-IDLE", "SNS-NO-SUBSCRIPTIONS", "SNS-PENDING-SUBSCRIPTIONS")
def _sns(r, ids, f):
    return [f"for t in {L(ids)}; do aws sns list-subscriptions-by-topic --region {r} --topic-arn $t; done",
            "aws sns delete-topic --region " + r + " --topic-arn <arn>   # tópicos sem assinantes/publicação; para assinaturas pendentes: aws sns unsubscribe --subscription-arn <arn>"]


@pb("S3-EMPTY-BUCKET")
def _s3_empty(r, ids, f):
    return [f"for b in {L(ids)}; do aws s3api list-object-versions --bucket $b --max-items 1; done   # confirmar vazio (inclui versões)",
            f"for b in {L(ids)}; do aws s3api delete-bucket --bucket $b; done"]


@pb("APIGW-IDLE", "APIGW-REST-TO-HTTP")
def _apigw(r, ids, f):
    if f.get("rule_id") == "APIGW-REST-TO-HTTP":
        return ["# HTTP API custa até ~70% menos que REST API quando não usa recursos exclusivos (usage plans/API keys, WAF direto, transformação VTL, cache)",
                "aws apigatewayv2 import-api --region " + r + " --body file://openapi.json   # exporte antes: aws apigateway get-export --rest-api-id <id> --stage-name <st> --export-type oas30 openapi.json",
                "# Terraform: aws_apigatewayv2_api (protocol_type = \"HTTP\") + aws_apigatewayv2_integration; troque o DNS/custom domain e remova a REST API depois"]
    return [f"for a in {L(ids)}; do aws apigateway delete-rest-api --region {r} --rest-api-id $a; done   # APIs sem chamadas em 30 dias"]


@pb("CF-DISABLED", "CF-IDLE", "CF-FLAT-RATE-EVAL")
def _cf(r, ids, f):
    if f.get("rule_id") == "CF-FLAT-RATE-EVAL":
        return ["# compare o gasto atual (requests + transferência + WAF) com os planos de preço fixo do CloudFront (Free/Pro/Business/Premium) no console: CloudFront → Pricing plans",
                "aws ce get-cost-and-usage --time-period Start=<ini>,End=<fim> --granularity MONTHLY --metrics UnblendedCost --filter '{\"Dimensions\":{\"Key\":\"SERVICE\",\"Values\":[\"Amazon CloudFront\"]}}'"]
    return ["aws cloudfront get-distribution-config --id <id> > dist.json   # guarde o ETag",
            "aws cloudfront delete-distribution --id <id> --if-match <etag>   # distribuição precisa estar Disabled; remova o alias DNS antes"]


@pb("DT-CROSS-AZ")
def _dt_az(r, ids, f):
    return ["# Kubernetes: preferir endpoints da mesma zona\nkubectl annotate service <svc> service.kubernetes.io/topology-mode=Auto",
            "# ALB/NLB: desligar cross-zone quando cada AZ tem capacidade própria\naws elbv2 modify-load-balancer-attributes --load-balancer-arn <arn> --attributes Key=load_balancing.cross_zone.enabled,Value=false",
            "# bancos/caches: leitura na réplica da mesma AZ; em DEV/HML concentre tudo em 1 AZ"]


@pb("DT-INTER-REGION")
def _dt_region(r, ids, f):
    return ["# localizar a origem: usage types <REG1>-<REG2>-AWS-Out-Bytes\naws ce get-cost-and-usage --time-period Start=<ini>,End=<fim> --granularity MONTHLY --metrics UnblendedCost UsageQuantity --group-by Type=DIMENSION,Key=USAGE_TYPE --filter '{\"Dimensions\":{\"Key\":\"USAGE_TYPE_GROUP\",\"Values\":[\"EC2: Data Transfer - Inter AZ\",\"EC2: Data Transfer - Region to Region (Out)\"]}}'",
            "# revisar replicação S3/DynamoDB global tables/AWS Backup copy e chamadas de serviço em outra região"]


@pb("DT-INTERNET-EGRESS")
def _dt_inet(r, ids, f):
    return ["# servir conteúdo público pelo CloudFront (transferência origem→CloudFront é gratuita; saída do CloudFront é mais barata)",
            "resource \"aws_cloudfront_distribution\" \"app\" {\n  origin { domain_name = aws_lb.app.dns_name  origin_id = \"alb\" }\n  default_cache_behavior { compress = true  viewer_protocol_policy = \"redirect-to-https\"  target_origin_id = \"alb\"  cache_policy_id = data.aws_cloudfront_cache_policy.optimized.id  allowed_methods = [\"GET\",\"HEAD\"]  cached_methods = [\"GET\",\"HEAD\"] }\n  # ...\n}"]


@pb("DT-PUBLIC-IPV4", "IPV4-PUBLIC-USAGE")
def _ipv4(r, ids, f):
    return [f"# IPs públicos cobrados (US$ 0,005/h cada): listar quem usa\naws ec2 describe-network-interfaces --region {r} --filters Name=association.public-ip,Values='*' --query 'NetworkInterfaces[].[Association.PublicIp,InterfaceType,Description,Attachment.InstanceId]' --output table",
            "# remover IP público de instâncias atrás de LB/NAT: subnet sem MapPublicIpOnLaunch e launch template com associate_public_ip_address = false",
            f"aws ec2 modify-subnet-attribute --region {r} --subnet-id <subnet> --no-map-public-ip-on-launch"]


@pb("ECS-EMPTY-CLUSTER", "ECS-SERVICE-DESIRED-ZERO")
def _ecs_empty(r, ids, f):
    if f.get("rule_id") == "ECS-SERVICE-DESIRED-ZERO":
        return [f"for s in {L(ids)}; do aws ecs delete-service --region {r} --cluster ${{s%%/*}} --service ${{s##*/}} --force; done   # serviços com desiredCount 0 há muito tempo (remova também target group e alarmes)"]
    return [f"for c in {L(ids)}; do aws ecs delete-cluster --region {r} --cluster $c; done   # sem serviços/tarefas; remova capacity providers/ASG associados antes"]


@pb("EKS-NO-COMPUTE")
def _eks_nocompute(r, ids, f):
    return [f"# control plane cobrado (US$ 73/mês) sem nodegroups/Fargate\naws eks delete-cluster --region {r} --name {ids[0] if ids else '<cluster>'}",
            "# Terraform: remova o módulo do cluster; confirme antes que não há addons/IRSA em uso por outra conta"]


@pb("CACHE-IDLE", "CO-IDLE")
def _cache_idle(r, ids, f):
    if f.get("rule_id") == "CO-IDLE":
        return ["# recurso ocioso segundo o Compute Optimizer: confirme as métricas e remova pela via do ambiente",
                "aws compute-optimizer get-idle-recommendations --query 'idleRecommendations[].[resourceArn,finding,savingsOpportunity.estimatedMonthlySavings.value]'"]
    return [f"# snapshot final e exclusão\nfor g in {L(ids)}; do aws elasticache delete-replication-group --region {r} --replication-group-id $g --final-snapshot-identifier $g-final; done"]


@pb("RDS-GP2-TO-GP3")
def _rds_gp3(r, ids, f):
    return [f"for db in {L(ids)}; do aws rds modify-db-instance --region {r} --db-instance-identifier $db --storage-type gp3 --apply-immediately; done   # sem downtime; acima de 400 GiB o gp3 já inclui 12.000 IOPS",
            "# Terraform: storage_type = \"gp3\" no aws_db_instance"]


@pb("ASG-SPOT-NONPROD")
def _asg_spot(r, ids, f):
    return ["resource \"aws_autoscaling_group\" \"app\" {\n  mixed_instances_policy {\n    instances_distribution {\n      on_demand_base_capacity                  = 0\n      on_demand_percentage_above_base_capacity = 0\n      spot_allocation_strategy                 = \"price-capacity-optimized\"\n    }\n    launch_template {\n      launch_template_specification { launch_template_id = aws_launch_template.app.id }\n      override { instance_type = \"m6i.large\" }\n      override { instance_type = \"m6a.large\" }\n      override { instance_type = \"m5.large\" }\n    }\n  }\n  capacity_rebalance = true\n}"]


@pb("MSK-NONPROD-SIZE")
def _msk(r, ids, f):
    return ["# não produção: brokers menores (kafka.t3.small/m7g.large) ou MSK Serverless\naws kafka update-broker-type --region " + r + " --cluster-arn <arn> --current-version <ver> --target-instance-type kafka.m7g.large",
            "# avalie MSK Serverless para tópicos de teste com baixo volume"]


@pb("SAGEMAKER-ENDPOINT-NONPROD")
def _sm_ep(r, ids, f):
    return [f"for e in {L(ids)}; do aws sagemaker delete-endpoint --region {r} --endpoint-name $e; done   # recrie pelo pipeline quando for testar (o endpoint-config fica)",
            "# alternativa: Serverless Inference ou auto scaling para 0 (inference components)"]


@pb("CODEBUILD-LARGE-COMPUTE")
def _cb(r, ids, f):
    return ["# reduzir compute type e usar ARM quando a imagem permitir\naws codebuild update-project --region " + r + " --name <proj> --environment type=ARM_CONTAINER,image=aws/codebuild/amazonlinux-aarch64-standard:3.0,computeType=BUILD_GENERAL1_SMALL",
            "# ative cache local/S3 para reduzir minutos de build"]


@pb("CW-DASHBOARDS", "EC2-DETAILED-MONITORING-NONPROD")
def _cw(r, ids, f):
    if f.get("rule_id") == "EC2-DETAILED-MONITORING-NONPROD":
        return [f"aws ec2 unmonitor-instances --region {r} --instance-ids {L(ids)}   # volta para métricas de 5 min (grátis)",
                "# Terraform: monitoring = false no aws_instance/launch template"]
    return [f"for d in {L(ids)}; do aws cloudwatch delete-dashboards --region {r} --dashboard-names $d; done   # acima de 3 dashboards, US$ 3/mês cada"]


@pb("VPN-ALL-TUNNELS-DOWN", "CLIENT-VPN-ASSOC-NONPROD")
def _vpn(r, ids, f):
    if f.get("rule_id") == "CLIENT-VPN-ASSOC-NONPROD":
        return ["# cada associação de subnet cobra por hora: desassocie fora do horário (EventBridge Scheduler + Lambda) ou mantenha 1 subnet\naws ec2 disassociate-client-vpn-target-network --region " + r + " --client-vpn-endpoint-id <cvpn> --association-id <assoc>"]
    return [f"for v in {L(ids)}; do aws ec2 delete-vpn-connection --region {r} --vpn-connection-id $v; done   # túneis DOWN há semanas; remova também o customer gateway sem uso"]


@pb("R53-DANGLING-ALIAS", "R53-RESOLVER-ENDPOINT-NONPROD")
def _r53(r, ids, f):
    if f.get("rule_id") == "R53-RESOLVER-ENDPOINT-NONPROD":
        return ["aws route53resolver list-resolver-endpoints --query 'ResolverEndpoints[].[Id,Direction,IpAddressCount]'",
                "aws route53resolver delete-resolver-endpoint --resolver-endpoint-id <id>   # cada IP do endpoint custa ~US$ 90/mês; compartilhe via RAM a partir de uma conta de rede"]
    return ["aws route53 change-resource-record-sets --hosted-zone-id <zone> --change-batch file://delete-alias.json   # alias para recurso inexistente: risco de subdomain takeover"]


@pb("SHIELD-ADVANCED-ACTIVE")
def _shield(r, ids, f):
    return ["aws shield describe-subscription --query 'Subscription.[StartTime,AutoRenew,TimeCommitmentInSeconds]'",
            "aws shield update-subscription --auto-renew DISABLED   # US$ 3.000/mês por organização: confirme se a proteção é necessária nesta conta"]


@pb("IAM-OLD-ACCESS-KEYS", "IAM-ROLES-UNUSED", "IAM-POLICIES-UNATTACHED", "ACCESS-ANALYZER-UNUSED-COST")
def _iam(r, ids, f):
    rule = f.get("rule_id")
    if rule == "IAM-OLD-ACCESS-KEYS":
        return ["aws iam update-access-key --user-name <user> --access-key-id <id> --status Inactive   # desative, aguarde 7 dias e exclua: aws iam delete-access-key"]
    if rule == "IAM-ROLES-UNUSED":
        return [f"for r in {L(ids)}; do aws iam get-role --role-name $r --query 'Role.RoleLastUsed'; done",
                "# remova pelo IaC; manualmente: detach-role-policy, delete-role-policy, remove-role-from-instance-profile e delete-role"]
    if rule == "ACCESS-ANALYZER-UNUSED-COST":
        return ["aws accessanalyzer list-analyzers --query 'analyzers[?type==`ACCOUNT_UNUSED_ACCESS`]'",
                "aws accessanalyzer delete-analyzer --analyzer-name <nome>   # unused access cobra por IAM role/usuário analisado; mantenha só na conta de segurança"]
    return [f"for p in {L(ids)}; do aws iam delete-policy --policy-arn $p; done   # policies gerenciadas sem anexos (exclua versões não default antes)"]


@pb("CLB-LEGACY")
def _clb(r, ids, f):
    return ["# migrar Classic Load Balancer para ALB/NLB (assistente de migração no console EC2 → Load Balancers)",
            "aws elbv2 create-load-balancer --region " + r + " --name <nome> --type application --subnets <s1> <s2> --security-groups <sg>",
            "# troque o DNS (CNAME/alias) e exclua o CLB: aws elb delete-load-balancer --load-balancer-name <nome>"]


@pb("COMMIT-SP-UNDERUTILIZED", "COMMIT-RI-UNDERUTILIZED")
def _commit_under(r, ids, f):
    return ["aws ce get-savings-plans-utilization-details --time-period Start=<ini>,End=<fim> --query 'SavingsPlansUtilizationDetails[].[SavingsPlanArn,Utilization.UtilizationPercentage,Utilization.UnusedCommitment]'",
            "# realoque carga para a família/região coberta (Compute SP cobre Fargate e Lambda) e não renove o excedente; RIs de EC2 padrão podem ser vendidas no RI Marketplace"]


@pb("CE-ANOMALY", "COST-MOM-SPIKE", "CE-EXTENDED-SUPPORT-CHARGES", "CE-NOT-AVAILABLE")
def _ce(r, ids, f):
    rule = f.get("rule_id")
    if rule == "CE-NOT-AVAILABLE":
        return ["# habilite o Cost Explorer (Billing → Cost Explorer) e conceda ce:Get* ao perfil de leitura (scripts/iam-policy-finops.json)"]
    return ["aws ce get-cost-and-usage --time-period Start=<ini>,End=<fim> --granularity DAILY --metrics UnblendedCost UsageQuantity --group-by Type=DIMENSION,Key=USAGE_TYPE --filter '{\"Dimensions\":{\"Key\":\"SERVICE\",\"Values\":[\"<servico>\"]}}'",
            "# identifique o recurso pelo usage type e trate pela oportunidade específica (upgrade de versão, retenção de logs, rightsizing)"]


@pb("CODECOMMIT-REPOS")
def _cc(r, ids, f):
    return ["# migrar repositórios para o Git da nova esteira e arquivar\ngit clone --mirror codecommit::" + r + "://<repo> && cd <repo>.git && git push --mirror <novo-remote>",
            "aws codecommit delete-repository --region " + r + " --repository-name <repo>"]


@pb("CO-EBS")
def _co_ebs(r, ids, f):
    return [f"for v in {L(ids)}; do aws ec2 modify-volume --region {r} --volume-id $v --volume-type gp3; done   # aplique o tipo/IOPS/throughput recomendados no detalhe do recurso; sem downtime",
            "# Terraform: type/iops/throughput no aws_ebs_volume ou no block_device_mappings do launch template"]


@pb("CO-LAMBDA")
def _co_lambda(r, ids, f):
    return [f"for fn in {L(ids)}; do aws lambda update-function-configuration --region {r} --function-name $fn --memory-size <MB-recomendado>; done",
            "# Terraform: memory_size = <MB> no aws_lambda_function (valide duração p95 depois)"]


@pb("CO-ECS")
def _co_ecs(r, ids, f):
    return ["# nova revisão da task definition com cpu/memory recomendados e atualização do serviço\naws ecs update-service --region " + r + " --cluster <cluster> --service <svc> --task-definition <familia>:<nova-revisao>",
            "# Terraform: cpu/memory no aws_ecs_task_definition"]


@pb("CO-ASG")
def _co_asg(r, ids, f):
    return ["# launch template com o tipo recomendado + instance refresh\naws ec2 create-launch-template-version --region " + r + " --launch-template-id <lt> --source-version '$Latest' --launch-template-data '{\"InstanceType\":\"<tipo>\"}'",
            "aws autoscaling start-instance-refresh --region " + r + " --auto-scaling-group-name <asg> --preferences MinHealthyPercentage=90"]


def _coh(r, ids, f):
    return ["aws cost-optimization-hub get-recommendation --recommendation-id <id>   # mostra a ação exata, o recurso e a economia",
            "# aplique pela via do ambiente (IaC/Pipeline, GMUD ou Manual) e marque o item como resolvido no relatório"]


for _k in ("COH-RIGHTSIZE", "COH-STOP", "COH-DELETE", "COH-UPGRADE", "COH-MIGRATETOGRAVITON", "COH-PURCHASESAVINGSPLANS", "COH-PURCHASERESERVEDINSTANCES", "COH-SCALEIN", "COH-REC"):
    PB[_k] = _coh


_get_exact = get


def get(rule, r, ids, f):  # noqa: F811 - aceita prefixos dinâmicos (COH-*, CO-*)
    if rule not in PB and rule.startswith("COH-"):
        return _coh(r, ids, f)
    return _get_exact(rule, r, ids, f)
