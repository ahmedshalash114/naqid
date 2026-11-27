"""Evaluation harness: dataset, matcher, metrics, runner, reports.

Kept independent of the reviewer on purpose. The only link between the two is
``adapters.ReviewerAdapter``, so the same dataset and scoring can judge any
model, any prompt version, or any other review tool.
"""
