# EFREI Photo Lab — V3 (AWS)

Group **b01**. V3 adds GenAI image analysis to the Photo Lab and delivers it
through GitHub Actions with OIDC and CloudFormation. It creates a **separate**
Lambda (`efrei-photo-v3-b01`) and reuses the existing V1/V2 storage; V1 and V2
keep working unchanged.

Repository: https://github.com/naakir/efrei-photo-b01

## Architecture

```text
Browser ──HTTPS──> Lambda Function URL (public, app token required)
                     └─ efrei-photo-v3-b01 (container image, APP_VERSION=v3)
                          ├─ S3  efrei-photo-b01-demo   originals/ + processed/
                          ├─ DynamoDB efrei-photo-b01-demo   photo metadata
                          └─ Bedrock Runtime Converse
                               eu.anthropic.claude-haiku-4-5-20251001-v1:0
```

- Upload creates the original, a PNG thumbnail (grayscale optional) and a
  metadata record. Upload never calls GenAI.
- **Analyse with GenAI** (`POST /photos/{id}/analyse`) sends the *stored
  thumbnail* to the vision model from the backend, using the dedicated V3
  runtime role (`efrei-photo-v3-runtime-b01`). The browser receives no cloud
  credential. The response is saved on the record as `analysis` +
  `analysis_model`; a repeat click returns the saved result.
- If the provider fails, the route returns a controlled `502` and the photo
  and thumbnail remain stored and usable.
- The Function URL is public by design; photo operations require the
  `X-Lab-Token` header. `/` and `/health` are public.

## Layout

```text
app/                     FastAPI application (from V2, version v3)
  app.py                 routes: /, /health, /upload, /photos/{id},
                         /photos/{id}/thumbnail, /photos/{id}/analyse
  genai.py               Bedrock Converse adapter: analyse_image(bytes) -> str
  imaging.py, stores.py  thumbnailing + memory/AWS/Azure storage adapters
  index.html             UI; GenAI button shown only when genai_enabled
  lambda_handler.py      Mangum handler for Lambda
  Dockerfile.aws         Lambda Python 3.12 image (APP_VERSION=v3, GenAI on)
  tests/test_app.py      contract + GenAI tests (fake provider, memory store)
  samples/               synthetic test picture
infra/aws-v3.yaml        CloudFormation: V3 Lambda + Function URL + permissions
tools/deploy_aws.py      create/update the stack, print outputs
tools/smoke.py           health + upload + metadata + thumbnail (no GenAI call)
bootstrap/aws-ci-policy.json  scoped IAM policy for the GitHub pipeline role
.github/workflows/aws.yml     test job (PR + push), deploy job (main only)
```

Only the AWS workflow is active. `.github/` sits at the repository root so
GitHub Actions detects it.

## Local tests

```bash
cd app
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q        # 14 tests, memory backend, fake GenAI provider
```

Tests prove: upload does not call GenAI; analysis requires the lab token and
an existing unexpired photo; a successful response is persisted and shown on
metadata read; a repeat analysis reuses the saved result; provider failure
returns a controlled error and leaves the thumbnail usable. They do not prove
cloud IAM, real model access or deployment — those are acceptance checks.

Local run (memory backend, GenAI off by default):

```bash
cd app
PHOTO_BACKEND=memory LAB_ACCESS_TOKEN='choose-a-local-token-of-24-plus-chars' \
  uvicorn app:app --port 8000
```

## Configuration

Application environment (set by CloudFormation on the Lambda):

| Variable | Value |
| --- | --- |
| `PHOTO_BACKEND` | `aws` |
| `PHOTO_BUCKET` | `efrei-photo-b01-demo` (existing) |
| `PHOTO_TABLE` | `efrei-photo-b01-demo` (existing) |
| `APP_VERSION` | `v3` |
| `GENAI_ENABLED` | `true` deployed, `false` by default locally |
| `BEDROCK_MODEL_ID` | `eu.anthropic.claude-haiku-4-5-20251001-v1:0` |
| `LAB_ACCESS_TOKEN` | NoEcho stack parameter, from the GitHub secret |

GitHub environment **`lab-aws`** (deployment restricted to `main`):

