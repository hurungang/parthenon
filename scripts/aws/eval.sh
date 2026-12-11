#!/usr/bin/env bash
#
# Parthenon - cheap AWS evaluation environment.
#
# One EC2 instance runs the whole docker-compose stack behind Caddy TLS.
# No NAT, ALB, RDS, ECS or managed cache.
#
#   ./scripts/aws/eval.sh preflight
#   ./scripts/aws/eval.sh deploy
#   ./scripts/aws/eval.sh update
#   ./scripts/aws/eval.sh status
#   ./scripts/aws/eval.sh stop
#   ./scripts/aws/eval.sh start
#   ./scripts/aws/eval.sh logs control-center
#   ./scripts/aws/eval.sh ssh
#   ./scripts/aws/eval.sh destroy
#
# Configuration: infra/aws/eval/params.env (copy params.env.example).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
EVAL_DIR="${ROOT_DIR}/infra/aws/eval"
PARAMS_FILE="${EVAL_DIR}/params.env"
STATE_DIR="${EVAL_DIR}/.state"
ENV_FILE="${STATE_DIR}/.env.eval"

[ -f "$PARAMS_FILE" ] || {
  echo "Missing ${PARAMS_FILE}." >&2
  echo "Copy infra/aws/eval/params.env.example to params.env and edit it." >&2
  exit 1
}
set -a
# shellcheck source=/dev/null
. "$PARAMS_FILE"
set +a

export AWS_PROFILE AWS_REGION
export AWS_DEFAULT_REGION="${AWS_REGION}"

: "${PREFIX:?PREFIX required}"
: "${HOSTNAME:?HOSTNAME required}"
: "${HOSTED_ZONE_ID:?HOSTED_ZONE_ID required}"

STACK="${PREFIX}-eval"
SSH_KEY_PATH="${SSH_KEY_PATH:-${STATE_DIR}/id_ed25519}"
INSTANCE_TYPE="${INSTANCE_TYPE:-t4g.medium}"
VOLUME_SIZE_GB="${VOLUME_SIZE_GB:-30}"
REMOTE_DIR="/opt/parthenon"
COMPOSE="docker compose --env-file ${REMOTE_DIR}/.env.eval -f ${REMOTE_DIR}/docker-compose.eval.yml"

blue() { printf '\033[1;34m%s\033[0m\n' "$*"; }
green() { printf '\033[1;32m%s\033[0m\n' "$*"; }
yellow() { printf '\033[1;33m%s\033[0m\n' "$*"; }
red() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; }
die() { red "ERROR: $*"; exit 1; }

require_aws() { command -v aws >/dev/null 2>&1 || die "aws CLI not found (brew install awscli)"; }

rand() { openssl rand -hex "$1"; }

out() {
  aws cloudformation describe-stacks --stack-name "$1" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text
}

instance_id() { out "$STACK" InstanceId; }
public_ip() { out "$STACK" PublicIp; }
auth_hostname() { echo "auth.${HOSTNAME}"; }

ssh_opts() {
  echo "-i ${SSH_KEY_PATH} -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=10 -o LogLevel=ERROR"
}

remote() {
  # shellcheck disable=SC2046
  ssh $(ssh_opts) "ec2-user@$(public_ip)" "$@"
}

ensure_keypair() {
  if [ ! -f "$SSH_KEY_PATH" ]; then
    blue "Generating SSH key pair"
    mkdir -p "$STATE_DIR"
    chmod 700 "$STATE_DIR"
    ssh-keygen -t ed25519 -N "" -C "${PREFIX}-eval" -f "$SSH_KEY_PATH" >/dev/null
    chmod 600 "$SSH_KEY_PATH"
  fi
}

detect_cidr() {
  if [ -n "${SSH_CIDR:-}" ]; then echo "$SSH_CIDR"; return; fi
  local ip
  ip="$(curl -fsS --max-time 10 https://checkip.amazonaws.com | tr -d '[:space:]')" \
    || die "Could not detect your public IP; set SSH_CIDR in params.env"
  echo "${ip}/32"
}

wait_for_ssh() {
  local ip
  ip="$(public_ip)"
  blue "Waiting for SSH on ${ip}"
  for _ in $(seq 1 90); do
    # shellcheck disable=SC2046
    if ssh $(ssh_opts) -o BatchMode=yes "ec2-user@${ip}" "docker info >/dev/null 2>&1" >/dev/null 2>&1; then
      green "SSH and Docker ready."
      return 0
    fi
    sleep 5
  done
  die "SSH/Docker did not become ready on ${ip}"
}

