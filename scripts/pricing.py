#!/usr/bin/env python3
"""
pricing.py - Precos de REFERENCIA (USD, on-demand, Linux) para ESTIMAR economias.

Fonte da verdade, em ordem de preferencia (ver references/pricing-notes.md):
  1. custo real do Cost Explorer (por servico / usage type) coletado na execucao;
  2. estimativas do Compute Optimizer / Cost Optimization Hub / Trusted Advisor;
  3. esta tabela (ordem de grandeza, us-east-1 + fator regional).
Toda economia calculada aqui sai com pricing_source="referencia" e confianca no maximo MEDIUM.
Atualize os valores quando a AWS mudar precos (data da tabela em REF_DATE).
"""

REF_DATE = "2026-12"
HOURS = 730.0  # horas/mes usadas pela AWS nas calculadoras

# Fator regional aproximado vs us-east-1 para COMPUTE (EC2/RDS/ElastiCache/OpenSearch/Fargate)
REGION_FACTOR = {
    "us-east-1": 1.0, "us-east-2": 1.0, "us-west-2": 1.0, "us-west-1": 1.17,
    "ca-central-1": 1.10, "ca-west-1": 1.10, "mx-central-1": 1.08,
    "sa-east-1": 1.59,
    "eu-west-1": 1.11, "eu-west-2": 1.16, "eu-west-3": 1.16, "eu-central-1": 1.19,
    "eu-central-2": 1.30, "eu-north-1": 1.06, "eu-south-1": 1.17, "eu-south-2": 1.11,
    "ap-south-1": 1.05, "ap-south-2": 1.05, "ap-southeast-1": 1.24, "ap-southeast-2": 1.24,
    "ap-southeast-3": 1.24, "ap-southeast-4": 1.24, "ap-northeast-1": 1.29, "ap-northeast-2": 1.23,
    "ap-northeast-3": 1.29, "ap-east-1": 1.36, "me-south-1": 1.25, "me-central-1": 1.25,
    "af-south-1": 1.33, "il-central-1": 1.20,
}
DEFAULT_FACTOR = 1.20

# Fator para ARMAZENAMENTO / REDE em sa-east-1 (mais caro que compute)
STORAGE_FACTOR = {"sa-east-1": 1.90}
NETWORK_FACTOR = {"sa-east-1": 2.07}


def rf(region):
    return REGION_FACTOR.get(region or "us-east-1", DEFAULT_FACTOR)


def sf(region):
    return STORAGE_FACTOR.get(region, rf(region))


def nf(region):
    return NETWORK_FACTOR.get(region, rf(region))


# Fator de tamanho (normalizacao AWS: large = 4 unidades -> aqui large = 1.0)
SIZE_FACTOR = {
    "nano": 0.0625, "micro": 0.125, "small": 0.25, "medium": 0.5, "large": 1.0,
    "xlarge": 2.0, "2xlarge": 4.0, "3xlarge": 6.0, "4xlarge": 8.0, "6xlarge": 12.0,
    "8xlarge": 16.0, "9xlarge": 18.0, "10xlarge": 20.0, "12xlarge": 24.0, "16xlarge": 32.0,
    "18xlarge": 36.0, "24xlarge": 48.0, "32xlarge": 64.0, "48xlarge": 96.0, "metal": 48.0,
}

# Unidades normalizadas (NIH) - usadas no Extended Support do OpenSearch
NIH = {k: v * 4 for k, v in SIZE_FACTOR.items()}

# Preco/hora do tamanho "large" por familia, us-east-1, Linux on-demand
EC2_LARGE = {
    "t2": 0.0928, "t3": 0.0832, "t3a": 0.0752, "t4g": 0.0672,
    "m3": 0.133, "m4": 0.100, "m5": 0.096, "m5a": 0.086, "m5n": 0.119, "m6i": 0.096, "m6a": 0.0864,
    "m6in": 0.13923, "m7i": 0.1008, "m7a": 0.11592, "m6g": 0.077, "m7g": 0.0816, "m8g": 0.08976,
    "c3": 0.105, "c4": 0.100, "c5": 0.085, "c5a": 0.077, "c5n": 0.108, "c6i": 0.085, "c6a": 0.0765,
    "c7i": 0.08925, "c7a": 0.10264, "c6g": 0.068, "c7g": 0.0725, "c8g": 0.07976,
    "r3": 0.166, "r4": 0.133, "r5": 0.126, "r5a": 0.113, "r5n": 0.149, "r6i": 0.126, "r6a": 0.1134,
    "r7i": 0.1323, "r7a": 0.1521, "r6g": 0.1008, "r7g": 0.1071, "r8g": 0.11782,
    "i3": 0.156, "i4i": 0.172, "i4g": 0.1544, "z1d": 0.186, "x2gd": 0.167,
    "d2": 0.345, "d3": 0.2497, "g4dn": 0.263, "g5": 0.503, "g6": 0.402,
}

