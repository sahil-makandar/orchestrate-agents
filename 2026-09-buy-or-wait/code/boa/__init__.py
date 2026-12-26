"""Buy or Wait? -- deterministic financial-decision engine.

Package layout:
    config      -- load config/policy.yaml into plain nested dicts
    loading     -- typed CSV records for every dataset/ file
    money       -- Decimal helpers, FX conversion, the two output formatters
    recurrence  -- recurring-series detection (income + expenses)
    forecast    -- daily balance ledger built from a Dataset + Policy
    capacity    -- amount_safe_to_pay / earliest_date_for_full_payment
    options     -- request_payment_options.csv filtering + materialization
    changes     -- spending-change candidate search
    decide      -- candidate generation + ranking -> final Decision
    explain     -- decision_explanation templates
    validate    -- output-contract validation
    evidence/   -- LLM-derived typed facts (images + messages) and their
                   deterministic application to the event model
"""
