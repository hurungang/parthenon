#!/usr/bin/env bash
#
# Parthenon - local AWS deployment pipeline.
#
# Provisions the full stack with CloudFormation, builds and pushes the images,
# runs migrations, then starts the services. Use `stop` to cut the expensive
# runtime resources and `start` to bring them back.
#
#   ./scripts/aws/aws.sh preflight
#   ./scripts/aws/aws.sh deploy
#   ./scripts/aws/aws.sh status
#   ./scripts/aws/aws.sh stop
#   ./scripts/aws/aws.sh start
#   ./scripts/aws/aws.sh logs agent-runtime
#   ./scripts/aws/aws.sh destroy
#
# Configuration lives in infra/aws/production/params.env.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
INFRA_DIR="${ROOT_DIR}/infra/aws/production"
PARAMS_FILE="${INFRA_DIR}/params.env"

# shellcheck disable=SC1091
[ -f "$PARAMS_FILE" ] || {
  echo "Missing ${PARAMS_FILE}." >&2
  echo "Copy infra/aws/production/params.env.example to infra/aws/production/params.env and edit it." >&2
  exit 1
}
set -a
# shellcheck source=/dev/null
. "$PARAMS_FILE"
set +a

export AWS_PROFILE AWS_REGION
export AWS_DEFAULT_REGION="${AWS_REGION}"

: "${PREFIX:?PREFIX is required in params.env}"
: "${HOSTNAME:?HOSTNAME is required in params.env}"
: "${HOSTED_ZONE_ID:?HOSTED_ZONE_ID is required in params.env}"

STACK_FOUNDATION="${PREFIX}-foundation"
STACK_IDENTITY="${PREFIX}-identity"
STACK_REGISTRY="${PREFIX}-registry"
STACK_SECRETS="${PREFIX}-secrets"
STACK_DATA="${PREFIX}-data"
STACK_RUNTIME="${PREFIX}-runtime"
STACK_EDGE="${PREFIX}-edge"
STACK_SERVICES="${PREFIX}-services"

SERVICES=(control-center agent-runtime communication-hub frontend otel-collector)
LOG_GROUP_PREFIX="/ecs/${PREFIX}"

blue() { printf '\033[1;34m%s\033[0m\n' "$*"; }
green() { printf '\033[1;32m%s\033[0m\n' "$*"; }
yellow() { printf '\033[1;33m%s\033[0m\n' "$*"; }
red() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; }
die() { red "ERROR: $*"; exit 1; }

require_aws() {
  command -v aws >/dev/null 2>&1 || die "aws CLI not found. Install it with: brew install awscli"
}

account_id() { aws sts get-caller-identity --query Account --output text; }
caller_arn() { aws sts get-caller-identity --query Arn --output text; }

stack_exists() {
  aws cloudformation describe-stacks --stack-name "$1" >/dev/null 2>&1
}

out() {
  aws cloudformation describe-stacks --stack-name "$1" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text
}

deploy_stack() {
  local stack="$1" template="$2"
  shift 2
  local args=(
    cloudformation deploy
    --stack-name "$stack"
    --template-file "${INFRA_DIR}/${template}"
    --capabilities CAPABILITY_NAMED_IAM CAPABILITY_IAM
    --no-fail-on-empty-changeset
  )
  if [ "$#" -gt 0 ]; then
    args+=(--parameter-overrides "$@")
  fi
  blue "Deploying ${stack}"
  aws "${args[@]}"
}

wait_stack_deleted() {
  local stack="$1"
  stack_exists "$stack" || return 0
  blue "Waiting for ${stack} to delete"
  aws cloudformation wait stack-delete-complete --stack-name "$stack"
}

service_state() {
  aws ecs describe-services --cluster "$(out "$STACK_RUNTIME" ClusterName)" \
    --services "$1" \
    --query 'services[0].{desired:desiredCount,running:runningCount,status:status}' \
    --output text
}

task_definition_for() {
  aws ecs describe-services --cluster "$(out "$STACK_RUNTIME" ClusterName)" \
    --services "$1" --query 'services[0].taskDefinition' --output text
}

registry_uri() { echo "$(account_id).dkr.ecr.${AWS_REGION}.amazonaws.com"; }

