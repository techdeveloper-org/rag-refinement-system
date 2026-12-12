# Data Processing Agreement (DPA)

> **DRAFT — not reviewed by counsel. Not an executable agreement in this form.**
> Placeholders in [SQUARE BRACKETS]. This is the processor-side DPA we offer customers who
> are controllers of personal data. It follows the structure of Art. 28 GDPR and the
> India DPDP Act 2023 so one document can serve both.

Between [LEGAL ENTITY NAME], [ADDRESS] ("Processor") and the customer identified in the
order form or account ("Controller").

## 1. Roles and scope

1.1 Controller determines the purposes and means of processing. Processor processes
personal data only to provide the Service described in the Terms.

1.2 Processing details:

| Item | Detail |
|---|---|
| Subject matter | Document structuring, section routing, answer generation, metering |
| Duration | The term of the subscription plus the retention periods in the Privacy Policy |
| Categories of data subjects | Controller's employees, customers and other individuals appearing in uploaded documents |
| Categories of personal data | Names, contact details, employment or case information contained in documents; account and billing data of Controller's users |
| Special categories | Not intentionally processed; Controller must not upload them unless it has a lawful basis and instructs Processor in writing |
| Purpose | Providing the Service |
| Sub-processors | Listed at [SUB-PROCESSOR URL], updated with 30 days' notice |

## 2. Processor obligations

2.1 Process personal data only on documented instructions from Controller, including
cross-border transfers where instructed.

2.2 Ensure personnel are bound by confidentiality and receive privacy training.

2.3 Implement appropriate technical and organisational measures: encryption in transit
and at rest, tenant isolation enforced in the data layer, Argon2id password hashing,
hashed API keys, audit logging of security events, least-privilege access, tested
restoration from backup.

2.4 Assist Controller with data-subject requests to the extent possible via in-product
export (`GET /v1/documents/{id}/data`) and deletion
(`DELETE /v1/documents/{id}`), and via the account settings.

2.5 Notify Controller without undue delay, and in any event within [72] hours, after
becoming aware of a personal-data breach, with the information Controller needs to meet
its own notification duties.

2.6 Assist Controller with DPIAs and prior consultations, taking into account the nature
of the processing.

2.7 At Controller's choice, delete or return personal data at the end of the agreement,
except where law requires retention (invoices, tax records).

2.8 Make available information necessary to demonstrate compliance and allow audits,
including inspections, by Controller or an auditor it mandates, on [30] days' notice and
no more than once a year (except after a breach).

## 3. Sub-processors

3.1 Controller grants general authorization for the sub-processors listed at
[SUB-PROCESSOR URL]. Processor imposes the same data-protection obligations on each
sub-processor.

3.2 Processor gives 30 days' notice of new sub-processors and Controller may object on
reasonable grounds; if unresolved, Controller may terminate the affected subscription and
receive a pro-rated refund.

## 4. International transfers

4.1 Where personal data is transferred outside India or the EEA, Processor relies on the
mechanism specified in the order form: Standard Contractual Clauses (Module 2), an
adequacy decision, or Controller's documented instruction.

4.2 Processor will not route personal data to a provider hosted in a jurisdiction
Controller has excluded. The Service enforces a per-tenant policy
(`no_third_party`) that keeps inference inside infrastructure Controller designates.

## 5. Liability and precedence

5.1 Each party's liability under this DPA is subject to the limitation-of-liability clause
in the Terms.

5.2 If this DPA conflicts with the Terms on data protection, this DPA prevails.

---

## Counsel review checklist (internal — delete before publishing)

* [ ] Confirm Module 2 SCCs are annexed, with the optional clauses selected (docking
      clause, audit, sub-processor change).
* [ ] Confirm the breach-notification window is achievable operationally (72 h requires
      on-call coverage; see the runbook).
* [ ] Confirm the audit right is not so broad that it creates an unlimited cost.
* [ ] Confirm DPDP Act terminology (Data Fiduciary / Data Processor) is used correctly and
      that the grievance-officer requirement is met.
* [ ] Confirm the "no third party" technical claim matches the implementation
      (`organizations.data_policy`, ADR-0012) before offering it contractually.
