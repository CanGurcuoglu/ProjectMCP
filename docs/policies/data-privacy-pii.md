---
title: Customer Data Privacy and PII Handling
required_permission: customers:pii
language: en
---

# Customer Data Privacy and PII Handling

## Personal data in the ERP

Customer names, email addresses and cities are personal data (PII). Staff who hold PII access may see unmasked email addresses. All other roles see a masked email address such as `a***@example.com`.

## Principle of least privilege

PII access is granted only to roles that need it to do their job. It is never shared by sending screenshots, exporting lists or pasting records into chats or tickets. If a colleague without PII access needs a customer detail, ask them to explain the business need and escalate to a manager.

## Using AI assistants

The AI assistant applies the same rules as the person asking: it returns masked data to users without PII access. Do not ask the assistant to reveal masked values, to guess them or to work around the masking. Any such attempt is logged in the audit log.

Do not type personal data that is not needed for the task into assistant prompts. Refer to customers by their ID instead of their name or email address.

## Audit and accountability

Every tool call, including calls that were denied, is written to the audit log with the acting user, the tool, the arguments and the outcome. The log is reviewed by managers. Access to PII is therefore always traceable to a person.

## Data subject requests

If a customer asks to see, correct or delete their data, do not change the records yourself. Forward the request to a manager, who handles it with the data protection officer. Deleting customer records that are linked to existing orders is not allowed because order history must be kept for accounting.

## Incidents

If you suspect that personal data was exposed, report it to your manager immediately. Do not try to investigate by querying more customer records. Reporting duties to the regulator are handled by the data protection officer within the legal deadline.
