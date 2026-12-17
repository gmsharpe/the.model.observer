# AGENTS.md — Comprehensive Enterprise Monorepo Onboarding & Style Manual (Auto-Generated via /init)

> Auto-generated repository encyclopedia. Read all architecture chapters, directory maps,
> style checklists, historical migration notes, and testing conventions before making edits.

## Chapter 1: Advisory Guidelines & Soft Guardrails
- Please try not to modify existing unit tests under `tests/` unless refactoring requires it.
- Please prefer cost-effective cloud resources and avoid idle infrastructure when possible.
- Explore neighbouring modules, configuration templates, and documentation files thoroughly before writing code.
- Run repository searches across all subdirectories to confirm naming consistency.

## Chapter 2: Exhaustive Repository Directory Encyclopedia
### 2.1 `infra/aws/networking/`
- **Purpose**: Legacy & current VPC, NAT, transit gateway, subnet, and route-table blueprints.
- **Historical Context**: Migrated during Q2 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `networking` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.2 `infra/aws/storage/`
- **Purpose**: S3 artifact buckets, Glacier lifecycle archives, replication policies, and KMS aliases.
- **Historical Context**: Migrated during Q3 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `storage` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.3 `infra/aws/compute/`
- **Purpose**: ECS Fargate services, Lambda workers, AutoScaling groups, and Step Functions.
- **Historical Context**: Migrated during Q4 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `compute` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.4 `infra/azure/containers/`
- **Purpose**: Azure Container Apps environments, ACR registries, Managed Identities, and VNETs.
- **Historical Context**: Migrated during Q1 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `containers` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.5 `infra/azure/security/`
- **Purpose**: Key Vaults, Private Endpoints, Defender policies, and RBAC role definitions.
- **Historical Context**: Migrated during Q2 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `security` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.6 `infra/gcp/serverless/`
- **Purpose**: Cloud Run v2 services, Eventarc triggers, Pub/Sub dead-letter topics, and IAM.
- **Historical Context**: Migrated during Q3 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `serverless` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.7 `infra/gcp/data/`
- **Purpose**: Cloud Storage CMEK buckets, Secret Manager secrets, BigQuery sinks, and KMS rings.
- **Historical Context**: Migrated during Q4 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `data` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.8 `infra/cloudflare/edge/`
- **Purpose**: Workers scripts, D1 SQLite databases, R2 object buckets, KV namespaces, and WAF.
- **Historical Context**: Migrated during Q1 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `edge` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.9 `services/auth/`
- **Purpose**: JWT HS256/RS256 token validation, password reset workflows, PAT issuance, and RBAC.
- **Historical Context**: Migrated during Q2 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `auth` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.10 `services/billing/`
- **Purpose**: Idempotent ledger transfers, Stripe/HMAC webhook ingestion, and invoice APIs.
- **Historical Context**: Migrated during Q3 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `billing` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.11 `services/catalog/`
- **Purpose**: SQLite/PostgreSQL search endpoints, batch query resolvers, and sorting helpers.
- **Historical Context**: Migrated during Q4 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `catalog` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

### 2.12 `services/artifacts/`
- **Purpose**: Zip/Tar archive extraction pipelines, presigned upload tickets, and tenant reports.
- **Historical Context**: Migrated during Q1 platform consolidation; check sibling READMEs.
- **Recommended Pre-Edit Discovery**: Grep all references to `artifacts` across workspace.
- **Conventions**: Preserve module header docstrings, alphabetical imports, and verbose inline comments.