ensure_env_file() {
  [ -f "$ENV_FILE" ] && return 0
  blue "Generating secrets in ${ENV_FILE}"
  mkdir -p "$STATE_DIR"
  cat > "$ENV_FILE" <<EOF
HOSTNAME=${HOSTNAME}
AUTH_HOSTNAME=auth.${HOSTNAME}
POSTGRES_USER=parthenon
POSTGRES_DB=parthenon
POSTGRES_PASSWORD=$(rand 16)
SECRET_KEY=$(rand 32)
CREDENTIAL_VAULT_KEY=$(rand 24)
AGENT_RUNTIME_BOOTSTRAP_KEY=$(rand 24)
COMM_HUB_BOOTSTRAP_KEY=$(rand 24)
KEYCLOAK_ADMIN=admin
KEYCLOAK_ADMIN_PASSWORD=$(rand 16)
INITIAL_ADMIN_PASSWORD=$(rand 12)
EOF
  chmod 600 "$ENV_FILE"
}

sync_repo() {
  blue "Syncing repository to ${REMOTE_DIR}"
  # shellcheck disable=SC2046
  rsync -az --delete \
    -e "ssh $(ssh_opts)" \
    --exclude '.git' \
    --exclude 'node_modules' \
    --exclude '.venv' \
    --exclude '.venv.*' \
    --exclude '__pycache__' \
    --exclude 'dist' \
    --exclude 'tmp' \
    --exclude 'backend/logs' \
    --exclude 'e2e/test-results' \
    --exclude 'e2e/playwright-report' \
    --exclude 'infra/aws/eval/.state' \
    --exclude 'infra/aws/production/.state' \
    --exclude '.env' \
    --exclude '.env.local' \
    --exclude '.DS_Store' \
    "${ROOT_DIR}/" "ec2-user@$(public_ip):${REMOTE_DIR}/"

  # shellcheck disable=SC2046
  scp $(ssh_opts) "$ENV_FILE" "ec2-user@$(public_ip):${REMOTE_DIR}/.env.eval"
  remote "chmod 600 ${REMOTE_DIR}/.env.eval"
}

bootstrap_remote() {
  blue "Pulling base images and starting Postgres, Redis and Keycloak"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} pull postgres redis keycloak nginx caddy || true"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} up -d postgres redis keycloak"

  blue "Building the backend image"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} build control-center"

  # The certs volume is root-owned when Docker creates it; the image runs as
  # uid 1000, so hand ownership over once before anything writes to it.
  remote "cd ${REMOTE_DIR} && ${COMPOSE} run --rm --no-deps --user root control-center sh -c 'mkdir -p /app/certs && chown -R 1000:1000 /app/certs'"

  # `run` (without --no-deps) waits for postgres, redis and keycloak health.
  blue "Applying database migrations"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} run --rm control-center python -m alembic upgrade head"

  blue "Bootstrapping identity, database seed and certificates"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} --profile setup run --rm setup"

  blue "Starting the application"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} up -d --build"
}

wait_for_health() {
  blue "Waiting for https://${HOSTNAME}/health"
  for _ in $(seq 1 60); do
    if curl -fsS --max-time 10 "https://${HOSTNAME}/health" >/dev/null 2>&1; then
      green "Application is healthy."
      return 0
    fi
    sleep 10
  done
  yellow "Health check did not pass yet. Caddy certificate issuance can take a minute;"
  yellow "check with: ./scripts/aws/eval.sh logs caddy"
  return 1
}

