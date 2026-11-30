# Fraud Detection Agent

An explainable fraud-triage system that combines deterministic policy checks, statistical anomaly scoring, probabilistic LLM reasoning, independent verification, and analyst feedback.

The system ingests transaction, account, and customer data into SQLite, preserves the original evidence, applies versioned rules, scores borderline activity, investigates selected cases, and records an auditable decision trail.

## Approach

The architecture uses a hybrid approach:

- **Deterministic router:** applies hard rules and versioned routing policy for consistent, explainable decisions.
- **Probabilistic model:** **Sarvam Prism** assesses uncertain or borderline activity using broader contextual reasoning.
- **Verifier:** **Gemma4 through Ollama** verifies the supplied evidence and probabilistic assessment and returns constrained, structured JSON.
- **Human review:** analysts can review explanations, override false positives, and create verified ground-truth outcomes.

The probabilistic models do not replace deterministic controls. Definitive integrity breaches, account mismatches, lifecycle violations, and policy matches are handled by rules. Models are used to investigate ambiguous cases and support human review.

## Architecture

```text
Raw Data Stream / Batch
(accounts.csv, customers.csv, transactions.csv)
                     |
                     v
Stage 1: Ingestion and Standardization
- Clean and parse amounts and currencies
- Normalize text and timestamps
- Resolve account and customer relationships
- Preserve raw payload and source batch
                     |
                     v
Stage 2: Deterministic Triage
- Ghost/orphan account checks
- Dormant, frozen, or closed account checks
- Overdraft violations
- Impossible-travel velocity above 800 km/h
- Missing identity and conflicting replay checks
                     |
        +------------+------------+
        | Hard rule match        | Rules passed
        v                         v
Immediate block/quarantine  Stage 3: Statistical Composite Scorer
- Zero-latency routing       - Amount-to-account-average spikes
- 100 risk score             - 24-hour/7-day velocity bursts
- Deterministic audit log    - New-device and off-hour risk
                             - KYC and PEP profile context
                                       |
                       +---------------+---------------+
                       | Score below 40                | Score 40 or above
                       v                               v
               Auto-approve/allow              Stage 4: Agentic Investigator
               Low-risk route                  - Read-only SQL tool calls
                                                   - Account/customer history
                                                   - Sarvam Prism probabilistic verdict
                                                   - Gemma4 Ollama verification
                                                   - Structured JSON output
                                                             |
                                                             v
                                                   Stage 5: Analyst Dashboard
                                                   - Explainable audit trail
                                                   - Human-in-the-loop feedback
                                                   - Verified ground-truth outcomes
                                                   - Future supervised retraining
```

### Pipeline stages

#### 1. Ingestion and standardization

The ingestion layer standardizes raw records into SQLite relational tables and preserves source evidence.

- Converts formatted currency values such as `INR 62,146.26` into typed numbers.
- Normalizes status and categorical text.
- Parses transaction timestamps and retains invalid or missing values.
- Resolves `customer_id` and `account_id` relationships.
- Records raw payloads, payload hashes, source row numbers, and batch identifiers.
- Makes transaction ingestion idempotent by source hash.

#### 2. Deterministic triage

The rule engine evaluates zero-tolerance conditions before statistical scoring:

- Orphan or ghost account
- Account/customer mismatch
- Dormant, frozen, closed, or suspended account
- Overdraft violation
- Impossible travel above 800 km/h
- Missing transaction, account, or customer identity
- Conflicting or repeated transaction payload

A rule match can receive a score of 100 and terminate as a block, quarantine, review, or policy-defined action. These routes are logged deterministically and do not depend on model output.

#### 3. Statistical composite scorer

Borderline transactions that pass hard rules receive an explainable 0-100 heuristic score:

| Component | Maximum points | Risk signal |
|---|---:|---|
| Amount deviation | 35 | `amount_to_account_avg_ratio` |
| Velocity | 25 | Transactions in rolling 24-hour windows |
| Device and off-hour context | 25 | New device, 1-4 AM activity, foreign transaction |
| Compliance context | 15 | KYC state, PEP flag, restricted account state |

Transactions below 40 are low-risk allow candidates. Transactions at or above 40 proceed to contextual investigation. Missing values reduce evidence coverage rather than being silently converted into certainty.

#### 4. Agentic investigator

The investigator is used for selected transactions and is granted read-only context access:

- `get_customer_profile(customer_id)`
- `get_account_profile(account_id)`
- `get_historical_context(account_id, limit=5)`

**Sarvam Prism** provides the probabilistic assessment for fraud likelihood and uncertainty. **Gemma4 `gemma4:e2b` running on local Ollama** acts as the verifier: it checks the evidence, verifies that citations refer to supplied data, detects insufficient or conflicting information, and produces structured JSON.

The agent cannot execute writes or issue irreversible actions.

#### 5. Analyst review and feedback

Compliance officers review the deterministic findings, score components, probabilistic assessment, verification result, and audit trail.

