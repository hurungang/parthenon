# Evaluation environment (cheap)

One EC2 instance runs the whole stack. This is the "give a few users a place
to look at it" deployment, not production.

| | |
|---|---|
| Compute | 1 × `t4g.medium` (2 vCPU / 4 GB), 30 GB gp3 |
| Runtime | Docker Compose: Postgres, Redis, Keycloak, Control Center, Agent Runtime, Communication Hub, frontend nginx, Caddy |
| TLS | Caddy + Let's Encrypt, DNS in Route 53 |
| Fixed cost | **~$25/month** running; **~$3/month** stopped (EBS + public IPv4 only) |

Compare with the full stack in `../production/`: ~$100/month and far more moving
parts. That is why this exists.

## Why one box is acceptable here

The three-service segregation is an **architecture** rule, not a hosting rule.
This compose file keeps three separate containers and splits them across two
Docker networks:

- `data` — Postgres, Redis, Control Center, Communication Hub, setup
- `app` — everything

**Agent Runtime is only on `app`**, so it cannot resolve `postgres` or `redis`
even if a variable were misconfigured. Only Control Center receives
`POSTGRES_*`, exactly as in the production stack.

The one simplification: Postgres and Redis run as local containers instead of
RDS/ElastiCache. Fine for evaluation, not for real tenant data.

## Deploy

```bash
cp infra/aws/eval/params.env.example infra/aws/eval/params.env
# edit AWS_PROFILE, AWS_REGION, HOSTNAME, HOSTED_ZONE_ID
aws sso login --profile parthenon
./scripts/aws/eval.sh preflight
./scripts/aws/eval.sh deploy
```

`deploy` will:

1. generate an SSH key in `.state/` (once),
2. create the VPC, instance, Elastic IP and two A records (`HOSTNAME` and `auth.HOSTNAME`),
3. detect your public IP and allow SSH only from it,
4. sync the repo and build the images on the instance,
5. run migrations, Keycloak provisioning, DB seed and certificate bootstrap,
6. start everything and wait for `https://HOSTNAME/health`.

## Daily commands

```bash
./scripts/aws/eval.sh status
./scripts/aws/eval.sh logs control-center     # or agent-runtime, communication-hub, keycloak, caddy
./scripts/aws/eval.sh update                  # re-sync this working tree and rebuild
./scripts/aws/eval.sh stop                    # stop the instance (~$3/mo left)
./scripts/aws/eval.sh start
./scripts/aws/eval.sh ssh
./scripts/aws/eval.sh destroy                 # terminate everything
```

`update` is the loop you will use while iterating: it rsyncs uncommitted local
changes, so nothing has to be pushed to GitHub first.

## Signing in

Keycloak is provisioned on first deploy and published at `https://auth.HOSTNAME`.
The setup step creates:

- admin realm user `admin` (password in `.state/.env.eval` → `KEYCLOAK_ADMIN_PASSWORD`)
- Parthenon tenant user credentials via `INITIAL_ADMIN_PASSWORD`

If a login redirect is rejected, the UI client's allowed origin is missing —
re-run `./scripts/aws/eval.sh update` after checking `HOSTNAME` matches the URL
in the browser.

## Notes and limits

- **No autoscaling, no HA.** A reboot or OOM is user-visible. 2 GB swap is
  configured to survive image builds.
- **Builds happen on the instance.** First deploy takes ~10–20 minutes; later
  `update` runs are faster because layers are cached.
- **SSH is IP-pinned.** If your ISP changes your address, re-run
  `deploy` (or re-deploy with a wider `SSH_CIDR`).
- **The instance holds all state.** `destroy` deletes the database volume.
  Snapshot the EBS volume first if the data matters.
- **Caddy needs ports 80 and 443 reachable** and DNS already pointing at the
  Elastic IP; the A records are created by the stack, so certificate issuance
  works on first boot.
