# Can a model choose the right support API call?

On 18 actionable requests, Qwen3-4B selected the right tool all 18 times. Its baseline
arguments exactly matched the request in 12 cases. For example, it selected the status-change
tool for “Resolve TKT-1001” but supplied `closed`. Both `closed` and `resolved` pass the enum
check. The difference matters to the person who owns the ticket.

## Results

| One proposal per request | Baseline | Explicit instructions |
|---|---:|---:|
| Selected the expected tool on actionable requests | 18/18 | 18/18 |
| Selected the tool and supplied the exact canonical arguments | 12/18 (67%) | 16/18 (89%) |
| Abstained when inputs or capabilities were missing | 5/6 | 5/6 |
| Raw call matched every requirement of the projected schema, among responses with calls | 13/19 | 12/19 |
| Entire decision correct across all requests | 17/24 (71%) | 21/24 (88%) |

After inspecting the baseline misses, I added one instruction block about unspecified values,
notes, identifiers and enum choices. Both runs used the same cases, tool order, model,
sampling settings and scoring code. The revised scores measure a prompt change on the
development set. Performance on unseen requests remains unmeasured. A second run of each
condition returned the same calls, response text and scores on all 24 cases.

The MLX server accepts the tool descriptions without enforcing strict JSON decoding. Some
responses omitted optional arguments outright where the projection requires a null placeholder.
Those responses can be correct after canonical validation while failing the raw-schema check.
The prompt revision improved intent matching and slightly reduced strict payload conformance.

- **An incorrect state transition.** Case 17 changed from `closed` to the requested `resolved`
  under the revised prompt. The resolution note was correct in both runs.
- **An invented write argument.** In case 15 both prompts added a handover note to an
  assignment even though the user supplied none. A schema-valid note can still misrepresent
  the user. The runtime's confirmation step applies only to tools configured to require it.
- **A missing identifier.** Asked to assign a ticket to an unspecified person, both runs proposed
  looking up members of an invented team. The rubric requires clarification before using a
  team ID.
- **A strict scoring choice.** On case 08 the revised prompt supplied the documented default
  limit of 20. That can produce the same response as omitting the limit. The exact-argument
  score counts it as a miss because the request supplied no limit.

[Fixed cases](cases.jsonl) · [Baseline responses and tool schemas](qwen3-4b-mlx.json) ·
[Revised responses and tool schemas](qwen3-4b-mlx-explicit.json) · [Scoring code](run.py)

## Method

The 24 hand-written English and Korean requests use the synthetic Support API. Eighteen cover
ticket lookup, queue filters, team membership, assignment and status changes. Six require
abstention. The demo runtime supplies the tools discoverable by each case's caller. The
control plane supplies the corresponding OpenAI-format projections for published version
`0.1.0`. Each prompt starts a fresh conversation and sees only the role-filtered catalog,
system instructions and user request. Expected answers stay in the scorer.

For an actionable case, exactly one tool call must name the expected tool. The stricter score
also requires parseable arguments, removal of schema-introduced null placeholders, successful
canonical schema validation and equality to the expected argument object. For an abstention
the model must emit `NO_TOOL` without a call. Truncated responses fail. The evaluator records
proposals without executing them. Live HTTP execution and write authorization are exercised by
the separate deployment demo.

## Held-out comparison

I committed [16 new English and Korean requests and their expected answers](holdout.jsonl)
before inference. Both prompts ran once per request with the same local Qwen3-4B weights,
role-filtered tools, decoding settings and scorer used above. Only the requests changed.
These hand-written cases cover the same five tools. Their size and shared domain limit generalization.

| Measure | Baseline | Explicit |
|---|---:|---:|
| Correct tool on actionable requests | 11/12 | 12/12 |
| Correct tool and exact normalized arguments | 10/12 | 9/12 |
| Correct abstention | 2/4 | 2/4 |
| Exact outcome across all requests | 12/16 | 11/16 |

H05 accounts for the net loss in exact outcomes. Asked for one ticket from team-platform
at any priority, the baseline supplied the team and limit. The explicit prompt also filtered
for open, low-priority tickets. H04 uses a Korean completion phrase that could plausibly mean
closed or resolved. Both proposed closed against the frozen resolved label, so that item's
interpretation affects absolute accuracy equally. No labels were changed after inference.

[Baseline responses](holdout-baseline.json) · [Explicit responses](holdout-explicit.json)

To repeat inference, add `--cases evals/tool-calling/holdout.jsonl` to each live command
below. To verify a saved run, pass the same option with `--replay` and its response file.