# Familias de geracao anterior (fallback quando describe_instance_types nao esta disponivel)
EC2_PREVIOUS_GEN = {"t1", "t2", "m1", "m2", "m3", "m4", "c1", "c3", "c4", "r3", "r4", "i2", "d2",
                    "g2", "g3", "p2", "x1", "x1e", "cc2", "cr1", "hs1"}

# Equivalente Graviton (ARM) mais proximo
GRAVITON_EQUIV = {
    "t2": "t4g", "t3": "t4g", "t3a": "t4g",
    "m4": "m7g", "m5": "m7g", "m5a": "m7g", "m5n": "m7g", "m6i": "m7g", "m6a": "m7g", "m7i": "m7g", "m7a": "m7g",
    "c4": "c7g", "c5": "c7g", "c5a": "c7g", "c5n": "c7g", "c6i": "c7g", "c6a": "c7g", "c7i": "c7g", "c7a": "c7g",
    "r4": "r7g", "r5": "r7g", "r5a": "r7g", "r5n": "r7g", "r6i": "r7g", "r6a": "r7g", "r7i": "r7g", "r7a": "r7g",
    "i3": "i4g",
}
CURRENT_GEN_EQUIV = {"t2": "t3", "m3": "m6i", "m4": "m6i", "c3": "c6i", "c4": "c6i", "r3": "r6i", "r4": "r6i",
                     "i2": "i4i", "d2": "d3", "g3": "g4dn", "g2": "g4dn"}

# RDS (MySQL/PostgreSQL single-AZ, us-east-1) - preco do "large"
RDS_LARGE = {
    "db.t2": 0.136, "db.t3": 0.136, "db.t4g": 0.129, "db.m3": 0.182, "db.m4": 0.175, "db.m5": 0.171,
    "db.m6i": 0.171, "db.m7i": 0.18, "db.m6g": 0.152, "db.m7g": 0.168, "db.m8g": 0.176,
    "db.r3": 0.24, "db.r4": 0.24, "db.r5": 0.25, "db.r6i": 0.25, "db.r7i": 0.263, "db.r6g": 0.225,
    "db.r7g": 0.239, "db.r8g": 0.251, "db.x2g": 0.334,
}
AURORA_FACTOR = 1.16          # Aurora custa ~16% a mais por instancia que RDS MySQL/PG
DOCDB_LARGE = {"db.t3": 0.156, "db.t4g": 0.150, "db.r4": 0.277, "db.r5": 0.277, "db.r6g": 0.249, "db.r8g": 0.262}
RDS_PREVIOUS_GEN = {"db.t2", "db.m1", "db.m2", "db.m3", "db.m4", "db.r3", "db.r4", "db.x1", "db.x1e"}
RDS_GRAVITON_EQUIV = {"db.t3": "db.t4g", "db.t2": "db.t4g", "db.m4": "db.m7g", "db.m5": "db.m7g", "db.m6i": "db.m7g",
                      "db.m7i": "db.m7g", "db.r4": "db.r7g", "db.r5": "db.r7g", "db.r6i": "db.r7g", "db.r7i": "db.r7g"}

# ElastiCache (Redis OSS/Memcached node-based, us-east-1) - preco do "large"
CACHE_LARGE = {
    "cache.t2": 0.136, "cache.t3": 0.136, "cache.t4g": 0.128, "cache.m3": 0.182, "cache.m4": 0.156,
    "cache.m5": 0.156, "cache.m6g": 0.149, "cache.m7g": 0.158, "cache.r3": 0.228, "cache.r4": 0.228,
    "cache.r5": 0.216, "cache.r6g": 0.206, "cache.r7g": 0.219,
}
VALKEY_DISCOUNT_NODE = 0.20        # Valkey node-based ~20% mais barato que Redis OSS
VALKEY_DISCOUNT_SERVERLESS = 0.33  # Valkey serverless ~33% mais barato
CACHE_GRAVITON_EQUIV = {"cache.t2": "cache.t4g", "cache.t3": "cache.t4g", "cache.m4": "cache.m7g", "cache.m5": "cache.m7g",
                        "cache.r4": "cache.r7g", "cache.r5": "cache.r7g"}

