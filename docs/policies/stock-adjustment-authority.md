---
title: Stock Adjustment Authority
required_permission: actions:request
language: en
---

# Stock Adjustment Authority

## Purpose

Stock levels in the ERP must match the physical warehouse. This policy defines when stock may be adjusted, who may request an adjustment and what the system enforces automatically.

## Who may request

Only operators can request a stock adjustment. Operators request, managers approve. Nobody can change stock directly, and an AI assistant can only create the request; it can never apply it.

## Allowed reasons

An adjustment is allowed for these reasons only:

- Physical count correction after a stock-take.
- Goods received from a supplier that were not booked automatically.
- Returned goods that passed warehouse inspection.
- Damaged, expired or lost goods that are written off.

Every request needs a written reason of at least 5 characters that names one of these causes. Vague reasons such as "fix" or "misc" are rejected by reviewers.

## System limits

A single adjustment can change stock by at most 10,000 units in either direction. The change must be a non-zero whole number. An adjustment that would make stock negative is rejected. Larger corrections must be split into several requests, each with its own explanation, so that a reviewer can check every part.

## Do not adjust for cancelled orders

When a pending order is cancelled, its reserved stock is returned automatically. Do not create a manual adjustment for it.

## Duplicate requests

The same SKU and the same quantity change cannot be pending twice. If you need a different correction, submit it with the correct quantity instead of repeating the first request.

## Write-offs

Write-offs of damaged or expired goods must be reviewed by a manager who was not involved in handling the goods. If the manager approving a request is the person who requested it, the system refuses the decision.
