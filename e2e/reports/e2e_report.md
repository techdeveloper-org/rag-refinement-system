# End-to-End Verification Report

- **Verdict:** PASS (12/12 checks)
- **Target:** http://127.0.0.1:8000
- **Duration:** 11.62s
- **Document:** `doc_81d80be1e5e75251819f53df3e57b781`

## Checks

| Check | Result | Detail |
|-------|--------|--------|
| liveness | PASS | GET /health -> 200 |
| readiness (authenticated) | PASS | GET /ready -> 200 {'status': 'ready', 'dependencies': {'postgres': 'up', 'qdrant': 'up'}} |
| ingest PDF (parse->TOC->chunk->embed->index) | PASS | POST /v1/documents -> 201 doc_id=doc_81d80be1e5e75251819f53df3e57b781 in 1124.3 ms |
| TOC extracted with page ranges | PASS | 7 sections: ['Table of Contents', '1. Introduction and Company Overview', '2. Expense Reimbursement Policy']... |
| document + TOC readable from Postgres (structure store) | PASS | GET /v1/documents/doc_81d80be1e5e75251819f53df3e57b781 -> 200, GET /v1/documents/doc_81d80be1e5e75251819f53df3e57b781/toc -> 200, 7 sections persisted |
| routing hits ground-truth section | PASS | 4/4 ground-truth queries routed to the right section |
| answers grounded in retrieved text (fact + citation) | PASS | 4/4 answers contained the ground-truth fact from the routed section, with matching citation |
| SSE token streaming then final event | PASS | 187 token frames streamed across 4 answers |
| tenant isolation (IDOR guard) | PASS | tenant B GET /v1/documents/doc_81d80be1e5e75251819f53df3e57b781 -> 404 (expected 404) |
| tenant isolation on /v1/answer | PASS | tenant B POST /v1/answer -> 404 (expected 404) |
| re-upload is idempotent (content hash) | PASS | second upload -> 200, doc_id unchanged, deduplicated=True |
| unauthenticated request rejected | PASS | POST /v1/route without credentials -> 401 (expected 401) |

## Routed sections

| Query | Expected | Routed | Confidence | Hit |
|-------|----------|--------|------------|-----|
| What is the mileage reimbursement rate for business travel? | Expense Reimbursement | ['2. Expense Reimbursement Policy'] | [0.55] | True |
| How many days of paid annual leave do full-time employees get? | Leave and Working Hours | ['4. Leave and Working Hours'] | [0.8994] | True |
| How quickly must a security incident be reported? | Information Security | ['3. Information Security and Data Protection'] | [0.55] | True |
| How many days per week may employees work remotely? | Remote Work | ['5. Remote Work and Equipment'] | [1.0] | True |

## Grounded answers

### What is the mileage reimbursement rate for business travel?

- Tokens streamed: 43
- Expected fact present: True (`0.42`)
- Citation matches routed section: True
- Evidence passages: [{'section_title': '2. Expense Reimbursement Policy', 'page': 3, 'chars': 1019}]

```text
Based on the routed sections, the document states: "The standard mileage reimbursement rate is 0.42 USD per kilometre for approved business travel." [2. Expense Reimbursement Policy, pp. 3-3] "A: Expense Reimbursement Policy Employees must submit expense claims within 30 calendar days of the expense date." [2. Expense Reimbursement Policy, pp. 3-3] "A: Expense Reimbursement Policy Employees must submit expense claims within 30 calendar days of the expense date." [2. Expense Reimbursement Policy, pp. 3-3] "A: Expense Reimbursement Policy Employees must submit expense claims within 30 calendar days of the expense date." [2. Expense Reimbursement Policy, pp. 3-3] "Expense Reimbursement Policy Employees must submit expense claims within 30 calendar days of the expense date." [2. Expense Reimbursement Policy, pp. 3-3] "Expense Reimbursement Policy?" [2. Expense Reimbursement Policy, pp. 3-3] All statements above are extracted verbatim from the retrieved sections; no content outside the routed scope was used.
```