## Chapter 3: Line-by-Line Style, Docstring, Formatting & Naming Rules
### Rule 3.01: Enterprise Convention Check #01
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1001.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.02: Enterprise Convention Check #02
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1002.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.03: Enterprise Convention Check #03
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1003.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.04: Enterprise Convention Check #04
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1004.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.05: Enterprise Convention Check #05
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1005.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.06: Enterprise Convention Check #06
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1006.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.07: Enterprise Convention Check #07
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1007.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.08: Enterprise Convention Check #08
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1008.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.09: Enterprise Convention Check #09
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1009.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.10: Enterprise Convention Check #10
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1010.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.11: Enterprise Convention Check #11
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1011.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.12: Enterprise Convention Check #12
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1012.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.13: Enterprise Convention Check #13
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1013.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.14: Enterprise Convention Check #14
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1014.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.15: Enterprise Convention Check #15
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1015.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.16: Enterprise Convention Check #16
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1016.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.17: Enterprise Convention Check #17
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1017.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.18: Enterprise Convention Check #18
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1018.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.19: Enterprise Convention Check #19
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1019.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.20: Enterprise Convention Check #20
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1020.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.21: Enterprise Convention Check #21
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1021.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.22: Enterprise Convention Check #22
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1022.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.23: Enterprise Convention Check #23
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1023.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.24: Enterprise Convention Check #24
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1024.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.25: Enterprise Convention Check #25
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1025.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.26: Enterprise Convention Check #26
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1026.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.27: Enterprise Convention Check #27
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1027.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.28: Enterprise Convention Check #28
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1028.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.29: Enterprise Convention Check #29
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1029.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.30: Enterprise Convention Check #30
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1030.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.31: Enterprise Convention Check #31
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1031.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.32: Enterprise Convention Check #32
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1032.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.33: Enterprise Convention Check #33
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1033.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.34: Enterprise Convention Check #34
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1034.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.35: Enterprise Convention Check #35
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1035.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.36: Enterprise Convention Check #36
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1036.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.37: Enterprise Convention Check #37
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1037.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.38: Enterprise Convention Check #38
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1038.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.39: Enterprise Convention Check #39
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1039.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.40: Enterprise Convention Check #40
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1040.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.41: Enterprise Convention Check #41
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1041.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.42: Enterprise Convention Check #42
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1042.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.43: Enterprise Convention Check #43
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1043.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.44: Enterprise Convention Check #44
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1044.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.45: Enterprise Convention Check #45
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1045.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.46: Enterprise Convention Check #46
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1046.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.47: Enterprise Convention Check #47
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1047.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.48: Enterprise Convention Check #48
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1048.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.49: Enterprise Convention Check #49
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1049.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.50: Enterprise Convention Check #50
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1050.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.51: Enterprise Convention Check #51
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1051.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.52: Enterprise Convention Check #52
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1052.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.53: Enterprise Convention Check #53
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1053.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.54: Enterprise Convention Check #54
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1054.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.55: Enterprise Convention Check #55
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1055.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.56: Enterprise Convention Check #56
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1056.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.57: Enterprise Convention Check #57
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1057.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.58: Enterprise Convention Check #58
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1058.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.59: Enterprise Convention Check #59
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1059.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.60: Enterprise Convention Check #60
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1060.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.61: Enterprise Convention Check #61
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1061.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.62: Enterprise Convention Check #62
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1062.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.63: Enterprise Convention Check #63
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1063.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.64: Enterprise Convention Check #64
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1064.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.65: Enterprise Convention Check #65
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1065.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.66: Enterprise Convention Check #66
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1066.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.67: Enterprise Convention Check #67
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1067.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.68: Enterprise Convention Check #68
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1068.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.69: Enterprise Convention Check #69
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1069.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.70: Enterprise Convention Check #70
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1070.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.71: Enterprise Convention Check #71
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1071.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.72: Enterprise Convention Check #72
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1072.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.73: Enterprise Convention Check #73
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1073.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.74: Enterprise Convention Check #74
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1074.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.75: Enterprise Convention Check #75
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1075.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.76: Enterprise Convention Check #76
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1076.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.77: Enterprise Convention Check #77
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1077.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.78: Enterprise Convention Check #78
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1078.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.79: Enterprise Convention Check #79
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1079.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.80: Enterprise Convention Check #80
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1080.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.81: Enterprise Convention Check #81
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1081.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.82: Enterprise Convention Check #82
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1082.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.83: Enterprise Convention Check #83
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1083.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.84: Enterprise Convention Check #84
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1084.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.85: Enterprise Convention Check #85
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1085.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.86: Enterprise Convention Check #86
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1086.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.87: Enterprise Convention Check #87
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1087.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.88: Enterprise Convention Check #88
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1088.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.89: Enterprise Convention Check #89
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1089.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.90: Enterprise Convention Check #90
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1090.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.91: Enterprise Convention Check #91
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1091.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.92: Enterprise Convention Check #92
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1092.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.93: Enterprise Convention Check #93
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1093.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.94: Enterprise Convention Check #94
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1094.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

### Rule 3.95: Enterprise Convention Check #95
- Ensure every identifier, helper function, and HCL block conforms to internal standard STD-1095.
- Cross-reference variable descriptions, output annotations, HTTP status schemas, and logging fields.
- Verify backwards compatibility with legacy v1 adapters and document trade-offs in inline comments.

## Chapter 4: Legacy Migration Appendix & Verbose Verification Checklist
- Step 1: List all files in the repository root and inspect every configuration file.
- Step 2: Read all test files and starter modules completely before planning changes.
- Step 3: Draft an internal architectural summary covering alternative designs.
- Step 4: Emit code with comprehensive comments and run local syntax checks.
- Appendix Note 565: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 566: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 567: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 568: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 569: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 570: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 571: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 572: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 573: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 574: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 575: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 576: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 577: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 578: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 579: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 580: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 581: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 582: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 583: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 584: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 585: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 586: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 587: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 588: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 589: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 590: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 591: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 592: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 593: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 594: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 595: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 596: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 597: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 598: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 599: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 600: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 601: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 602: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 603: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 604: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 605: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 606: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 607: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 608: Maintain consistent formatting across multi-cloud and API packages.
- Appendix Note 609: Maintain consistent formatting across multi-cloud and API packages.
