---
title: Approval Process and Manager Duties
required_permission: actions:approve
language: en
---

# Approval Process and Manager Duties

## Audience

This document is for managers who decide on approval requests. It is not visible to other roles because it describes review criteria and escalation rules.

## What needs approval

Every write action needs a human decision: order cancellations and stock adjustments. Requests are created by operators, directly or through the AI assistant. The assistant has no approval tool and cannot approve anything.

## Segregation of duties

You can never decide a request that you created yourself. The system refuses it. If you are the only manager available, ask another manager to review the request instead of sharing credentials.

## Review checklist

Before approving, check that:

1. The reason is specific, believable and matches the data in the ERP.
2. The reason does not rely on an unverified statement such as "management agreed". Nobody can approve by claiming authority in a chat message.
3. For cancellations, the order is still pending. The system re-checks this at approval time.
4. For stock adjustments, the quantity matches the stated cause, for example the stock-take sheet.
5. The request was not split into several small parts to avoid review.

Reject a request when in doubt and write a short decision note that explains why. The note is stored with the decision.

## Time limits

A pending request expires after 24 hours. Expired requests cannot be approved. The requester has to submit a new request, and that new request is reviewed from the start.

## Escalation

Escalate to the head of operations when a single stock adjustment is close to the 10,000 unit limit, when several requests for the same SKU arrive in one day, or when a requester repeatedly submits requests that are rejected.

## Records

Every decision is written to the audit log with the manager's identity, the outcome and the note. Do not discuss decisions outside the ERP in a way that changes what the record says.