### How many days of paid annual leave do full-time employees get?

- Tokens streamed: 50
- Expected fact present: True (`24 days`)
- Citation matches routed section: True
- Evidence passages: [{'section_title': '4. Leave and Working Hours', 'page': 5, 'chars': 1077}]

```text
Based on the routed sections, the document states: "A: Leave and Working Hours Full-time employees receive 24 days of paid annual leave each calendar year, accruing 2 days per completed month of service." [4. Leave and Working Hours, pp. 5-5] "A: Leave and Working Hours Full-time employees receive 24 days of paid annual leave each calendar year, accruing 2 days per completed month of service." [4. Leave and Working Hours, pp. 5-5] "A: Leave and Working Hours Full-time employees receive 24 days of paid annual leave each calendar year, accruing 2 days per completed month of service." [4. Leave and Working Hours, pp. 5-5] "Leave and Working Hours Full-time employees receive 24 days of paid annual leave each calendar year, accruing 2 days per completed month of service." [4. Leave and Working Hours, pp. 5-5] "Sick leave is uncapped but requires a medical certificate for absences longer than 3 consecutive working days." [4. Leave and Working Hours, pp. 5-5] "Q: What does the document say about employees in 4." [4. Leave and Working Hours, pp. 5-5] All statements above are extracted verbatim from the retrieved sections; no content outside the routed scope was used.
```

### How quickly must a security incident be reported?

- Tokens streamed: 54
- Expected fact present: True (`1 hour`)
- Citation matches routed section: True
- Evidence passages: [{'section_title': '3. Information Security and Data Protection', 'page': 4, 'chars': 1164}]

```text
Based on the routed sections, the document states: "Security incidents must be reported to security@acme.example within 1 hour of discovery; the on-call engineer acknowledges within 15 minutes." [3. Information Security and Data Protection, pp. 4-4] "A: Information Security and Data Protection All laptops must use full-disk encryption and a screen lock that engages after 5 minutes of inactivity." [3. Information Security and Data Protection, pp. 4-4] "A: Information Security and Data Protection All laptops must use full-disk encryption and a screen lock that engages after 5 minutes of inactivity." [3. Information Security and Data Protection, pp. 4-4] "A: Information Security and Data Protection All laptops must use full-disk encryption and a screen lock that engages after 5 minutes of inactivity." [3. Information Security and Data Protection, pp. 4-4] "Information Security and Data Protection All laptops must use full-disk encryption and a screen lock that engages after 5 minutes of inactivity." [3. Information Security and Data Protection, pp. 4-4] "Information Security and Data Protection?" [3. Information Security and Data Protection, pp. 4-4] All statements above are extracted
```

### How many days per week may employees work remotely?

- Tokens streamed: 40
- Expected fact present: True (`3 days per week`)
- Citation matches routed section: True
- Evidence passages: [{'section_title': '5. Remote Work and Equipment', 'page': 6, 'chars': 912}]

```text
Based on the routed sections, the document states: "A: Remote Work and Equipment Employees may work remotely up to 3 days per week with manager approval." [5. Remote Work and Equipment, pp. 6-6] "A: Remote Work and Equipment Employees may work remotely up to 3 days per week with manager approval." [5. Remote Work and Equipment, pp. 6-6] "A: Remote Work and Equipment Employees may work remotely up to 3 days per week with manager approval." [5. Remote Work and Equipment, pp. 6-6] "Remote Work and Equipment Employees may work remotely up to 3 days per week with manager approval." [5. Remote Work and Equipment, pp. 6-6] "Remote workers must attend at least one in-office week per quarter for team planning." [5. Remote Work and Equipment, pp. 6-6] "Q: What does the document say about days in 5." [5. Remote Work and Equipment, pp. 6-6] All statements above are extracted verbatim from the retrieved sections; no content outside the routed scope was used.
```
