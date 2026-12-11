# ToolLayer AI

A control plane for turning OpenAPI operations into tools a language model can call. The public demo uses an invented support desk:
a ticket is a customer request, and agents and leads are example caller roles. An agent can
look up a ticket. Closing it takes a lead and explicit confirmation. The runtime enforces the published rule even when a caller names
the tool directly.

[Watch the permission rollout](https://its-spark-dev.github.io/toollayer-ai/#walkthrough) ·
[Run the demo](#quick-start) · [See the model evaluation](evals/tool-calling/README.md)

**My contribution.** During my internship I implemented OpenAPI conversion, connector review and versioned publication. I added a way for administrators to see who could call a published tool and change that access even after the original specification was unavailable. On the middleware side, I worked on caller access checks and preserving optional arguments across provider formats. [Engineering case study](docs/portfolio-case-study.md)

**Try that decision in the public reconstruction.** In the recording, a reviewer opens a draft from `0.1.0` and restricts ticket lookup to leads. The same agent can still read ticket `TKT-1001` after `0.2.0` is published (HTTP 200). Applying the new snapshot changes that response to HTTP 403. The demo and measurements use synthetic support data. [22-second console recording](docs/assets/control-plane-walkthrough.webm)

![Review console pairing an OpenAPI ticket lookup with its generated provider-neutral tool definition, including resolved parameter types and validation rules.](docs/assets/00-hero.png)

## Three decisions you can verify

| Decision | What happens in the running system |
|---|---|
| Give approval a version | Publishing a lead-only ticket lookup leaves the agent’s existing access intact. Selecting the new version for deployment and refreshing the runtime changes the same lookup from HTTP 200 to HTTP 403. [Rollout test](tests/e2e/test_permission_rollout.py) |
| Check access on the execution path | Of six sample operations, the reviewer publishes five. An agent discovers four. Naming the fifth directly returns HTTP 403. A lead can run it with confirmation. [End-to-end scenario](scripts/demo.py) |
| Keep model output separate from execution | On 18 actionable requests, a local Qwen3-4B selected the expected tool 18 times. Its first prompt produced the exact arguments 12 times. One call would have closed a ticket the user asked to resolve. [Requests, model outputs and scores](evals/tool-calling/README.md) |

## What the model got wrong

**Latest comparison · 20 new requests.** The new prompt checks whether a visible tool can
perform the requested action and whether its required inputs are known before proposing a call.

| On the same requests | Previous explicit prompt | New feasibility-first prompt |
|---|---:|---:|
| Correctly withheld a call when required | 3/8 | **6/8** |
| Correct tool and exact normalized arguments when a call was needed | 9/12 | **9/12** |

All three additional correct outcomes came from withholding calls. The original baseline scored
2/8 and 9/12 respectively. [Requests](evals/tool-calling/followup.jsonl) · Raw responses:
[baseline](evals/tool-calling/followup-baseline.json) · [explicit](evals/tool-calling/followup-explicit.json) · [feasibility-first](evals/tool-calling/followup-gated.json)

**Earlier experiments.**

“Resolve TKT-1001 and set the resolution note to ‘Refund issued’” produced the correct tool,
ticket ID and note. It also produced `status: closed`. Both statuses are valid enum values,
so schema validation alone cannot catch that error.

I tested a second prompt that made omission and enum selection explicit. Exact tool-and-argument
matches rose from **12/18 to 16/18** on the same actionable cases. Both prompts correctly
abstained on **5/6** additional requests. One revised response still invented a handover note.
These are development-set results from a local 4-bit model. The default demo uses a deterministic
provider so execution-policy regressions can be replayed. [Evaluation method and limitations](evals/tool-calling/README.md)

**Held-out check.** I froze 16 new English and Korean requests before running either unchanged
prompt. On the 12 actionable requests, tool selection rose from 11/12 to 12/12, while exact
tool-and-argument matches fell from 10/12 to 9/12. Both prompts abstained on 2/4 requests
that required it. The argument gain on the development set did not carry over to this sample.
[Held-out requests and paired outputs](evals/tool-calling/README.md#held-out-comparison)

## Quick start

With Python 3.11 or 3.12 and Make installed:

```bash
git clone https://github.com/its-spark-dev/toollayer-ai.git
cd toollayer-ai
make setup
make demo
```

After dependency installation, the demo starts three local services with SQLite, publishes the
reviewed connector, verifies its signed snapshot and checks a read, a confirmed write and four
specific refusal codes. It exits on a failed check and shuts down the services. No API key is
needed.

To explore the populated React console, run `KEEP_UP=1 make demo-docker` after setup with
Docker Compose and a fresh demo volume, then open the [local console](http://localhost:5173).
`make down` removes the demo containers and their SQLite volume. [Deployment guide](docs/deployment.md)

<details>
<summary>See the console stages and the execution transcript</summary>

[Register](docs/assets/01-register.png) · [Review the transformation](docs/assets/02-review-transformation.png) ·
[Inspect the provider format](docs/assets/03-provider-projection.png) ·
[Publish](docs/assets/04-published-versions.png) · [Deploy](docs/assets/05-deployment-snapshot.png)

![Runtime transcript showing a support agent's filtered ticket lookup returning HTTP 200 after tool discovery, argument validation and authorization.](docs/assets/06-runtime-execution.png)

![Runtime transcript showing a direct call to the restricted ticket status tool rejected for a support agent with HTTP 403.](docs/assets/07-runtime-rejection.png)

[Download the walkthrough](docs/assets/control-plane-walkthrough.webm) · [Project overview image](docs/assets/social-preview.png)

</details>

## Architecture

```mermaid
flowchart LR
    Spec["OpenAPI document"] --> CP["Control plane<br/>analyze · review · publish"]
    CP -->|"versioned deployment snapshot"| RT["Reference runtime<br/>verify · discover · authorize"]
    User["Request + caller identity"] --> RT
    RT -->|"validated HTTP call"| API["Synthetic Support API"]
```

The control plane and runtime share contract definitions and have separate responsibilities.
The runtime recomputes the content digest and verifies the publisher's Ed25519 signature before
loading a snapshot. Each request uses one revision from discovery through execution.
[Architecture and trade-offs](docs/architecture.md) · [Provider contracts](docs/contracts.md) ·
[Threat model](docs/threat-model.md)

**Scope.** The runtime handles one tool call per request. The local demo uses asserted caller
roles and has offline signed-token verification available as a separate mode. A failed refresh
can leave the previous snapshot in service, so policy changes have a propagation delay. Hosted
model inference, multi-tenancy and production operations are outside the demo. The optional
model evaluation measures proposals without executing them. [Implementation scope](docs/feature-parity.md)

## Verification

`make check` runs Python lint, strict type checking, tests and documentation checks. The
console has its own type check, build and Vitest suite. The tests cover converter diagnostics,
provider round trips, publication, concurrent snapshot use and outbound request controls.
[CI workflow](.github/workflows/ci.yml) · [Releases](CHANGELOG.md)

**Stack** · Python, FastAPI, Pydantic, SQLAlchemy, SQLite/PostgreSQL, React, TypeScript and Docker Compose.

**Provenance** · Independent portfolio implementation with synthetic data. [Clean-room plan](docs/CLEAN_ROOM_PLAN.md) · [License](LICENSE)
