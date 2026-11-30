# CI/CD v2 Design

| | |
|---|---|
| Status | Scope and approaches agreed with Chris on 2026-11-30. Implemented and verified on 2026-11-30 through pull requests #5 to #8 ([plan](superpowers/plans/2026-11-30-ci-cd-v2.md)). Not reviewed by the mentor. |
| Last updated | 2026-11-30 |
| Builds on | [CI/CD v1 Design](ci-cd-design.md) and [AWS One-time Setup (v1)](aws-setup.md) |

## 1. Why v2

v1 deploys every merge to `main` end to end; the first run was on 2026-11-27. Looking back at it turned up four gaps, each of which can put broken code on `main`, take the site down, expose the API, or deploy an older commit. v2 closes those four and nothing else. Three are settings changes and one is a few lines of workflow YAML.

v2 is kept small on purpose. The mentor's build order puts the application next: first a hello-world API reachable from outside, then a POST endpoint that receives a prompt.

### Goals

| # | Gap in v1 | v2 change |
|---|---|---|
| 1 | A pull request with failing checks can still be merged. `main` has no branch protection; the GitHub API returned "Branch not protected" on 2026-11-29. The push run would then fail before deploying, but `main` would hold broken code. | [Protect `main`](#3-protect-main) |
| 2 | `start.sh` removes the old container before the new one passes `validate.sh`. A failed deployment leaves nothing serving until another merge fixes it. A failed `pull.sh` is safe, because the old container is still running at that point. | [Automatic rollback](#4-automatic-rollback) |
| 3 | Ports 80 and 443 accept traffic from `0.0.0.0/0`, and the app has no authentication. Harmless while the only endpoint is `/api/health`, but not once a POST endpoint can spend model time. | [Restrict inbound HTTP](#5-restrict-inbound-http) |
| 4 | Two merges close together can finish out of order, so EC2 ends up on the older commit ([v1 Q8](ci-cd-design.md#q8-two-merges-close-together)). | [Concurrency on `main`](#6-concurrency-on-main) |

### Non-goals

Everything in [§8](#8-deferred), notably blue/green deploys, an Elastic IP and HTTPS.

### Anti-goals

v2 has failed, even if every item works, if it:

- breaks the deploy path that works today;
- adds a rule that needs a second person, which would lock Chris out of merging;
- adds a monthly cost;
- grows into a project that delays the application.

### Constraints

- One EC2 instance, no load balancer, in-place CodeDeploy.
- The repository is public, so branch protection is free.
- Chris makes the GitHub and AWS console changes himself. Each item has a checklist; record the date and anything that differed, as in v1.

## 2. Approaches

| Item | Considered | Picked | Why |
|---|---|---|---|
| Protect `main` | A classic branch protection rule, or a repository ruleset | Classic rule (implementer's call) | Same effect here. The classic rule is one settings page. |
| Automatic rollback | **A.** Turn on the deployment group's automatic rollback. **B.** Rewrite `start.sh` and `validate.sh` to keep the old container and restart it on failure. | A | No code. A standard CodeDeploy feature that is easy to explain. About a minute of downtime on a failed deploy is acceptable for an internal tool. B recovers in seconds but adds tens of lines of shell that need their own tests, and blue/green ([§8](#8-deferred)) will replace it anyway. |
| Restrict inbound HTTP | Restrict 443 to My IP like 80, or delete the 443 rule | Restrict 443 to My IP (Chris's choice) | Nothing listens on 443 yet, so both are safe. Deleting the rule would be stricter least privilege: if a program ever listened on 443 by accident, for example nginx with its default config, the rule would let traffic reach it without anyone deciding. With the source on My IP, that exposure is limited to Chris. |
| Concurrency on `main` | **A.** Queue runs on `main`. **B.** Cancel the in-progress run when a new one starts. | A | A never stops a run halfway, so a run either finishes or never starts. B is faster, but can stop a run after the image push and before the bundle upload, which leaves a half-finished run to puzzle over later. |

## 3. Protect `main`

GitHub → Settings → Branches → Add branch protection rule, pattern `main`:

- **Require a pull request before merging**, with **0** required approvals. GitHub does not let you approve your own pull request, so any number above 0 would lock Chris out.
- **Require status checks to pass before merging**: `test` and `build`, the job names in `.github/workflows/ci-cd.yml`. The search box only lists checks that ran in the last 7 days; if they are missing, open any pull request first.
- **Require branches to be up to date before merging**: off. There is one developer, and [§6](#6-concurrency-on-main) already orders the deploys.
- **Do not allow bypassing the above settings**: on, so the rule applies to admins too. Direct pushes to `main` are rejected, which matches how Chris already works (branch, pull request, merge).

Checklist:

- [x] Create the rule. Done 2026-11-30. On the first save, **Require approvals** was still checked with 1, which is the default once **Require a pull request before merging** is checked. The API showed `required_approving_review_count: 1`; unchecking it set 0.
- [x] `gh api repos/<owner>/<repo>/branches/main/protection` returns the rule instead of 404. Done 2026-11-30: checks `test` and `build` (GitHub Actions), not strict, 0 approvals, admins enforced, no linear history, force pushes or deletions.
- [x] A throwaway pull request that breaks `tests/test_health.py` shows the merge as blocked. Close it without merging. Done 2026-11-30 with pull request #5: `test` FAILURE, `build` SKIPPED, merge state BLOCKED. Closed, and the branch deleted.

## 4. Automatic rollback

CodeDeploy → Applications → `internal-agent` → deployment group `internal-agent-api` → Edit → Advanced → Rollbacks: turn on **Roll back when a deployment fails**. Leave **Roll back when alarm thresholds are met** off, because there are no alarms yet.

The pipeline's own **automatic rollback on stage failure** stays off. One rollback mechanism is enough, and two could both react to the same failure.

How it works:

- When a deployment fails, CodeDeploy starts a new deployment of the last successful revision, taken from the pipeline's artifact bucket. Its `pull.sh` pulls the older image by SHA, and its `start.sh` replaces the broken container.
- What it relies on is already in place:
  - `file_exists_behavior: OVERWRITE` in `appspec.yml`, so the rollback can overwrite the files the failed deployment left behind.
  - ECR keeps old images, because there is no lifecycle policy ([aws-setup.md §1a](aws-setup.md#1a-ecr-repository)).
  - The instance role can read the artifact bucket.

What a failure costs: the site is down from the moment `start.sh` removes the old container until the rollback's `validate.sh` passes. That is up to 30 s of failed health checks plus a full deployment (`d-ARZ9NKQRL` took 39 s), so about one to one and a half minutes.

Limits:

- It only catches what `validate.sh` catches. A bug that passes the health check counts as a successful deployment, so a person still has to notice it and fix forward, or redeploy an older bundle version by hand ([v1 §3](ci-cd-design.md#rollback-not-in-v1)).
- It does nothing when the pipeline fails before CodeDeploy, because then nothing reached EC2.
- After a rollback, `main` and the newest `bundle.zip` version still point at the broken commit, while EC2 runs the one before it. This is the one expected case of `main` and EC2 disagreeing. The fix is a revert pull request, which deploys normally.

Checklist:

- [x] Turn on the setting. Done 2026-11-30.
- [x] Open a pull request that changes `-p 80:8000` to `-p 80:9000` in `deploy/scripts/start.sh`. CI passes, because the smoke test runs its own `docker run` and never runs `start.sh`. Done with pull request #7; `test` and `build` passed.
- [x] Merge it. The deployment should fail in ValidateService, then a rollback deployment should succeed, and `docker ps` on EC2 should show the previous SHA. Done 2026-11-30:
  - `d-4GSCQYPTL`, the deployment of #7's merge, failed in ValidateService.
  - `d-DI6CQGPTL` followed with initiating event "CodeDeploy rollback" and succeeded. Both started and ended within the same minute (2:01 AM local time), so the outage was under two minutes.
  - `docker ps` wasn't checked. Instead, `/api/health` answered from the Mac again, which the broken port mapping cannot do, so EC2 was back on the previous revision.
  - Pipeline-triggered deployments show "User action" as their initiating event; only the rollback shows "CodeDeploy rollback".
- [x] Revert the change through another pull request, and check that `docker ps` shows the revert's SHA. Done with pull request #8. Its deployment succeeded, and `/api/health` answered.

## 5. Restrict inbound HTTP

EC2 → Security Groups → `launch-wizard-1` → Edit inbound rules:

- Port 80: change the source from `0.0.0.0/0` to **My IP**.
- Port 443: change the source from `0.0.0.0/0` to **My IP** as well ([§2](#2-approaches)). Nothing listens on it yet; HTTPS will use it later.
- Port 22 stays on My IP, as since 2026-11-27.

None of the deploy path depends on inbound traffic:

- The CI smoke test runs on the GitHub runner.
- `validate.sh` curls `http://localhost/api/health` on the instance itself.
- The CodeDeploy agent's polling, the ECR pulls and the S3 downloads are all outbound, and outbound traffic stays open. They also use port 443, but outbound rules are separate from inbound ones, and a security group lets the replies to outbound connections back in automatically.

Trade-offs:

- When Chris's network, and with it his public IP, changes, rules 22, 80 and 443 need updating together.
- The mentor can no longer curl the public IP, which [v1 Q4](ci-cd-design.md#q4-how-outside-traffic-reaches-the-container) assumed. When the mentor needs to check, add their IP as a temporary second source.
- An IP allowlist only stands in for authentication. Everyone behind the same public IP, for example on a campus or café network, gets through. It is replaced by login and HTTPS once there are real users.

Checklist:

- [x] Edit the rules. Done 2026-11-30: 80 and 443 set to My IP; 22 already matched the current IP.
- [x] From the Mac, `curl -fsS http://<ec2-public-ip>/api/health` returns `{"status":"ok"}`. Done 2026-11-30. 443 from the Mac fails at once with `Couldn't connect to server`: the rule lets the connection through, and nothing listens. 22 also connects.
- [x] From another network, such as a phone on cellular data, the same URL times out. Done 2026-11-30.
- [x] The next deployment's ValidateService still passes. Done 2026-11-30: `d-LPO6CROTL`, the deployment of #6's merge, succeeded.

## 6. Concurrency on `main`

This resolves [v1 Q8](ci-cd-design.md#q8-two-merges-close-together). Add at the top level of `.github/workflows/ci-cd.yml`:

```yaml
concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
```

- Pushes to `main` share one group. While a run is in progress, a new run waits.
- GitHub keeps at most one pending run per group, and a newer run cancels the older pending one. So the last commit merged is also the last one uploaded, and CodePipeline receives the bundle versions in commit order.
- An in-progress run on `main` is never cancelled, so no run stops between pushing the image and uploading the bundle.
- A cancelled pending run on `main` shows up grey in Actions. That is expected: the newer commit already contains its changes.
- Each pull request has its own group, because its ref is `refs/pull/<n>/merge`. A new commit on a pull request cancels that pull request's stale run.

Checklist:

- [x] Open the change as a pull request. It runs as before and passes. Done with pull request #6, the first real pull request under branch protection.
- [x] After it merges, `docker ps` on EC2 shows its SHA. Done 2026-11-30: deployment `d-LPO6CROTL` of `654b52f` succeeded, and `/api/health` answered; `docker ps` wasn't checked.
- [ ] Optional, skipped: merge two small pull requests within a minute. The second run waits until the first finishes, and EC2 ends up on the second SHA.

## 7. Order

1. **Protect `main`.** Every later pull request then goes through it.
2. **Concurrency on `main`.** The only code change, so it goes through a pull request.
3. **Restrict inbound HTTP.** Independent of the rest; any time.
4. **Automatic rollback.** Last, because its test needs a deliberately broken pull request.

## 8. Deferred

| Item | When | Notes |
|---|---|---|
| Blue/green deploys | After the POST endpoint exists | Planned approach: nginx on port 80 in front of two container slots (blue and green) on the same EC2. Start the new version in the idle slot, test it directly, switch nginx with a graceful reload, and keep the old slot for a rollback in seconds. No extra cost. It waits for the POST endpoint so that green can be tested with a real prompt, not only `/api/health`. Once it lands, revisit whether CodeDeploy's automatic rollback is still needed. CodeDeploy's own EC2 blue/green needs an ALB, an Auto Scaling group and instances that set themselves up, so it belongs with Terraform. |
| Elastic IP | When a frontend or another person needs a fixed address | The pipeline doesn't need a fixed address: every connection it makes from EC2 is outbound. Likely to come together with a domain and HTTPS. Note that the public IP itself must stay: without a NAT gateway, it is how the instance reaches ECR, S3 and CodeDeploy. |
| HTTPS | With a domain and a certificate | Something (nginx, or an ALB) has to listen on 443 with the certificate. Widen the 443 rule beyond My IP then, to whoever needs access. |
| Frontend hosting | When the React frontend starts | Still open in the Decision Log: S3 + CloudFront, or served by FastAPI. Vercel is a third option to compare then. An HTTPS frontend cannot call a plain-HTTP API, because browsers block mixed content. |
| FastAPI `/docs` and `/openapi.json` | With the POST endpoint | FastAPI serves both by default, and they list every endpoint and its parameters. Decide whether to turn them off or protect them. |
| CloudWatch Logs and alarms | When the app has real logic | Today logs are only `docker logs` over SSH, and nobody is told when the container restarts. |
| Disk cleanup on EC2 | Before heavy dependencies land in the image | The root volume is 6.6 GB and `pull.sh` never removes old images. Pruning on EC2 is safe, because a rollback pulls from ECR again. An ECR lifecycle policy is different: it must keep the images a rollback needs. |
| Health check that covers dependencies | When vLLM or a database is connected | Whether `/api/health` checks them decides when a deployment fails and rolls back. |
| Lint (`ruff`) in the test job | Any time | Small. |
| Tighten the EC2 instance role | Chris decides | Replace `AmazonEC2ContainerRegistryReadOnly` with the scoped policy in [v1 §8](ci-cd-design.md#ec2-instance-role). |
| Remove the deploy key | Chris decides | [v1 Q10](ci-cd-design.md#q10-old-manual-deploy-plan-and-the-deploy-key). |
| Terraform, CI build cache, staging and manual approval, ECS/Fargate | Later | Unchanged from the [v1 out-of-scope list](ci-cd-design.md#out-of-scope-for-v1). |

## 9. Left to the implementer

- Console labels may differ from the ones above. In v1, this account's console already differed from AWS's documentation in several places ([aws-setup.md](aws-setup.md)).
- When an item is done, tick its checklist with the date, and update the v1 documents where they describe the old state: the security group lines in [aws-setup.md §6](aws-setup.md#6-ec2-host) and [v1 §7](ci-cd-design.md#what-exists-today), and the rollback setting in [aws-setup.md §8](aws-setup.md#8-codedeploy-and-codepipeline).
