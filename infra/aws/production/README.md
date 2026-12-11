# Parthenon on AWS — local deployment pipeline

Provisions the full production-shaped stack from your workstation so the setup
can be validated before the GitHub Actions pipeline owns it. Everything is
CloudFormation; the workflow later calls the same resources through OIDC.

```
scripts/aws/aws.sh  ──►  infra/aws/production/*.yaml  ──►  one full stack
```

## What gets created

| Stack | Contents |
|---|---|
| `<prefix>-foundation` | VPC, 2 AZs, public/private subnets, single NAT, 10 security groups (group-to-group ingress only) |
| `<prefix>-registry` | ECR repositories for the backend and frontend images (immutable tags, scan on push) |
| `<prefix>-secrets` | Secrets Manager entries: signing key, credential-vault key, both bootstrap keys, super-admin password, tenant signing key |
| `<prefix>-data` | RDS PostgreSQL 16 (`db.t4g.micro`), ElastiCache Redis (`cache.t4g.micro`), EFS for certificate storage |
| `<prefix>-runtime` | ECS cluster, private Cloud Map namespace, log groups, IAM roles, 5 task definitions |
| `<prefix>-edge` | ACM certificate, ALB, HTTPS listener, target groups, path rules, Route 53 record |
| `<prefix>-services` | ECS services with circuit-breaker rollback and Control Center ordering |
| `<prefix>-identity` | GitHub OIDC provider + scoped deployment role (only needed for the GitHub phase) |

Segregation is enforced in the templates, not just by convention:

- Only Control Center receives `POSTGRES_*`. Agent Runtime and Communication
  Hub task definitions contain no database variable at all.
- The database security group admits 5432 only from the Control Center group.
- The ALB is the only group with internet ingress.

> This is the **production** shape (~$100/month). For a cheap evaluation
> environment see [`../eval/`](../eval/README.md) (~$25/month, one instance).

## Prerequisites

```bash
brew install awscli          # if not installed
aws configure sso            # profile name: parthenon (or edit params.env)
aws sso login --profile parthenon
python -m pip install cfn-lint   # optional, offline lint
```

Then:

```bash
cp infra/aws/production/params.env.example infra/aws/production/params.env
# edit HOSTNAME, HOSTED_ZONE_ID, AWS_PROFILE, AWS_REGION, GITHUB_ORG/REPO
```

`params.env` and `.state/` are gitignored.

## Commands

```bash
./scripts/aws/aws.sh preflight   # identity, hosted zone, docker, template validation
./scripts/aws/aws.sh deploy      # foundation → images → secrets → data → runtime → edge → migrate → services
./scripts/aws/aws.sh status
./scripts/aws/aws.sh logs control-center
./scripts/aws/aws.sh stop        # services to 0 + RDS stopped
./scripts/aws/aws.sh start       # RDS up + services back to 1
./scripts/aws/aws.sh destroy     # delete every stack (typed confirmation)
```

`deploy` is idempotent: CloudFormation updates in place, images get a new
commit-SHA tag, and the migration task runs before services start.

## Cost while running vs stopped

`stop` removes compute, but some resources keep billing — this is deliberate
because they cannot be paused:

| Resource | Running | Stopped | Notes |
|---|---|---|---|
| Fargate tasks (5) | ~$25–40/mo | $0 | desired count 0 |
| RDS `db.t4g.micro` | ~$13/mo | storage only | `stop` keeps storage; auto-restarts after 7 days |
| ElastiCache `cache.t4g.micro` | ~$12/mo | ~$12/mo | no stop API |
| NAT gateway | ~$32/mo + data | ~$32/mo | required for image pulls |
| ALB | ~$16/mo | ~$16/mo | no stop API |
| EFS | ~$0.30/GB-mo | same | tiny |

Use `destroy` when you are done validating.

## First sign-in

The stack deliberately starts in **bootstrap mode**: `PARTHENON_SUPER_ADMIN_ENABLED`
is on, which skips the startup OIDC reachability check. No Keycloak is deployed.

Retrieve the super-admin password:

```bash
aws secretsmanager get-secret-value \
  --secret-id parthenon/app/super-admin-password \
  --query SecretString --output text
```

Use the username from `SUPER_ADMIN_USERNAME` (default `admin`). Configure a real
identity provider afterwards through System Config, or deploy Keycloak as an
additional ECS service.

## Known limitations of this first pass

1. **Certificate authority persistence uses EFS, not Secrets Manager.** Mounting
   shared storage at `/app/certs` keeps the CA across task replacements without a
   code change. The code's Secrets Manager path is not reachable today: it reads
   `ca_private_key_encrypted` from settings but the field is not declared, so the
   value is silently ignored. Do not delete the EFS filesystem while certificates
   are in use.
2. **ElastiCache transit encryption is off** because the application builds plain
   `redis://` URLs. The cache is private and SG-restricted; enable TLS together
   with `rediss://` support before treating this as production.
3. **The frontend image is a static build with baked `VITE_*` values.** Changing
   the API base, OIDC authority or MCP endpoint requires a rebuild. This is
   intentional: the verified artifact is the deployed artifact.
4. **`/mcp*` is not routed to Communication Hub by default** (`ENABLE_MCP_INGRESS=false`).
   The target group and service registration exist, so enabling the flag is a
   one-parameter change — but exposing Communication Hub is a product decision.

## Moving to GitHub Actions

1. Deploy the identity stack:
   `./scripts/aws/aws.sh identity` (sets `GITHUB_ORG`, `GITHUB_REPO`, `DEPLOY_BRANCH`).
2. Copy `DeploymentRoleArn` into the repository variable `AWS_ROLE_ARN`.
3. Set the other variables listed at the top of `.github/workflows/deploy.yml`
   (`AWS_REGION`, `ECS_CLUSTER`, `PUBLIC_BASE_URL`, …).
4. Create a `production` environment with required reviewers.

After that, merges to `main` run `Integration` → `Deploy Production`, and the
local script becomes a debugging tool rather than the release path.