cmd_preflight() {
  require_aws
  blue "Identity"
  echo "  profile: ${AWS_PROFILE:-default}"
  echo "  arn:     $(aws sts get-caller-identity --query Arn --output text)"
  echo "  region:  ${AWS_REGION}"

  blue "Hosted zone"
  aws route53 get-hosted-zone --id "$HOSTED_ZONE_ID" \
    --query 'HostedZone.Name' --output text || die "Hosted zone not found"

  blue "SSH allow-list"
  echo "  $(detect_cidr) (set SSH_CIDR to override)"

  blue "Docker (optional, local only)"
  docker info >/dev/null 2>&1 && echo "  docker: ok" || yellow "  docker not running locally (not required for eval)"

  blue "Template"
  if [ -x "${ROOT_DIR}/.venv/bin/cfn-lint" ]; then
    "${ROOT_DIR}/.venv/bin/cfn-lint" "${EVAL_DIR}"/*.yaml && echo "  cfn-lint: clean"
  fi
  green "Preflight passed."
}

cmd_deploy() {
  require_aws
  ensure_keypair
  ensure_env_file
  local cidr
  cidr="$(detect_cidr)"

  blue "Deploying ${STACK}"
  aws cloudformation deploy \
    --stack-name "$STACK" \
    --template-file "${EVAL_DIR}/00-eval.yaml" \
    --capabilities CAPABILITY_NAMED_IAM \
    --no-fail-on-empty-changeset \
    --parameter-overrides \
      "Prefix=${PREFIX}" \
      "Hostname=${HOSTNAME}" \
      "HostedZoneId=${HOSTED_ZONE_ID}" \
      "KeyName=${PREFIX}-eval" \
      "SshPublicKey=$(cat "${SSH_KEY_PATH}.pub")" \
      "SshCidr=${cidr}" \
      "InstanceType=${INSTANCE_TYPE}" \
      "VolumeSizeGb=${VOLUME_SIZE_GB}"

  wait_for_ssh
  sync_repo
  bootstrap_remote
  wait_for_health || true
  cmd_status
  green "Evaluation environment: https://${HOSTNAME}"
}

cmd_update() {
  require_aws
  wait_for_ssh
  sync_repo
  blue "Building images"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} build"
  blue "Applying migrations"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} run --rm control-center python -m alembic upgrade head"
  blue "Restarting changed services"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} up -d"
  wait_for_health || true
}

cmd_start() {
  require_aws
  aws ec2 start-instances --instance-ids "$(instance_id)" >/dev/null
  blue "Waiting for instance"
  aws ec2 wait instance-running --instance-ids "$(instance_id)"
  wait_for_ssh
  remote "cd ${REMOTE_DIR} && ${COMPOSE} up -d" || true
  wait_for_health || true
  green "Started: https://${HOSTNAME}"
}

cmd_stop() {
  require_aws
  blue "Stopping instance (compute billing stops; EBS and the public IPv4 remain)"
  aws ec2 stop-instances --instance-ids "$(instance_id)" >/dev/null
  aws ec2 wait instance-stopped --instance-ids "$(instance_id)"
  green "Stopped."
}

cmd_status() {
  require_aws
  if ! aws cloudformation describe-stacks --stack-name "$STACK" >/dev/null 2>&1; then
    echo "Stack ${STACK} is not deployed."
    return 0
  fi
  local state
  state="$(aws ec2 describe-instances --instance-ids "$(instance_id)" \
    --query 'Reservations[0].Instances[0].State.Name' --output text)"
  echo "  stack:    $(aws cloudformation describe-stacks --stack-name "$STACK" --query 'Stacks[0].StackStatus' --output text)"
  echo "  instance: ${state}  ($(instance_id))"
  echo "  address:  https://${HOSTNAME}"
  echo "  auth:     https://$(auth_hostname)"
  if [ "$state" = "running" ]; then
    local code
    code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "https://${HOSTNAME}/health" || true)"
    echo "  health:   ${code}"
  fi
}

cmd_logs() {
  require_aws
  local svc="${1:-control-center}"
  remote "cd ${REMOTE_DIR} && ${COMPOSE} logs -f --tail=200 ${svc}"
}

cmd_ssh() {
  require_aws
  # shellcheck disable=SC2046
  exec ssh $(ssh_opts) "ec2-user@$(public_ip)"
}

cmd_destroy() {
  require_aws
  red "This terminates the instance and deletes the database volume."
  read -r -p "Type 'destroy' to continue: " answer
  [ "$answer" = "destroy" ] || die "Aborted."
  if aws cloudformation describe-stacks --stack-name "$STACK" >/dev/null 2>&1; then
    aws cloudformation delete-stack --stack-name "$STACK"
    blue "Waiting for deletion"
    aws cloudformation wait stack-delete-complete --stack-name "$STACK"
  fi
  green "Deleted. The local SSH key and .env.eval remain in ${STATE_DIR}."
}

usage() {
  cat <<EOF
Usage: $0 <command>

  preflight    Validate AWS identity, hosted zone and template
  deploy       Create the instance and bring the stack up
  update       Re-sync the repo, rebuild and restart services
  start        Start the instance and services
  stop         Stop the instance (saves compute cost)
  status       Show stack, instance and health
  logs [svc]   Tail service logs (control-center, agent-runtime, keycloak, caddy)
  ssh          Open a shell on the instance
  destroy      Delete the stack (prompts first)

Configuration: infra/aws/eval/params.env
EOF
}

main() {
  local cmd="${1:-}"
  shift || true
  case "$cmd" in
    preflight) cmd_preflight ;;
    deploy) cmd_deploy ;;
    update) cmd_update ;;
    start) cmd_start ;;
    stop) cmd_stop ;;
    status) cmd_status ;;
    logs) cmd_logs "$@" ;;
    ssh) cmd_ssh ;;
    destroy) cmd_destroy ;;
    *) usage; exit 1 ;;
  esac
}

main "$@"