# OpenSearch (.search, us-east-1) - preco do "large"
OS_LARGE = {
    "t2": 0.146, "t3": 0.146, "m3": 0.182, "m4": 0.151, "m5": 0.142, "m6g": 0.128, "m7g": 0.136,
    "c4": 0.12, "c5": 0.125, "c6g": 0.113, "c7g": 0.12, "r3": 0.20, "r4": 0.20, "r5": 0.186,
    "r6g": 0.167, "r7g": 0.177, "i3": 0.249, "or1": 0.199, "or2": 0.209, "om2": 0.155,
}
OS_GRAVITON_EQUIV = {"m4": "m7g", "m5": "m7g", "c4": "c7g", "c5": "c7g", "r4": "r7g", "r5": "r7g", "t2": "t3", "m3": "m7g", "r3": "r7g"}
OS_EXTENDED_PER_NIH = 0.0065

# EBS (GB-mes) por regiao; outras regioes = us-east-1 * fator de armazenamento
EBS = {
    "us-east-1": {"gp2": 0.10, "gp3": 0.08, "io1": 0.125, "io2": 0.125, "st1": 0.045, "sc1": 0.015,
                  "standard": 0.05, "snapshot": 0.05, "snapshot_archive": 0.0125, "iops_io1": 0.065},
    "sa-east-1": {"gp2": 0.19, "gp3": 0.152, "io1": 0.238, "io2": 0.238, "st1": 0.086, "sc1": 0.029,
                  "standard": 0.095, "snapshot": 0.068, "snapshot_archive": 0.017, "iops_io1": 0.124},
}

UNIT = {
    "public_ipv4_hour": 0.005,
    "nat_hour": 0.045, "nat_gb": 0.045,
    "alb_hour": 0.0225, "nlb_hour": 0.0225, "clb_hour": 0.025, "gwlb_hour": 0.0125,
    "vpce_interface_az_hour": 0.01, "vpce_gb": 0.01,
    "tgw_attachment_hour": 0.05, "vpn_hour": 0.05, "client_vpn_assoc_hour": 0.10,
    "eks_standard_hour": 0.10, "eks_extended_hour": 0.60,
    "fargate_vcpu_hour": 0.04048, "fargate_gb_hour": 0.004445,
    "fargate_arm_vcpu_hour": 0.03238, "fargate_arm_gb_hour": 0.00356, "fargate_spot_discount": 0.70,
    "lambda_gb_s": 0.0000166667, "lambda_arm_gb_s": 0.0000133334, "lambda_pc_gb_s": 0.0000041667,
    "logs_storage_gb": 0.03, "logs_ingest_gb": 0.50,
    "cw_alarm": 0.10, "cw_dashboard": 3.0,
    "r53_zone": 0.50, "r53_health_check": 0.50, "r53_resolver_eni_hour": 0.125,
    "acm_pca_general": 400.0, "acm_pca_short_lived": 50.0,
    "kms_key": 1.0, "secret": 0.40,
    "s3_standard_gb": 0.023, "s3_ia_gb": 0.0125, "s3_glacier_ir_gb": 0.004,
    "efs_standard_gb": 0.30, "efs_ia_gb": 0.016,
    "ddb_wcu_hour": 0.00065, "ddb_rcu_hour": 0.00013, "ddb_storage_gb": 0.25, "ddb_ia_storage_gb": 0.10,
    "rds_snapshot_gb": 0.095, "rds_storage_gp2_gb": 0.115,
    "rds_extended_vcpu_hour_y12": 0.10, "rds_extended_vcpu_hour_y3": 0.20,
    "waf_acl": 5.0, "waf_rule": 1.0, "shield_advanced": 3000.0,
    "apigw_rest_per_million": 3.50, "apigw_http_per_million": 1.00,
    "ecr_storage_gb": 0.10,
    "codepipeline_v1_active": 1.0,
    "access_analyzer_unused_per_principal": 0.20,
    "cloudtrail_mgmt_copy_per_100k": 2.0,
}
APIGW_CACHE_HOUR = {"0.5": 0.02, "1.6": 0.038, "6.1": 0.20, "13.5": 0.25, "28.4": 0.50, "58.2": 1.00,
                    "118": 1.90, "237": 3.80}


