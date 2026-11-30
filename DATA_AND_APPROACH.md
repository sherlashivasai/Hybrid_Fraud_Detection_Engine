# Data and Approach

## Source data

The prototype uses three CSV datasets under `src/data/`.

| Dataset | Purpose | Primary relationships |
|---|---|---|
| `transactions.csv` | Transaction events and anomaly signals | `account_id`, `customer_id`, `transaction_id` |
| `accounts.csv` | Account status, balance, overdraft, and account activity context | `account_id` to `customer_id` |
| `customers.csv` | Customer profile, KYC, segment, and compliance context | `customer_id` |

The transaction source contains 1,000 records in the current sample. SQLite stores the normalized canonical transactions separately from staged source events so raw evidence is not lost.

## Useful transaction signals

The model uses fields that describe amount, behavior, device, location, timing, account, and customer context:

- Transaction ID, timestamp, amount, currency, type, channel, status
- Account and customer identifiers
- Merchant category and location
- Device ID, device type, and new-device flag
- Foreign transaction and card-present flags
- Transaction hour and weekend flag
- 24-hour and 7-day transaction counts
- Amount-to-account-average ratio
- Distance from home and previous-transaction timing
- Account balance and overdraft configuration
- Account status
- Customer KYC state and PEP status

Not every field is complete. Missingness is retained because it affects confidence and route selection.

## Important observed limitations

The sample data has several limitations that prevent it from being treated as a validated fraud classifier:

- It contains no confirmed fraud or chargeback label.
- Duplicate transaction IDs and replay-like rows exist.
- Some account and customer references do not resolve to the supplied master data.
- Negative and missing amounts exist.
- Several timestamps are missing or invalid.
- IP address and other context fields are incomplete.
- Existing customer risk ratings may not have proven provenance.
- The sample does not independently verify impossible-travel calculations.

Because of these constraints, current scores are heuristic priority scores, not calibrated probabilities.

## Why a staged approach is used

A single model should not decide every case. The staged approach separates:

1. authoritative integrity checks,
2. transparent heuristic anomaly scoring,
3. probabilistic contextual reasoning,
4. independent verification,
5. human-governed outcomes.

This reduces false certainty while preserving speed and explainability.

### Deterministic controls

Hard conditions can be enforced without probabilistic inference:

- An unknown account is an integrity breach.
- A transaction claiming a customer that does not own the account is a mismatch.
- A replay with a conflicting payload is a critical integrity alert.
- A transaction on a closed or frozen account violates lifecycle policy.
- Missing, malformed, or conflicting evidence cannot be silently approved as legitimate.

Deterministic checks are fast, auditable, and suitable for immediate quarantine or block policy.

### Statistical scoring

The 0-100 heuristic score helps rank and explain uncertainty without pretending to estimate a calibrated probability.

The initial components are:

- Amount deviation: 35 points
- Velocity: 25 points
- Device/off-hour context: 25 points
- Compliance/account context: 15 points

The 40-point threshold is an initial investigation cutoff, not a validated fraud boundary. It should be tuned only with representative data and verified outcomes.

### Probabilistic assessment

Sarvam Prism is used for borderline cases where the relationship between transaction signals is more important than a single hard threshold. It contributes contextual probabilistic reasoning and uncertainty rather than final policy authority.

Probabilistic output is advisory and must remain separate from the confirmed-fraud label.

### Independent verification

Gemma4 `gemma4:e2b` runs locally through Ollama and verifies the evidence presented to it.

Its role is to:

- reject unsupported claims,
- verify evidence references,
- identify missing or conflicting information,
- return a constrained JSON response,
- preserve uncertainty instead of inventing facts.

If verification fails or the provider is unavailable, the system records the failure and leaves the case available for manual review.

### Deterministic final routing

The final router is deterministic. It combines rule outcomes, score thresholds, investigation requirements, and versioned policy into a final action:

- `allow`
- `step_up`
- `review`
- `hold`
- `quarantine`

The router does not allow Sarvam Prism or Gemma4 to independently authorize an irreversible block.

## Missing and duplicate data policy

- Missing numeric values remain `NULL`; they are not written as text or fake zero values.
- Missing text values use `NOT_PROVIDED` only at the decision/display boundary.
- Invalid timestamps remain traceable with parse status and raw value.
- Duplicate payloads are recorded and suppress canonical side effects.
- Conflicting replay payloads are treated as quarantine candidates.
- Repeated account or customer IDs are normal and are not duplicates by themselves.

## Analyst feedback

Analyst dispositions describe the analyst's current interpretation:

- legitimate
- suspicious
- confirmed fraud
- unresolved

Verified outcomes are a separate governed record containing:

- outcome
- source
- authorized reviewer
- observation time
- supporting evidence

Confirmed-fraud status is never inferred solely from a high score or LLM output.

## Future model development

The current system can collect:

- deterministic rule findings,
- score components,
- probabilistic assessments,
- verification outcomes,
- analyst dispositions,
- verified outcomes.

Once enough representative labels exist, supervised models such as XGBoost or LightGBM can be evaluated for calibration and false-positive impact. They should remain augmentation layers, not replacements for data-integrity and policy controls.
