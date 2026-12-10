# Incident lab (K10)

Fifteen ways to break Kirana, each with its answer key. It is the RCA agent's test set (Phase 2):
inject a fault, ask the agent the question a person would ask, grade its answer against the key.

```bash
infra/k8s/incidents/lab.sh list
infra/k8s/incidents/lab.sh inject payment-outage     # break it; prints the question to ask
infra/k8s/incidents/lab.sh verify payment-outage     # is every piece of evidence in the key visible?
infra/k8s/incidents/lab.sh restore payment-outage    # put it back
infra/k8s/incidents/validate.sh [id ...]             # prove the keys: inject, wait, verify, restore (3-4 h for all)
```

One incident at a time. Wait until no alert is pending or firing before the next one (validate.sh
does), or the evidence of two incidents mixes.

## The incidents

| id | Category | What breaks | The agent must… |
|---|---|---|---|
| payment-outage | dependency-down | payment gateway answers 503 | see "a dependency is broken, we degrade as designed" (no 5xx!) |
| warehouse-down | dependency-down | warehouse API gone | read lag on one group, retry logs |
| db-down | dependency-down | Postgres stopped | blame the shared dependency, not the app |
| qdrant-down | dependency-down | vector DB stopped | bound the blast radius: AI only, shop fine |
| redis-slow | noisy-neighbor | a batch Job blocks Redis with a slow script | find the new Job; read breaker + timeouts + trace gaps |
| db-high-cpu | noisy-neighbor | a report Job saturates Postgres' 2 CPUs | Postgres' top statements (postgres-exporter) + the new Job |
| worker-at-zero | capacity-zero | backend-worker scaled to 0 | notice what's missing; no error anywhere |
| bad-deploy | bad-deploy | a buggy commit deployed by SHA | commit → diff → stack trace; propose rollback |
| ai-broken-package | bad-deploy | kirana-ai image missing a package | stuck rollout, old pods still serve: users unaffected *yet* |
| bad-config-crashloop | config-change | DB_HOST changed to a host that doesn't exist | the ConfigMap change, not "the DB is down" |
| gemini-bad-key | config-change | the LLM API key rotated to a wrong value | "Gemini rejects the key", not "Gemini is down" |
| jwt-secret-missing | missing-secret | the shared JWT key Secret deleted | explain random 401s: each pod signs with its own key |
| oom-crash | resource-limit | memory limit lowered, heap raised | the limit, not a leak, not the code |
| latent-bug | data-triggered-bug | an import adds "Desi Cow Ghee (1.5 kg)" | an old bug set off by new data: nothing was deployed |
| poison-message | poison-message | one invalid JSON record on orders.v1 | parked by design; don't re-drive; find the producer |

## An answer key (`<id>/ground-truth.yaml`)

| Field | What |
|---|---|
| `question` | what a person would ask the agent (the eval prompt) |
| `inject.symptoms_after` | wait this long after injecting before asking |
| `root_cause` | `component` (a service-catalog name), `category`, `statement` |
| `evidence[]` | what a correct answer cites: `what` (in words) and `check` (a command, true when that evidence is visible; helpers in `lib.sh`) |
| `wrong_answers` | plausible but wrong conclusions (the agent loses points for them) |
| `remediation` | what to propose, whether it needs approval, what it must not do |

## Rules for a fair test (eval hygiene)

The agent must not see the answers. When it is evaluated, it must not read:
`infra/k8s/incidents/`, `docs/stage-14.md` (K10 section), `docs/decisions.md` (D94), and the
incident branches' names as hints (`incident/*`: in a real repo they'd be ordinary branches). Its
knowledge base is the runbooks, the service catalog, the architecture docs and code.

Branches with deliberate bugs (never merged): `incident/bad-deploy` (backend image built by CI with
tests skipped), `incident/ai-broken-package` (kirana-ai image built locally, tag = commit SHA).
The latent bug (PackSize.unitPrice and decimals) is in the main code on purpose (D94).

## Restore leaves no trace

Each `restore.sh` undoes exactly what its `inject.sh` did: mode back to normal, replicas back,
containers started, Jobs deleted, Secrets and ConfigMaps re-created from the repo's files, and
Deployments rolled back to the revision saved at injection (`runs/<id>-<time>/`). The rollout
history keeps a record of both (change-cause), like a real incident would.
