![ToolLayer AI — OpenAPI conversion, reviewed tool definitions and governed execution](docs/assets/social-preview.png)

# ToolLayer AI

**Presentation**

<a href="https://docs.google.com/presentation/d/1VGJVl2w2y0aeAexxIioQrOu8LfpZ2-3CZRhX35sosu8/view"><img alt="Google Slides" height="44" src="https://img.shields.io/badge/Google%20Slides-1d4ed8?style=for-the-badge"></a>
<a href="docs/toollayer-ai-product-overview.pdf"><img alt="PDF" height="44" src="https://img.shields.io/badge/PDF-334155?style=for-the-badge"></a>

[![CI](https://github.com/its-spark-dev/toollayer-ai/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/its-spark-dev/toollayer-ai/actions/workflows/ci.yml)
[![CodeQL](https://github.com/its-spark-dev/toollayer-ai/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/its-spark-dev/toollayer-ai/actions/workflows/codeql.yml)
[![Pages](https://github.com/its-spark-dev/toollayer-ai/actions/workflows/pages.yml/badge.svg?branch=main)](https://its-spark-dev.github.io/toollayer-ai/)
[![Latest release](https://img.shields.io/github/v/release/its-spark-dev/toollayer-ai?color=8957e5)](https://github.com/its-spark-dev/toollayer-ai/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Demo](https://img.shields.io/badge/demo-no%20API%20key-00897B)](#quick-start)
[![License](https://img.shields.io/badge/license-MIT-e89b20)](LICENSE)

**ToolLayer AI turns an OpenAPI specification into a catalog of tools that a team can review, publish and deploy.** An API owner decides which operations to expose. Each model request then runs against one approved version, with the caller’s permissions enforced at execution time.

During my internship I built the conversion from OpenAPI operations to tools a language model can call. I implemented the admin workflow for reviewing who could call each tool and publishing the approved definitions as a version. I also worked on the middleware that loaded the deployed version and checked the caller’s access at execution time.

**ToolLayer AI is my public reconstruction of that workflow.** One design decision connects the pieces: an administrator can reopen a published version, change one tool’s permissions without the original OpenAPI file, and publish a new version. The running deployment keeps its existing permissions until it loads a snapshot that selects the new version. [Engineering case study](docs/portfolio-case-study.md)

[Watch the permission rollout](https://its-spark-dev.github.io/toollayer-ai/#walkthrough) · [Run the demo](#quick-start) · [See the model evaluation](evals/tool-calling/README.md)

**Demo example.** A synthetic support API supplies the tools and data for the recording. A reviewer restricts a ticket lookup tool to team leads. Publishing that change leaves the same agent’s lookup at HTTP 200. Applying it to the deployment changes the response to HTTP 403. [22-second console recording](docs/assets/control-plane-walkthrough.webm)

![Review console pairing an OpenAPI ticket lookup with its generated provider-neutral tool definition, including resolved parameter types and validation rules.](docs/assets/00-hero.png)

## Inside the product

### Review what the model will see

Start by [registering an OpenAPI document](docs/assets/01-register.png). The converter follows OpenAPI references and describes each operation with a tool name, a closed input schema and bindings for path, query and body arguments. In the review console, an administrator can inspect the source beside the generated definition, exclude an operation, restrict its audience or require confirmation before a write. In the synthetic demo, six operations enter review and five become published tools.

| Review the conversion | Inspect a provider format |
|:---|:---|
| [![Source operation and canonical tool schema side by side](docs/assets/02-review-transformation.png)](docs/assets/02-review-transformation.png) | [![Published tool projected into the OpenAI function format](docs/assets/03-provider-projection.png)](docs/assets/03-provider-projection.png) |
| Trace each generated argument back to the API definition. | See how an optional argument becomes nullable in the OpenAI strict schema. |

OpenAI and Anthropic adapters project the same canonical tool into their respective formats. On the return path, the OpenAI adapter removes null placeholders introduced for optional inputs before the runtime validates the arguments. The HTTP bindings stay with the reviewed tool. [Provider contracts](docs/contracts.md)

### Publish a version, then choose when it goes live

A publication freezes the reviewed definitions. A deployment snapshot pins a version of each selected connector. That separation lets an administrator prepare a narrower permission rule while callers continue using the previous revision.

| Published catalog | Active deployment |
|:---|:---|
| [![Published versions with tool counts and content digests](docs/assets/04-published-versions.png)](docs/assets/04-published-versions.png) | [![Deployment snapshot and its callable tools](docs/assets/05-deployment-snapshot.png)](docs/assets/05-deployment-snapshot.png) |
| Open a draft from an existing version, even without the original specification. | Inspect the active revision and the tools and permissions it actually serves. |

### Follow a request through execution

In the default demo, a deterministic provider proposes a tool and arguments. The runtime filters discovery by role, validates the proposed arguments, checks access and confirmation, then builds the HTTP request from the stored bindings. Naming a tool directly still goes through the execution checks. [End-to-end scenario](scripts/demo.py)

| Allowed lookup | Refused status change |
|:---|:---|
| [![Execution trace for a successful ticket lookup](docs/assets/06-runtime-execution.png)](docs/assets/06-runtime-execution.png) | [![Role check refusing a direct call to a restricted tool](docs/assets/07-runtime-rejection.png)](docs/assets/07-runtime-rejection.png) |
| An agent can see four of the five tools and query the queue. | A direct call to the fifth returns HTTP 403. A lead can perform the write with confirmation. |

## Architecture

```mermaid
flowchart LR
    Spec["OpenAPI document"] --> Review["Convert and review"]
    Review --> CP["Immutable connector version"]
    CP --> Snap["Deployment snapshot"]
    Snap -->|"digest + Ed25519 signature"| RT["Reference runtime<br/>verify · discover · authorize"]
    User["Request + caller identity"] --> RT
    RT -->|"validated HTTP call"| API["Synthetic Support API"]
```

The control plane and runtime share contract definitions and have separate responsibilities.
The runtime recomputes the content digest and verifies the publisher's Ed25519 signature before
loading a snapshot. Each request uses one revision from discovery through execution.
[Architecture and trade-offs](docs/architecture.md) · [Provider contracts](docs/contracts.md) ·
[Threat model](docs/threat-model.md)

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

**Provenance** · Independent portfolio implementation with synthetic data. [Implementation provenance](docs/adr/0009-clean-room-implementation.md) · [License](LICENSE)
