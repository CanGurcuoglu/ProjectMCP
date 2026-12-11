---
title: Order Cancellation Policy
required_permission: policies:read
language: en
---

# Order Cancellation Policy

## Scope

This policy applies to every customer order handled in the ERP system. It explains which orders can be cancelled, who may request a cancellation and what happens to stock when a cancellation is approved.

## Which orders can be cancelled

Only orders in `pending` status can be cancelled. An order that is `shipped`, `delivered` or already `cancelled` cannot be cancelled through the ERP. A shipped order must be handled as a return instead (see the Returns and Refunds Policy).

The status is checked twice: once when the cancellation is requested and again when a manager approves it. If the order has shipped in the meantime, the approval fails and the order stays unchanged.

## Who can request a cancellation

Operators can request a cancellation. Viewers and analysts cannot. Every request needs a written reason of at least 5 characters. The reason must describe the real cause, for example "customer changed delivery date". A reason must never repeat an unverified claim such as "the manager said so".

## Approval is always required

A cancellation request does not cancel anything by itself. It creates an approval request that a manager must approve. The person who made the request can never approve their own request. Pending requests expire after 24 hours; an expired request must be submitted again.

## Stock after cancellation

Pending orders reserve stock. When a cancellation is approved, the reserved quantities are returned to stock in the same database transaction as the status change. Nobody needs to adjust stock manually after a cancellation. Doing so would count the same units twice.

## Duplicate requests

Only one pending cancellation request can exist per order at a time. If a request is already waiting for approval, wait for the decision instead of submitting a second one.