| Kind | Name | Value |
| --- | --- | --- |
| Variable | `AWS_ROLE_ARN` | pipeline role ARN (`efrei-photo-ci-b01`) |
| Variable | `AWS_REGION` | `eu-north-1` |
| Variable | `ECR_REPOSITORY` | `photolab-b01` |
| Variable | `GROUP_ID` | `b01` |
| Variable | `STACK_NAME` | `photolab-v3-b01` |
| Variable | `PHOTO_BUCKET` | `efrei-photo-b01-demo` |
| Variable | `PHOTO_TABLE` | `efrei-photo-b01-demo` |
| Variable | `RUNTIME_ROLE_ARN` | `efrei-photo-v3-runtime-b01` role ARN |
| Variable | `BEDROCK_MODEL_ID` | `eu.anthropic.claude-haiku-4-5-20251001-v1:0` |
| Secret | `LAB_ACCESS_TOKEN` | application token (≥ 24 characters) |

No AWS access key is stored in GitHub. ARNs and the token live only in the
GitHub environment, never in this repository.

## Pipeline (`.github/workflows/aws.yml`)

1. **Test job** — every pull request and push: Python 3.12, install
   `app/requirements-dev.txt`, run `pytest`. No cloud login.
2. **Deploy job** — `needs: test`, only on push to `main` or manual dispatch
   (never on PRs), protected `lab-aws` environment, `id-token: write` granted
   to this job only.
3. OIDC: `configure-aws-credentials` assumes `vars.AWS_ROLE_ARN`; the IAM
   trust subject is restricted to
   `repo:naakir/efrei-photo-b01:environment:lab-aws`.
4. Build a single Linux AMD64 image (provenance disabled), tag it with the
   Git SHA, push to ECR `photolab-b01`, resolve its digest.
5. `tools/deploy_aws.py` creates/updates stack `photolab-v3-b01` with the
   image **by digest** and waits for completion. First run creates the V3
   function; later runs update the same function.
6. `tools/smoke.py` proves a real write/read: `/health` (v3, GenAI enabled),
   synthetic upload, metadata read, thumbnail retrieval. It does not call
   the paid model automatically.

The CloudFormation template creates only the V3 Lambda, its Function URL and
the two invocation permissions. It references the existing bucket/table and
the prepared runtime role, so deleting the stack removes the V3 compute
without deleting photo data. Reserved concurrency is an opt-in parameter
(default: none) because this account cannot reserve executions without
dropping unreserved capacity below its minimum.

## Bootstrap (one-time, IAM console)

1. IAM → Identity providers → add/reuse the GitHub OIDC provider
   (`https://token.actions.githubusercontent.com`, audience
   `sts.amazonaws.com`).
2. Create role `efrei-photo-ci-b01` (Web identity) with the trust subject
   above.
3. Attach `bootstrap/aws-ci-policy.json` after replacing every
   `YOUR_ACCOUNT` placeholder: ECR publishing to `photolab-b01`,
   CloudFormation on stack `photolab-v3-b01`, Lambda on
   `efrei-photo-v3-b01`, `iam:PassRole` only for the V3 runtime role.
4. The dedicated runtime role `efrei-photo-v3-runtime-b01` (Lambda trust,
   basic execution + exact S3/DynamoDB policy + `bedrock:InvokeModel` on the
   EU Haiku 4.5 profile and its destination models) is prepared separately
   and is not changed by the pipeline.

## Evidence checklist

- [ ] Repository URL + commit SHA
- [ ] Failing then passing PR (`test/pipeline-gate`), no deploy job on the PR
- [ ] OIDC trust subject restricted to this repo + `lab-aws` environment
- [ ] CI run: test job green before cloud login, deploy approved if required
- [ ] ECR image tag (Git SHA) and digest; Lambda running that digest
- [ ] Stack `photolab-v3-b01` events/resources/outputs; separate V1/V2/V3 URLs
- [ ] Smoke-test result (real storage write/read)
- [ ] One manual GenAI analysis; `analysis` + `analysis_model` in DynamoDB;
      repeat click returns the cached result
- [ ] One diagnosed error (e.g. Haiku 5.5 unavailable in `eu-north-1`, or a
      controlled `502` with the thumbnail preserved)
- [ ] Update demonstration: UI change merged, same stack updated with a new
      digest, V2 still working
- [ ] Cleanup: delete the V3 stack, verify function/URL removal, keep or
      clean data/roles per the school process; never submit tokens or keys