current_tag() {
  if [ -n "${IMAGE_TAG:-}" ]; then
    echo "$IMAGE_TAG"
  elif git -C "$ROOT_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "sha-$(git -C "$ROOT_DIR" rev-parse --short=12 HEAD)"
  else
    echo "local-$(date +%Y%m%d%H%M%S)"
  fi
}

ecs_network_config() {
  local subnets sg
  subnets=("$(out "$STACK_FOUNDATION" PrivateSubnet1)" "$(out "$STACK_FOUNDATION" PrivateSubnet2)")
  sg="$(out "$STACK_FOUNDATION" ControlCenterSecurityGroup)"
  printf '{"awsvpcConfiguration":{"subnets":["%s","%s"],"securityGroups":["%s"],"assignPublicIp":"DISABLED"}}' \
    "${subnets[0]}" "${subnets[1]}" "$sg"
}

# ---------------------------------------------------------------------------

cmd_preflight() {
  require_aws
  blue "AWS identity"
  local arn
  arn="$(caller_arn)"
  echo "  profile: ${AWS_PROFILE:-default}"
  echo "  arn:     ${arn}"
  echo "  account: $(account_id)"
  echo "  region:  ${AWS_REGION}"
  case "$arn" in
    *":root") red "You are authenticated as the root user. Use an SSO/permission-set role." ;;
  esac

  blue "Hosted zone"
  aws route53 get-hosted-zone --id "$HOSTED_ZONE_ID" \
    --query 'HostedZone.{name:Name,id:Id}' --output text \
    || die "Hosted zone ${HOSTED_ZONE_ID} not found in this account"

  blue "Docker"
  docker info >/dev/null 2>&1 || die "Docker is not running"
  echo "  docker: $(docker version --format '{{.Server.Version}}' 2>/dev/null || echo ok)"

  blue "Template lint"
  if [ -x "${ROOT_DIR}/.venv/bin/cfn-lint" ]; then
    "${ROOT_DIR}/.venv/bin/cfn-lint" "${INFRA_DIR}"/*.yaml && echo "  cfn-lint: clean"
  else
    yellow "  cfn-lint not installed (optional): pip install cfn-lint"
  fi

  blue "Template validation (server-side)"
  for t in "${INFRA_DIR}"/*.yaml; do
    aws cloudformation validate-template --template-body "file://${t}" >/dev/null \
      || die "Template failed validation: ${t}"
  done
  echo "  all templates valid"
  green "Preflight passed."
}

cmd_build() {
  require_aws
  local tag registry backend frontend
  tag="$(current_tag)"
  registry="$(registry_uri)"
  backend="${registry}/${PREFIX}/backend"
  frontend="${registry}/${PREFIX}/frontend"

  blue "Logging in to ECR"
  aws ecr get-login-password --region "$AWS_REGION" \
    | docker login --username AWS --password-stdin "$registry" >/dev/null

  blue "Building backend (target=prod, tag=${tag})"
  docker build --target prod \
    --build-arg APP_MODULE=app.main:app \
    --build-arg APP_PORT=8000 \
    -t "${backend}:${tag}" "${ROOT_DIR}/backend"

  blue "Building frontend (target=prod, tag=${tag})"
  local mcp_endpoint=""
  if [ "${ENABLE_MCP_INGRESS:-false}" = "true" ]; then
    mcp_endpoint="https://${HOSTNAME}/mcp"
  fi
  docker build --target prod \
    --build-arg VITE_API_BASE_URL=/api/v1 \
    --build-arg VITE_WS_BASE_URL=/ws \
    --build-arg VITE_OIDC_AUTHORITY="https://${HOSTNAME}/realms/parthenon" \
    --build-arg VITE_OIDC_CLIENT_ID=parthenon-ui \
    --build-arg VITE_OTEL_SERVICE_NAME=parthenon-frontend \
    --build-arg VITE_MCP_ENDPOINT="${mcp_endpoint}" \
    -t "${frontend}:${tag}" "${ROOT_DIR}/frontend"

  blue "Pushing images"
  docker push "${backend}:${tag}"
  docker push "${frontend}:${tag}"

  mkdir -p "${INFRA_DIR}/.state"
  cat > "${INFRA_DIR}/.state/images.env" <<EOF
IMAGE_TAG=${tag}
BACKEND_IMAGE=${backend}:${tag}
FRONTEND_IMAGE=${frontend}:${tag}
EOF
  green "Images pushed with tag ${tag}"
}

cmd_deploy() {
  require_aws
  local account
  account="$(account_id)"

  blue "1/8 Foundation"
  deploy_stack "$STACK_FOUNDATION" 00-foundation.yaml \
    "Prefix=${PREFIX}" "VpcCidr=${VPC_CIDR:-10.42.0.0/16}"

  blue "2/8 Registry"
  deploy_stack "$STACK_REGISTRY" 20-registry.yaml "Prefix=${PREFIX}"

  blue "3/8 Images"
  cmd_build
  # shellcheck source=/dev/null
  . "${INFRA_DIR}/.state/images.env"

  blue "4/8 Secrets"
  deploy_stack "$STACK_SECRETS" 30-secrets.yaml \
    "Prefix=${PREFIX}" "SuperAdminUsername=${SUPER_ADMIN_USERNAME:-admin}"

  blue "5/8 Managed data"
  deploy_stack "$STACK_DATA" 40-data.yaml \
    "Prefix=${PREFIX}" \
    "PrivateSubnet1=$(out "$STACK_FOUNDATION" PrivateSubnet1)" \
    "PrivateSubnet2=$(out "$STACK_FOUNDATION" PrivateSubnet2)" \
    "DatabaseSecurityGroup=$(out "$STACK_FOUNDATION" DatabaseSecurityGroup)" \
    "CacheSecurityGroup=$(out "$STACK_FOUNDATION" CacheSecurityGroup)" \
    "EfsSecurityGroup=$(out "$STACK_FOUNDATION" EfsSecurityGroup)" \
    "DbInstanceClass=${DB_INSTANCE_CLASS:-db.t4g.micro}" \
    "CacheNodeType=${CACHE_NODE_TYPE:-cache.t4g.micro}"

  blue "6/8 Runtime task definitions"
  deploy_stack "$STACK_RUNTIME" 50-runtime.yaml \
    "Prefix=${PREFIX}" \
    "Environment=production" \
    "AppVersion=${IMAGE_TAG}" \
    "VpcId=$(out "$STACK_FOUNDATION" VpcId)" \
    "EfsFileSystemId=$(out "$STACK_DATA" EfsFileSystemId)" \
    "EfsAccessPointId=$(out "$STACK_DATA" EfsAccessPointId)" \
    "DbEndpoint=$(out "$STACK_DATA" DbEndpoint)" \
    "DbPort=$(out "$STACK_DATA" DbPort)" \
    "DbName=$(out "$STACK_DATA" DbName)" \
    "DbUser=$(out "$STACK_DATA" DbUser)" \
    "DbMasterSecretArn=$(out "$STACK_DATA" DbMasterSecretArn)" \
    "RedisEndpoint=$(out "$STACK_DATA" RedisEndpoint)" \
    "RedisPort=$(out "$STACK_DATA" RedisPort)" \
    "SecretKeyArn=$(out "$STACK_SECRETS" AppSecretKeyArn)" \
    "CredentialVaultKeyArn=$(out "$STACK_SECRETS" CredentialVaultKeyArn)" \
    "AgentRuntimeBootstrapKeyArn=$(out "$STACK_SECRETS" AgentRuntimeBootstrapKeyArn)" \
    "CommunicationHubBootstrapKeyArn=$(out "$STACK_SECRETS" CommunicationHubBootstrapKeyArn)" \
    "SuperAdminPasswordArn=$(out "$STACK_SECRETS" SuperAdminPasswordArn)" \
    "TenantSigningKeyArn=$(out "$STACK_SECRETS" TenantSigningKeyArn)" \
    "SuperAdminUsername=${SUPER_ADMIN_USERNAME:-admin}" \
    "BackendImage=${BACKEND_IMAGE}" \
    "FrontendImage=${FRONTEND_IMAGE}" \
    "Hostname=${HOSTNAME}"

  blue "7/8 Edge (ALB, TLS, DNS)"
  deploy_stack "$STACK_EDGE" 60-edge.yaml \
    "Prefix=${PREFIX}" \
    "VpcId=$(out "$STACK_FOUNDATION" VpcId)" \
    "PublicSubnet1=$(out "$STACK_FOUNDATION" PublicSubnet1)" \
    "PublicSubnet2=$(out "$STACK_FOUNDATION" PublicSubnet2)" \
    "AlbSecurityGroup=$(out "$STACK_FOUNDATION" AlbSecurityGroup)" \
    "Hostname=${HOSTNAME}" \
    "HostedZoneId=${HOSTED_ZONE_ID}" \
    "CreateCertificate=${CREATE_CERTIFICATE:-true}" \
    "EnableMcpIngress=${ENABLE_MCP_INGRESS:-false}"

  blue "8/8 Migrations, then services"
  cmd_migrate
  deploy_stack "$STACK_SERVICES" 70-services.yaml \
    "Prefix=${PREFIX}" \
    "ClusterName=$(out "$STACK_RUNTIME" ClusterName)" \
    "NamespaceId=$(out "$STACK_RUNTIME" NamespaceId)" \
    "PrivateSubnet1=$(out "$STACK_FOUNDATION" PrivateSubnet1)" \
    "PrivateSubnet2=$(out "$STACK_FOUNDATION" PrivateSubnet2)" \
    "ControlCenterSecurityGroup=$(out "$STACK_FOUNDATION" ControlCenterSecurityGroup)" \
    "AgentRuntimeSecurityGroup=$(out "$STACK_FOUNDATION" AgentRuntimeSecurityGroup)" \
    "CommunicationHubSecurityGroup=$(out "$STACK_FOUNDATION" CommunicationHubSecurityGroup)" \
    "FrontendSecurityGroup=$(out "$STACK_FOUNDATION" FrontendSecurityGroup)" \
    "OtelSecurityGroup=$(out "$STACK_FOUNDATION" OtelSecurityGroup)" \
    "ControlCenterTaskDefinitionArn=$(out "$STACK_RUNTIME" ControlCenterTaskDefinitionArn)" \
    "AgentRuntimeTaskDefinitionArn=$(out "$STACK_RUNTIME" AgentRuntimeTaskDefinitionArn)" \
    "CommunicationHubTaskDefinitionArn=$(out "$STACK_RUNTIME" CommunicationHubTaskDefinitionArn)" \
    "FrontendTaskDefinitionArn=$(out "$STACK_RUNTIME" FrontendTaskDefinitionArn)" \
    "OtelTaskDefinitionArn=$(out "$STACK_RUNTIME" OtelTaskDefinitionArn)" \
    "ControlCenterTargetGroupArn=$(out "$STACK_EDGE" ControlCenterTargetGroupArn)" \
    "FrontendTargetGroupArn=$(out "$STACK_EDGE" FrontendTargetGroupArn)" \
    "CommunicationHubTargetGroupArn=$(out "$STACK_EDGE" CommunicationHubTargetGroupArn)" \
    "DesiredCount=1"

  blue "Waiting for services to stabilise (this can take a few minutes)"
  for svc in "${SERVICES[@]}"; do
    aws ecs wait services-stable --cluster "$(out "$STACK_RUNTIME" ClusterName)" --services "$svc"
    echo "  ${svc}: stable"
  done

  if [ "${GITHUB_ORG:-your-org}" != "your-org" ]; then
    cmd_identity || yellow "Identity stack skipped/failed; not required for local validation."
  fi

  cmd_status
  green "Deployment complete: https://${HOSTNAME}"
}

cmd_identity() {
  require_aws
  local create="$CREATE_OIDC_PROVIDER" existing_args=()
  if [ "$create" = "auto" ]; then
    if aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text \
      | grep -q "oidc-provider/token.actions.githubusercontent.com"; then
      create="false"
      local arn
      arn="$(aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text)"
      existing_args=("ExistingOidcProviderArn=${arn}")
      yellow "GitHub OIDC provider already exists; reusing it."
    else
      create="true"
    fi
  fi
  local params=(
    "Prefix=${PREFIX}"
    "GitHubOrg=${GITHUB_ORG}"
    "GitHubRepo=${GITHUB_REPO}"
    "DeployBranch=${DEPLOY_BRANCH:-main}"
    "CreateOidcProvider=${create}"
  )
  if [ "${#existing_args[@]}" -gt 0 ]; then
    params+=("${existing_args[@]}")
  fi
  deploy_stack "$STACK_IDENTITY" 10-identity.yaml "${params[@]}"
  green "Deployment role: $(out "$STACK_IDENTITY" DeploymentRoleArn)"
}

cmd_migrate() {
  require_aws
  local cluster td task_arn result net_override
  cluster="$(out "$STACK_RUNTIME" ClusterName)"
  td="$(out "$STACK_RUNTIME" ControlCenterTaskDefinitionArn)"
  [ -n "$td" ] || die "Control Center task definition not found; deploy the runtime stack first."
  net_override="$(ecs_network_config)"

  blue "Running alembic upgrade head as a one-off task"
  task_arn="$(aws ecs run-task \
    --cluster "$cluster" \
    --task-definition "$td" \
    --launch-type FARGATE \
    --network-configuration "$net_override" \
    --overrides '{"containerOverrides":[{"name":"control-center","command":["sh","-c","python -m alembic upgrade head"]}]}' \
    --started-by "local-migrate" \
    --query 'tasks[0].taskArn' --output text)"

  [ -n "$task_arn" ] && [ "$task_arn" != "None" ] || die "run-task did not return a task ARN"
  echo "  task: ${task_arn}"
  aws ecs wait tasks-stopped --cluster "$cluster" --tasks "$task_arn"

  result="$(aws ecs describe-tasks --cluster "$cluster" --tasks "$task_arn")"
  echo "$result" | "${ROOT_DIR}/.venv/bin/python" -c '
import json, sys
t = json.load(sys.stdin)["tasks"][0]
print("  stopCode=%s reason=%s" % (t.get("stopCode"), t.get("stoppedReason")))
for c in t.get("containers", []):
    print("  container=%s exitCode=%s reason=%s" % (c.get("name"), c.get("exitCode"), c.get("reason")))
' || true

  if ! echo "$result" | "${ROOT_DIR}/.venv/bin/python" -c '
import json,sys
d=json.load(sys.stdin)
t=d["tasks"][0]
bad=[c for c in t.get("containers", []) if c.get("exitCode") != 0]
sys.exit(0 if t.get("stopCode")=="EssentialContainerExited" and not bad else 1)
'; then
    yellow "Migration task did not exit cleanly."
    read -r -p "Continue anyway? [y/N] " answer
    [[ "$answer" =~ ^[Yy]$ ]] || die "Aborted after migration failure."
  else
    green "Migrations applied."
  fi
}

cmd_start() {
  require_aws
  local cluster
  cluster="$(out "$STACK_RUNTIME" ClusterName)"

  blue "Starting RDS"
  aws rds start-db-instance --db-instance-identifier "${PREFIX}-postgres" >/dev/null 2>&1 || true
  aws rds wait db-instance-available --db-instance-identifier "${PREFIX}-postgres" \
    || yellow "RDS did not become available (it may already have been running)."

  blue "Scaling services back to 1"
  for svc in "${SERVICES[@]}"; do
    aws ecs update-service --cluster "$cluster" --service "$svc" --desired-count 1 >/dev/null
  done
  for svc in "${SERVICES[@]}"; do
    aws ecs wait services-stable --cluster "$cluster" --services "$svc"
    echo "  ${svc}: stable"
  done
  green "Started: https://${HOSTNAME}"
}

cmd_stop() {
  require_aws
  local cluster
  cluster="$(out "$STACK_RUNTIME" ClusterName)"

  blue "Scaling services to 0"
  for svc in "${SERVICES[@]}"; do
    aws ecs update-service --cluster "$cluster" --service "$svc" --desired-count 0 >/dev/null
    echo "  ${svc}: desired 0"
  done

  blue "Stopping RDS"
  aws rds stop-db-instance --db-instance-identifier "${PREFIX}-postgres" >/dev/null 2>&1 \
    && echo "  rds: stopping" \
    || yellow "  rds: could not stop (already stopped or not available)"

  yellow "Still billable while stopped: NAT gateway, ALB, ElastiCache node, EFS, RDS storage."
  yellow "Use './scripts/aws/aws.sh destroy' to remove everything."
}

cmd_status() {
  require_aws
  blue "Stacks"
  for stack in "$STACK_FOUNDATION" "$STACK_REGISTRY" "$STACK_SECRETS" "$STACK_DATA" \
               "$STACK_RUNTIME" "$STACK_EDGE" "$STACK_SERVICES" "$STACK_IDENTITY"; do
    if stack_exists "$stack"; then
      printf '  %-28s %s\n' "$stack" \
        "$(aws cloudformation describe-stacks --stack-name "$stack" --query 'Stacks[0].StackStatus' --output text)"
    else
      printf '  %-28s %s\n' "$stack" "(not deployed)"
    fi
  done

  if stack_exists "$STACK_RUNTIME"; then
    blue "Services"
    for svc in "${SERVICES[@]}"; do
      printf '  %-24s %s\n' "$svc" "$(service_state "$svc" 2>/dev/null || echo 'n/a')"
    done
    blue "Endpoints"
    echo "  app:    https://${HOSTNAME}"
    echo "  health: https://${HOSTNAME}/health"
    echo "  alb:    $(out "$STACK_EDGE" AlbDnsName 2>/dev/null || echo n/a)"
  fi

  blue "Database"
  aws rds describe-db-instances --db-instance-identifier "${PREFIX}-postgres" \
    --query 'DBInstances[0].{status:DBInstanceStatus,endpoint:Endpoint.Address,class:DBInstanceClass}' \
    --output text 2>/dev/null || echo "  (not deployed)"
}

cmd_logs() {
  require_aws
  local svc="${1:-control-center}"
  aws logs tail "${LOG_GROUP_PREFIX}/${svc}" --follow
}

cmd_destroy() {
  require_aws
  red "This deletes every ${PREFIX} stack, including the database."
  yellow "A final RDS snapshot is created by the stack's deletion policy."
  read -r -p "Type 'destroy' to continue: " answer
  [ "$answer" = "destroy" ] || die "Aborted."

  if stack_exists "$STACK_REGISTRY"; then
    blue "Emptying ECR repositories"
    for repo in "${PREFIX}/backend" "${PREFIX}/frontend"; do
      local ids
      ids="$(aws ecr list-images --repository-name "$repo" --query 'imageIds[*]' --output json 2>/dev/null || echo '[]')"
      if [ "$ids" != "[]" ]; then
        aws ecr batch-delete-image --repository-name "$repo" --image-ids "$ids" >/dev/null || true
      fi
    done
  fi

  for stack in "$STACK_SERVICES" "$STACK_EDGE" "$STACK_RUNTIME" "$STACK_DATA" \
               "$STACK_SECRETS" "$STACK_IDENTITY" "$STACK_REGISTRY" "$STACK_FOUNDATION"; do
    if stack_exists "$stack"; then
      blue "Deleting ${stack}"
      aws cloudformation delete-stack --stack-name "$stack"
      wait_stack_deleted "$stack"
    fi
  done
  green "All stacks deleted."
}

usage() {
  cat <<EOF
Usage: $0 <command>

  preflight     Validate AWS identity, hosted zone, docker and templates
  deploy        Provision everything and start the services
  build         Build and push the production images only
  migrate       Run alembic upgrade head as a one-off ECS task
  start         Start RDS and scale the services to 1
  stop          Scale the services to 0 and stop RDS
  status        Show stack, service and database status
  logs [svc]    Tail CloudWatch logs (control-center, agent-runtime, ...)
  identity      Deploy the GitHub OIDC identity stack
  destroy       Delete every stack (prompts first)

Configuration: infra/aws/production/params.env
EOF
}

main() {
  local cmd="${1:-}"
  shift || true
  case "$cmd" in
    preflight) cmd_preflight ;;
    deploy) cmd_deploy ;;
    build) cmd_build ;;
    migrate) cmd_migrate ;;
    start) cmd_start ;;
    stop) cmd_stop ;;
    status) cmd_status ;;
    logs) cmd_logs "$@" ;;
    identity) cmd_identity ;;
    destroy) cmd_destroy ;;
    *) usage; exit 1 ;;
  esac
}

main "$@"