def _split(itype):
    """'m5.2xlarge' -> ('m5', '2xlarge'); 'db.r6g.large' -> ('db.r6g', 'large')."""
    if not itype:
        return None, None
    parts = itype.split(".")
    if len(parts) >= 3:      # db.r6g.large, cache.m5.large, r6g.large.search
        if parts[-1] == "search":
            return parts[0], parts[1]
        return ".".join(parts[:2]), parts[2]
    if len(parts) == 2:
        return parts[0], parts[1]
    return None, None


def family(itype):
    return _split(itype)[0]


def size(itype):
    return _split(itype)[1]


def _price(table, itype, region, factor=1.0):
    fam, sz = _split(itype)
    if fam not in table or sz not in SIZE_FACTOR:
        return None
    return table[fam] * SIZE_FACTOR[sz] * factor * rf(region)


def ec2_hour(itype, region, platform=None):
    p = _price(EC2_LARGE, itype, region)
    if p is None:
        return None
    if platform and "windows" in str(platform).lower():
        p += 0.046 * SIZE_FACTOR.get(size(itype), 1.0) * rf(region)  # licenca Windows aprox.
    return p


def ec2_month(itype, region, platform=None):
    h = ec2_hour(itype, region, platform)
    return None if h is None else h * HOURS


def rds_month(itype, region, multi_az=False, engine=""):
    eng = (engine or "").lower()
    if "docdb" in eng:
        p = _price(DOCDB_LARGE, itype, region)
    else:
        p = _price(RDS_LARGE, itype, region)
        if p is not None and "aurora" in eng:
            p *= AURORA_FACTOR
        if p is not None and any(x in eng for x in ("oracle", "sqlserver")):
            p *= 1.9
    if p is None:
        return None
    return p * HOURS * (2 if multi_az else 1)


def cache_month(itype, region, nodes=1):
    p = _price(CACHE_LARGE, itype, region)
    return None if p is None else p * HOURS * max(1, nodes)


def os_month(itype, region, count=1):
    fam, sz = _split(itype)
    if fam not in OS_LARGE or sz not in SIZE_FACTOR:
        return None
    return OS_LARGE[fam] * SIZE_FACTOR[sz] * rf(region) * HOURS * max(1, count)


def os_nih(itype):
    return NIH.get(size(itype) or "", 4.0)


def ebs_gb(vtype, region):
    t = EBS.get(region)
    if t and vtype in t:
        return t[vtype]
    base = EBS["us-east-1"].get(vtype)
    return None if base is None else base * sf(region)


def ebs_month(vtype, size_gb, region, iops=0):
    p = ebs_gb(vtype, region)
    if p is None:
        return None
    total = p * (size_gb or 0)
    if vtype in ("io1", "io2") and iops:
        total += (ebs_gb("iops_io1", region) or 0.065) * iops
    return total


def snapshot_month(size_gb, region, archive=False):
    return (ebs_gb("snapshot_archive" if archive else "snapshot", region) or 0.05) * (size_gb or 0)


def unit(name, region=None, kind="compute"):
    v = UNIT[name]
    if region is None:
        return v
    if kind == "network":
        return v * nf(region)
    if kind == "storage":
        return v * sf(region)
    if kind == "global":
        return v
    return v * rf(region)


def monthly(hourly):
    return hourly * HOURS


def nat_month(region):
    return unit("nat_hour", region, "network") * HOURS


def lb_month(lb_type, region):
    key = {"application": "alb_hour", "network": "nlb_hour", "gateway": "gwlb_hour", "classic": "clb_hour"}.get(lb_type, "alb_hour")
    return unit(key, region) * HOURS


def fargate_month(vcpu, mem_gb, region, arm=False, tasks=1):
    if arm:
        h = vcpu * unit("fargate_arm_vcpu_hour", region) + mem_gb * unit("fargate_arm_gb_hour", region)
    else:
        h = vcpu * unit("fargate_vcpu_hour", region) + mem_gb * unit("fargate_gb_hour", region)
    return h * HOURS * max(0, tasks)


def lambda_month(gb_seconds, region, arm=False):
    return gb_seconds * unit("lambda_arm_gb_s" if arm else "lambda_gb_s", region)


# Agendamento: ligado 12h x 5 dias uteis = 60h de 168h -> economia ~64%
SCHEDULE_SAVINGS = 1 - (60.0 / 168.0)
SPOT_SAVINGS = 0.65            # media conservadora de desconto Spot
GRAVITON_EC2_SAVINGS = 0.20    # usado quando a familia de destino nao esta na tabela
