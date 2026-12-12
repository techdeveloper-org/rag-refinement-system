# Ground-truth audit — all split

Sample: 70 of 697 generated cases (10%, seed 20260212); documents available on disk 123, missing 9.

Checks per case: the anchor snippet occurs on the expected page (normalised whitespace/case); expected pages are inside the document; each expected section id exists in the TOC and its page range contains the anchor page.

**Not checked here:** whether the question is *semantically* answerable from that section only (that needs a model, which STEP 5 is not allowed to spend on). The anchor-snippet check is the machine-checkable half of the claim.

## Documents missing from the cache (not audited)

- `gov-cbic-gst-faq`
- `gov-dpdp-act`
- `gov-epa-air`
- `gov-faa-phak`
- `gov-us-census-method`
- `gov-uspto-mpep`
- `sec-aapl-10k`
- `wiki-es-energia`
- `wiki-hi-bharat`

## Result

- sampled cases: 70
- passed: 69
- failed: 1

## Failed samples (dropped from tuning; listed for spot-checking)

- `arxiv-flan-07`: anchor page 35 outside section sec_021bb689499e0 (38-41)

## Sample ids

- `arxiv-1905-02304v1-03`
- `arxiv-2008-06265v1-06`
- `arxiv-videopoet-06`
- `arxiv-2012-12308v1-03`
- `arxiv-bert-05`
- `arxiv-videopoet-02`
- `arxiv-1904-12059v1-02`
- `arxiv-2012-13293v1-05`
- `arxiv-1905-02304v1-02`
- `arxiv-2012-13115v1-02`
- `arxiv-1905-02845v1-01`
- `arxiv-1904-07973v1-02`
- `eu-gdpr-en-06`
- `arxiv-2012-13115v1-04`
- `arxiv-2012-11400v2-05`
- `arxiv-2012-12142v1-01`
- `arxiv-1905-03061v1-02`
- `arxiv-2012-11378v1-06`
- `arxiv-flan-07`
- `arxiv-2008-06265v1-03`
- `arxiv-bert-04`
- `arxiv-2006-04658v1-02`
- `arxiv-1904-08050v1-05`
- `arxiv-vit-04`
- `arxiv-2008-02581v1-04`
- `arxiv-2012-11541v1-05`
- `arxiv-treeofthoughts-02`
- `arxiv-2007-11388v1-06`
- `gov-nist-csf-01`
- `arxiv-1905-02872v4-06`
- `arxiv-1905-02898v1-02`
- `arxiv-2012-11723v1-01`
- `gov-nist-sp800-63b-05`
- `arxiv-1905-03519v1-03`
- `arxiv-1904-07962v1-01`
- `arxiv-2012-13718v1-04`
- `arxiv-1904-07963v1-06`
- `arxiv-2012-13190v2-05`
- `arxiv-1904-07956v3-04`
- `arxiv-2006-04658v1-04`
- `arxiv-longformer-01`
- `arxiv-evm-01`
- `gov-cfr-title21-01`
- `arxiv-2012-11333v1-02`
- `arxiv-2012-13293v1-01`
- `arxiv-2005-14442v1-02`
- `arxiv-gpt4tech-05`
- `arxiv-2012-11378v1-04`
- `arxiv-1905-03519v1-06`
- `eu-gdpr-en-05`
- `arxiv-1905-03273v1-06`
- `arxiv-1904-08223v1-01`
- `arxiv-2012-13190v2-04`
- `arxiv-2007-15265v1-03`
- `arxiv-videopoet-04`
- `arxiv-2012-13552v1-04`
- `arxiv-2006-07911v1-05`
- `arxiv-bert-02`
- `arxiv-2012-11333v1-03`
- `arxiv-2012-12139v1-01`
- `arxiv-2012-13146v1-01`
- `arxiv-bert-06`
- `arxiv-2012-13096v1-05`
- `arxiv-1905-02898v1-01`
- `arxiv-2012-11066v2-03`
- `arxiv-2012-10056v1-03`
- `arxiv-mixtral-03`
- `arxiv-evm-04`
- `arxiv-2012-11723v1-02`
- `arxiv-vit-06`