Analyst dispositions and authorized verified outcomes are stored separately. Verified labels can eventually support calibrated machine-learning scoring such as XGBoost or LightGBM.

## Repository documentation

- [Data and Approach](/d:/fraud_detection/DATA_AND_APPROACH.md) explains the source datasets, data limitations, and why this hybrid approach is used.

## Technology

- Python 3.13+
- SQLite
- pandas
- SQLAlchemy
- Pydantic
- pdfplumber
- Sarvam Prism for probabilistic assessment
- Sarvam SDK
- Gemma4 `gemma4:e2b` through local Ollama
- LangChain and LangGraph dependencies

## Setup

### Windows

```powershell
cd fraud_detection
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
```

### Using uv

```powershell
uv sync
```

## Configuration

Create a local `.env` file:

```text
SARVAM_API_KEY=your_sarvam_api_key
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=gemma4:e2b
```

Ollama must expose a loopback-only endpoint. The application rejects non-loopback Ollama URLs.

## Run the project

The complete pipeline can be run with:

```powershell
python main.py
```

The entry point loads `.env`, processes `src/data/transactions.csv`, evaluates the data, routes decisions, runs local verification, initializes analyst feedback, and executes evaluation.

The pipeline functions can also be called directly:

```python
from src.transaction_ingestion import ingest_transactions
from src.deterministic_rules import evaluate_all_transactions
from src.statistical_scorer import score_all_transactions
from src.router import route_all_transactions
from src.analyst_feedback import initialize_feedback_schema
from src.evaluation import run_evaluation

database = "data.db"

print(ingest_transactions("src/data/transactions.csv", database))
print(evaluate_all_transactions(database))
print(score_all_transactions(database))
print(route_all_transactions(database))
print(initialize_feedback_schema(database))
print(run_evaluation(database))
```

Re-running the same source file is idempotent and returns `already_imported`.

## LLM verification

Start Ollama locally and make the Gemma4 model available:

```powershell
ollama pull gemma4:e2b
ollama serve
```

Then run the investigation stage:

```python
from src.llm_investigator import investigate_all_transactions

print(investigate_all_transactions("data.db"))
```

Investigation is limited to review, quarantine, or hold decisions. If Sarvam Prism or Gemma4 is unavailable, or Gemma4 returns invalid JSON, the case remains reviewable and a provider or validation status is persisted.

## Analyst feedback

```python
from src.analyst_feedback import (
    AnalystDisposition,
    VerifiedOutcome,
    capture_disposition,
    capture_verified_outcome,
)

capture_disposition(
    "data.db",
    AnalystDisposition(
        transaction_id="TXN_000001",
        analyst_id="analyst-1",
        disposition="suspicious",
        rationale="Multiple unresolved risk signals require investigation.",
        override_action="review",
    ),
)

capture_verified_outcome(
    "data.db",
    VerifiedOutcome(
        transaction_id="TXN_000001",
        outcome="legitimate",
        source="card-network-case",
        authorized_by="analyst-1",
        observed_at="2026-11-30T09:00:00",
        evidence="Investigated case with no confirmed fraud.",
    ),
)
```

Confirmed-fraud labels require an authorized source and reviewer.

## Evaluation

```python
from src.evaluation import run_evaluation, configure_controlled_rollout

print(run_evaluation("data.db"))

# Requires at least 100 labeled outcomes and 10 confirmed-fraud outcomes.
print(configure_controlled_rollout("data.db", rollout_percent=10))
```

The default rollout mode is shadow mode. Controlled rollout is blocked until the label thresholds are met.

## Project structure

```text
fraud_detection/
├── main.py
├── README.md
├── DATA_AND_APPROACH.md
├── data.db
├── src/
│   ├── transaction_ingestion.py
│   ├── deterministic_rules.py
│   ├── statistical_scorer.py
│   ├── router.py
│   ├── llm_investigator.py
│   ├── analyst_feedback.py
│   ├── evaluation.py
│   ├── observability.py
│   └── data/
├── logs/
├── pyproject.toml
└── requirements.txt
```

## Persistent database records

- `ingestion_batches` and `transaction_events`: source batch and staged evidence
- `transactions`: canonical normalized records
- `rule_evaluations`: deterministic findings and terminal routes
- `risk_scores`: score components, data coverage, and investigation threshold
- `router_decisions` and `router_events`: final policy decisions and audit trail
- `llm_investigations`: Sarvam Prism and Gemma4 verification output
- `analyst_dispositions`: analyst reviews
- `verified_outcomes`: governed labels
- `evaluation_runs`: precision, recall, and false-positive metrics
- `rollout_config`: shadow or controlled rollout state

## Guardrails

- Missing values are not silently converted into fraud evidence.
- PEP or incomplete KYC status is not automatic proof of fraud.
- The LLM cannot execute SQL writes or irreversible actions.
- Replayed and conflicting payloads remain visible for audit.
- Account/customer mismatches remain quarantine or review cases.
- Risk scores are provisional and are not calibrated fraud probabilities.
- Confirmed-fraud status requires a verified, authorized outcome.
