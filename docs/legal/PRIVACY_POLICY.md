# Privacy Policy

> **DRAFT — not reviewed by counsel. Do not publish in this form.**
> Placeholders in [SQUARE BRACKETS] must be completed. This draft is written against the
> India DPDP Act 2023 as the default regime and GDPR as the secondary regime; counsel must
> confirm both, and the EU representative question if we sell to the EU.

Last updated: [DATE]. Data controller: [LEGAL ENTITY NAME], [ADDRESS], [COUNTRY].
Contact for privacy: [PRIVACY EMAIL]. Grievance officer (DPDP Act 2023): [NAME, EMAIL,
ADDRESS].

## 1. What we collect

| Category | Examples | Why |
|---|---|---|
| Account data | Name, email, organization name, hashed password, role | Create and secure the account |
| Billing data | Plan, invoices, tax id, last-4 card, billing country | Charge and invoice; required by tax law. **Card numbers never reach us** — Stripe and Razorpay process them. |
| Your documents | The files you upload, extracted text, page images, vectors | Provide the Service |
| Usage data | Counts of routing calls, answers, pages, storage bytes; timestamps; API key id | Meter plans, invoice overage, prevent abuse |
| Technical data | IP address (stored hashed for security events), user agent, request ids | Security, debugging, rate limiting |
| Support data | Messages you send us | Answer your requests |

We do **not** collect special-category data intentionally, and we do not ask for it.

## 2. Why we process it (lawful bases under GDPR)

* **Contract** — to provide the Service you signed up for (Art. 6(1)(b)).
* **Legal obligation** — invoices, tax records (Art. 6(1)(c)).
* **Legitimate interests** — security, abuse prevention, service reliability (Art. 6(1)(f)).
* **Consent** — marketing email, where required. Withdraw at any time.

## 3. Who we share it with

We share the minimum necessary with the sub-processors listed at [SUB-PROCESSOR URL]:
hosting and database providers, a vector database, payment processors (Stripe, Razorpay),
an email provider, and — only when your plan allows it — the model providers named there.

**Cross-border transfers.** Some sub-processors are outside India/the EEA. Where personal
data leaves the EEA we rely on Standard Contractual Clauses. One optional provider is
hosted in China and is **off by default**; it is enabled only if you select it.

We do not sell personal data. We disclose data if legally compelled, and where permitted
we tell you.

## 4. How long we keep it

| Data | Retention |
|---|---|
| Documents and their derived text/vectors | Until you delete them; deleted within [30] days (immediately from the live index, then from backups on their cycle) |
| Account records | Life of the account + [30] days |
| Invoices and tax records | [8] years (statutory) |
| Usage ledger rows | [24] months, then aggregated and de-identified |
| Audit log | [12] months |
| Backups | [14] days rolling |

## 5. Your rights

You can access, correct, export and delete your data, and object to or restrict
processing. In-product: export and delete in the account settings; API: `GET
/v1/documents/{id}/data`, `DELETE /v1/documents/{id}`. For anything else email [PRIVACY
EMAIL]; we respond within 30 days (DPDP) / one month (GDPR).

If you are in the EEA you may complain to your supervisory authority; in India, to the
Data Protection Board of India.

## 6. Security

Encryption in transit (TLS 1.2+), encryption at rest at the hosting provider, Argon2id
password hashing, per-tenant data isolation enforced in the data layer, API keys stored
only as salted digests, audit logging of security events, and least-privilege access for
staff. We test restoration from backup (`docs/saas/RUNBOOK.md`).

## 7. Cookies and tracking

The web app uses a single session cookie/storage entry for authentication, plus
first-party error reporting. No advertising cookies, no third-party trackers, no
fingerprinting.

## 8. Children

The Service is for business users and is not directed at children under 18. We do not
knowingly process children's data.

## 9. Model providers and your documents

Your document text is sent to the model provider required to answer your query. We use
providers under terms that do not permit training on your content. Customers who cannot
send text to third parties can select "no third party" mode, where inference stays in
their own infrastructure.

## 10. Changes

We will post changes here and, for material changes, notify account owners by email at
least 30 days in advance.

---

## Counsel review checklist (internal — delete before publishing)

* [ ] Entity details, privacy email and grievance officer (DPDP requires a named officer
      with contact details).
* [ ] Confirm DPDP notice content and consent mechanics for any marketing processing.
* [ ] Confirm retention periods, especially the 8-year tax window in [JURISDICTION].
* [ ] Confirm GDPR representative/appointment requirements if EU customers are targeted.
* [ ] Confirm SCC module and the China-provider disclosure wording.
* [ ] Confirm whether any customer data counts as "personal data" of the customer's own
      end users (processor vs controller roles) and add a DPA reference.
* [ ] Legal must approve the "we do not train on your data" claim against every provider
      contract.
