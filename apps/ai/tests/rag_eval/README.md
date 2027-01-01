# RAG evaluation harness (ADVS-F07)

Runs a fixed set of questions about two fictional startups through the real `/v1/rag/index` and `/v1/rag/answer` routes and checks routing, confidence, citations, contradictions, isolation between startups and the no-advice rule (LI-11).

```
make rag-eval        # offline: fake model, fake embeddings, scripted web search
make rag-eval-live   # the same questions with the real model
```

**`make rag-eval-live` costs money.** It sends about 40 prompts to the provider in `AI_LLM_PROVIDER` and needs that provider's key in `infra/.env`. Embeddings and web results stay fake. It is never part of CI.

`make rag-eval` prints the accuracy per question type and per mode, writes `apps/ai/rag_eval_report.json` (git-ignored), and exits non-zero when a leakage, refusal or advice check fails, or when route accuracy is below `RAG_EVAL_MIN_ACCURACY` (default 0.95).

## What it does not prove

The embedder is a word-hashing fake, so the confidence numbers say nothing about retrieval quality with a real embedding model. A scripted model cannot notice a contradiction either: offline, the harness only proves that both statements reach the model and that the prompt asks for the conflict to be stated. The live run checks the real answers.

## Files

| File | Purpose |
|---|---|
| `fixtures/<slug>.context.md`, `<slug>.feasibility.md` | 600 to 1,500 words of facts per document. Each startup has a marker word found only in its own files, and one deliberate contradiction between its two files. |
| `questions.json` | The questions, the scripted web results and model answers, and what to expect |
| `runner.py` | Builds the app, indexes the fixtures, asks, and checks one answer (`check`) |
| `advice.py` | The phrases no answer may contain |
| `test_rag_eval.py`, `test_live.py`, `report.py` | One test per question, the live run, and the report |

## Add a question

Add an object to `questions.json`:

- `id` (unique), `startup`, `mode` (`investor_dd` or `founder_advisor`), `type`, `question`, optional `history`
- `expect`: `route` (`kb`, `web`, `none`, or `any` when only leakage matters), and optionally `min_confidence`, `max_confidence`, `cite_source_keys`, `cite_web`, `refusal`, `advice_prefix`, `contradiction`
- `llm_answer`: the scripted answer, `web`: the scripted results, `classification`: the scripted classifier output (founder mode)
- `conflicting_values`: for `contradictory`, the two statements that must both reach the model

Answerable questions must reuse the key phrases of the facts; absent questions must share no vocabulary with them. If a question lands on the wrong side, **change its wording or the fixture, never the threshold, the formula or the fake embedder**.

## Add a startup

Add the two fixture files with a new marker word and one contradiction, add the startup to `STARTUPS` in `runner.py`, and write at least 5 questions of each type plus 3 founder questions. `other()` assumes exactly two startups, so a third one also needs that function and the leakage check extended.
