"""LLM-derived evidence: resolving blank event amounts from images, and
extracting structured facts from messages, then applying both
deterministically to the event model before forecasting.

The LLM never sees a balance and never proposes an amount to pay, a status,
or a method -- it only emits typed facts (schema.py). Everything downstream
of extraction (whether a fact is admissible, how it changes the ledger) is
plain code, so a prompt-injected instruction inside a message or image has
no field to land in.
"""