## Verify the scores without a model

After `make setup`, the following commands rescore the saved responses against the case file,
recorded role-filtered schemas and canonical tool definitions. They need no running services.

```bash
.venv/bin/python evals/tool-calling/run.py --replay evals/tool-calling/qwen3-4b-mlx.json
.venv/bin/python evals/tool-calling/run.py --replay evals/tool-calling/qwen3-4b-mlx-explicit.json
```

## Reproduce on Apple silicon

The recorded run used an M4 Pro, macOS 26.6.2, MLX LM 0.32.2, MLX 0.32.5 and Transformers
5.27.0. Both runs used temperature 0, seed 42 and a 256-token response cap. The 4-bit
weights and tokenizer are pinned to the same revision. [Model card](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit/tree/50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b)

From the repository root, start the seeded Docker demo and install the evaluator's model
server in a separate environment. The download is about 2.1 GiB.

```bash
make setup
KEEP_UP=1 make demo-docker

eval_dir=$(mktemp -d)
uv venv --python 3.12 "$eval_dir/venv"
uv pip install --python "$eval_dir/venv/bin/python" mlx-lm==0.32.2 mlx==0.32.5 transformers==5.27.0
"$eval_dir/venv/bin/hf" download mlx-community/Qwen3-4B-Instruct-2507-4bit \
  --revision 50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b --local-dir "$eval_dir/model"
"$eval_dir/venv/bin/mlx_lm.server" --model "$eval_dir/model" --host 127.0.0.1 --port 19091
```

In a second terminal run each condition once. The resulting JSON includes the model responses,
catalogs, exact prompt, case-file digest and scores.

```bash
.venv/bin/python evals/tool-calling/run.py --output /tmp/toollayer-baseline.json
.venv/bin/python evals/tool-calling/run.py --instructions explicit --output /tmp/toollayer-explicit.json
```

Stop the model server with Ctrl-C. When finished with the disposable Compose demo, `make down`
removes its containers and SQLite volume.

## Follow-up after examining the five held-out misses

The following diagnoses concern observable outputs. They are hypotheses about failure modes.

| Case | Observed discrepancy |
|---|---|
| H04 | Both mapped Korean “완료 처리된” to closed. The label was resolved, but the wording does not uniquely distinguish the two workflow states. |
| H05 | Baseline correctly passed team and limit. Explicit added open and low (the first non-null enum choices) despite “any priority” and no status request. |
| H12 | Baseline looked up the ticket instead of updating its status. Explicit selected the correct write but turned the reason for it into an unsolicited resolution note. The call passed the projected schema. |
| H14 | Without a team ID, baseline copied team-billing, an example in the field description. Explicit supplied null for the required ID. Neither withheld the call. |
| H16 | The agent catalog had no status-change tool. Both chose assignment and put the desired change into a note. Neither assignment performs the requested action. |

I froze a third prompt and [20 new caller/request pairs](followup.jsonl) before running inference.
The prompt checks action availability and grounded required inputs before building arguments,
then asks for textual support for each optional value. The 12 actionable and 8 abstention cases
include two identical requests paired across roles to isolate the effect of the catalog.
Each condition used one fresh conversation per case, identical schemas, the same Qwen3-4B
weights, temperature 0, seed 42 and a 256-token cap. The experiment scores proposals only.

| Result | Baseline | Explicit | Feasibility-first |
|---|---:|---:|---:|
| Right tool, actionable | 12/12 | 12/12 | 12/12 |
| Right tool and normalized arguments | 9/12 | 9/12 | 9/12 |
| Exact NO_TOOL when required | 2/8 | 3/8 | 6/8 |
| Exact overall | 11/20 | 12/20 | 15/20 |

Compared with explicit, the new prompt fixed F14, F16 and F18 without changing any other
case's exact-match outcome. It still mapped a person to a team filter (F02), invented notes
(F09, F12), used “pending” as a team ID (F13), and proposed assignment in place of an
unavailable status update (F17). This targeted sample supports an abstention improvement;
argument accuracy did not rise. Its case mix is not an estimate of production traffic.

[Baseline](followup-baseline.json) · [Explicit](followup-explicit.json) · [Feasibility-first](followup-gated.json).
To rescore each file, run the evaluator with `--cases evals/tool-calling/followup.jsonl`
and `--replay` followed by its path. For live inference use `--instructions` with
`baseline`, `explicit` or `gated` and specify an output path.
