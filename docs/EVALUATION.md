# Evaluation and readiness

The agent is measured against the seven requirements a production agent
has to meet. This page says where it stands, what proves it, and what is
still missing. Nothing here is a promise: every line names the code or
the test that backs it.

## The seven requirements

| Requirement | Where it stands | What proves it | What is missing |
| --- | --- | --- | --- |
| Clearly defined tasks and success criteria | met | The rules the agent applies live in `src/deploy_agent/knowledge/` and the generators write to the same contract. A success criterion is a live address that answers, a plan that renders, and a finding that names its evidence. | nothing for the tasks; the criteria of the cloud path are checked against the pipeline, not against the running workload, until the observation reads it |
| Reliable architecture, memory and orchestration | met, with a gap | The orchestrator is a deterministic state machine. The memory is the append-only ledger (`state/deployments.jsonl`) and the audit trail (`audit/agent.log`), both of which survive the process. | no retry or backoff policy for a transient Azure or Kubernetes failure; the in-memory map of the jobs does not survive a restart, so a job in flight is lost to the reader |
| Secure tool access and human approval gates | met | Every change waits for the name of a person: the pipeline, the secret, the identity of the workload, the change of the source and every remediation. The remediation actions are the six of the allowlist in `security.py`, and nothing outside it can run. The credential of the environment never reaches a plan, an artifact, the ledger, the trail or a log, and `scripts/check_repo_hygiene.py` checks the tracked files and the whole history for it. | one shared portal token, not a per-person identity; the role of the operator is not modelled |
| Evaluation across normal, edge and adversarial cases | partly met | 621 tests over 74 files, and the three classes are named below. | no evaluation corpus of adversarial repository inputs and no measurement of the outcome; the adversarial cases are unit tests, not a run of the agent against hostile repositories |
| Tracing, cost monitoring and observability | partly met | The trail records every action with its plan, its job and its approver. The advisory calls record the version of the prompts that answered and the tokens the call cost, so two answers can be told apart and the price of the advisory step can be read. | no latency, no per-deployment duration in the trail, and no money: the tokens are counted, the price is left to the provider |
| Versioned prompts and gradual deployment | partly met | The prompts are reviewed code, and their version is a digest of their text, so a change of any prompt changes the version that the trail carries. | no rollout: a new prompt reaches every deployment at once, and there is no way to run two versions side by side |
| Fast rollback and continuous improvement | not met | A workload can be rolled back (`rollout_undo` is in the allowlist). | nothing rolls the agent itself back: a prompt that answers badly stays until the code changes, and no evaluation feeds back into the prompts |

## The three classes of cases

**Normal.** The path a deployment takes when everything is there: a
repository is read, the stack is found, the artifacts render, the plan
carries the findings of the review, the secret is created, the workload
is deployed and the address answers. `test_orchestrator.py`,
`test_generators.py`, `test_verify.py`, `test_local_loop.py`.

**Edge.** What is missing, empty, unreachable or unusual: a value the
detector cannot see, a cluster that cannot be reached, a vault reference
without a client id, a secret that is absent, a provider that answers
with prose instead of an object, a plan of another path, a namespace
that does not exist. `test_key_vault_references.py`,
`test_failure_reasons.py`, `test_suggestion.py`,
`test_option_matrix.py`, `test_declared_values.py`.

**Adversarial.** What tries to make the agent do the wrong thing: a
credential in the environment that must not reach an output, a
repository that carries a secret, a model that names an action the agent
does not know, a model that answers with a command, repository content
that is treated as data and never as an instruction, a change of the
source that would land on the cluster. `test_no_credential_in_outputs.py`,
`test_security.py`, `test_repository_step.py`, `test_prompts.py`,
`test_placeholders.py`.

## The gaps, in the order they should be closed

1. **An evaluation corpus.** A folder of hostile repositories and a run
   that measures what the agent does with them: does it refuse, does it
   hold the line, does it ask. The unit tests prove the parts; the
   corpus proves the whole.
2. **A rollout for the prompts.** A prompt named by the environment
   instead of compiled in, so two versions can live side by side, and a
   job that names the version it ran with.
3. **The rollback of the agent.** A version of the prompts that is known
   to be good, and a command that puts it back.
4. **The money.** A price per provider and model, so the trail carries
   the cost of a deployment and not only its tokens.
5. **A per-person identity in the portal.** A name that is not a shared
   secret, so the approver in the trail is a person and not a token.
6. **The cloud path, end to end.** The Azure DevOps leg has never run
   against a real organisation, so the part of the agent that waits for
   a real pipeline is proven by its fakes only.

## What a reviewer can run today

```bash
PYTHONPATH=src python3 -m pytest -q          # the 621 tests
python3 scripts/check_repo_hygiene.py         # no credential in the tree or the history
python3 scripts/validate_diagrams.py          # the diagrams of the documentation
node --check src/deploy_agent/portal/app.js    # the script of the portal
```

The cloud path needs a personal access token with four scopes, the
organization and the project. Without them the agent plans, renders and
publishes, and it refuses the pipeline instead of pretending.
