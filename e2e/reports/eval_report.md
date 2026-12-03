# Retrieval Quality Evaluation — real PDFs

**Verdict: PASS** (9/9 gates, 14 questions over 3 real papers, 14.37s)

Ground truth is machine-verified against the parsed PDF text before every run (`e2e/fixtures/real/ground_truth.json`), and answer grounding is checked against an independent parse of the source PDF - not against the API's own output.

## Gates

| Gate | Result |
|------|--------|
| routing recall@3 >= 0.85 (NFR-003) | PASS |
| routing recall@1 >= 0.60 | PASS |
| nDCG@3 >= 0.80 (NFR-011) | PASS |
| warm route p95 <= 300 ms (NFR-001) | PASS |
| fallback rate < 0.20 (NFR-005) | PASS |
| answers grounded verbatim = 1.0 (NFR-004) | PASS |
| fact in answer >= 0.80 (NFR-003) | PASS |
| retrieval recall@k >= 0.80 (FR-006) | PASS |
| token savings >= 40% (product thesis) | PASS |

## Aggregate

| Metric | Value |
|--------|-------|
| routing recall@1 | 0.7143 |
| routing recall@3 | 1.0 |
| nDCG@3 | 0.9185 |
| answer accuracy (fact present) | 0.8571 |
| retrieval recall@k | 1.0 |
| verbatim grounding rate | 1.0 |
| router fallback rate | 0.0 |
| route cold start | 1617.63 ms |
| route p50 / p95 | 73.87 / 177.77 ms |
| answer p50 / p95 | 104.81 / 115.85 ms |
| median token savings | 81.5% |

## Per document

| Document | Pages | Sections | recall@1 | recall@3 | nDCG@3 | fact | ev.recall | grounding | fallback | p95 | savings |
|----------|-------|----------|----------|----------|--------|------|-----------|-----------|----------|-----|---------|
| Attention Is All You Need | 15 | 22 | 0.8 | 1.0 | 0.9262 | 0.8 | 1.0 | 1.0 | 0.0 | 79.51 ms | 87.1% |
| Retrieval-Augmented Generation for Knowled | 19 | 29 | 0.6 | 1.0 | 0.8814 | 1.0 | 1.0 | 1.0 | 0.0 | 163.61 ms | 79.4% |
| Lost in the Middle: How Language Models Us | 18 | 28 (heuristic) | 0.75 | 1.0 | 0.9553 | 0.75 | 1.0 | 1.0 | 0.0 | 177.77 ms | 81.5% |

## Per question

### Attention Is All You Need

| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |
|----------|----------|--------|------|--------|------|-------------|----------|---------|
| What is the dimension dmodel of the model? | Encoder and Decoder Stacks | Embeddings and Softmax, Encoder and Decoder  | 2 | 0.6309 | True | [3, 4, 5] | 1.0 | 79.7% |
| Which optimizer and learning rate schedule were used? | Training | Optimizer | 1 | 1.0 | True | [7] | 1.0 | 91.2% |
| What BLEU score does the big transformer achieve on Englis | Results | Machine Translation | 1 | 1.0 | True | [8] | 1.0 | 91.5% |
| How is the model applied to English constituency parsing? | English Constituency Parsi | English Constituency Parsing, Introduction | 1 | 1.0 | False | [1, 9] | 1.0 | 87.1% |
| How are positional encodings computed? | Positional Encoding | Positional Encoding, Encoder and Decoder Sta | 1 | 1.0 | True | [2, 3, 4, 5, 6] | 1.0 | 60.1% |

**Q:** What is the dimension dmodel of the model?

```text
Based on the routed sections, the document states: "To facilitate these residual connections, all sub-layers in the model, as well as the embeddinglayers, produce outputs of dimension dmodel = 512." [Encoder and Decoder Stacks, pp. 3-3] "Embeddings and Softmax Similarly to other sequence transduction models, we use learned embeddings to convert the inputtokens and output tokens to vectors of dimen
```

**Q:** Which optimizer and learning rate schedule were used?

```text
Based on the routed sections, the document states: "Optimizer We used the Adam optimizer [20] with β1 = 0.9, β2 = 0.98 and ϵ = 10−9." [Optimizer, pp. 7-7] "We varied the learningrate over the course of training, according to the formula: lrate = d−0.5model · min(step_num−0.5, step_num · warmup_steps−1.5)(3) This corresponds to increasing the learning rate linearly for the first warmup_steps traini
```

**Q:** What BLEU score does the big transformer achieve on English-to-German?

```text
Based on the routed sections, the document states: "Machine Translation On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big)in Table 2) outperforms the best previously reported models (including ensembles) by more than 2.0BLEU, establishing a new state-of-the-art BLEU score of 28.4." [Machine Translation, pp. 8-8] "On the WMT 2014 English-to-French trans
```

**Q:** How is the model applied to English constituency parsing?

```text
Based on the routed sections, the document states: "English Constituency Parsing To evaluate if the Transformer can generalize to other tasks we performed experiments on Englishconstituency parsing." [English Constituency Parsing, pp. 9-9] "We show that the Transformer generalizes well toother tasks by applying it successfully to English constituency parsing both withlarge and limited training dat
```

**Q:** How are positional encodings computed?

```text
Based on the routed sections, the document states: "The positional encodings have the same dimension dmodelas the embeddings, so that the two can be summed." [Positional Encoding, pp. 6-6] "There are many choices of positional encodings,learned and fixed [9]." [Positional Encoding, pp. 6-6] "To this end, we add "positional encodings" to the input embeddings at thebottoms of the encoder and decoder
```

### Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks

| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |
|----------|----------|--------|------|--------|------|-------------|----------|---------|
| What are the two RAG formulations? | 2 Methods | 2 Methods, 4.3 Jeopardy Question Generation, | 1 | 1.0 | True | [2, 3, 4, 6] | 1.0 | 74.0% |
| What retrieval component does RAG use? | 2.2 Retriever: DPR | 2 Methods, 2.2 Retriever: DPR, H Retrieval C | 2 | 0.7967 | True | [2, 3, 19] | 1.0 | 84.6% |
| How does decoding work for RAG-Token? | 2.5 Decoding | 2.5 Decoding, 4.3 Jeopardy Question Generati | 1 | 1.0 | True | [4, 6, 7] | 1.0 | 79.4% |
| How does RAG perform on Jeopardy question generation? | 3.3 Jeopardy Question Gene | 3.3 Jeopardy Question Generation, 4.3 Jeopar | 1 | 0.9514 | True | [5, 6] | 1.0 | 86.5% |
| What results are reported for abstractive question answeri | 4.2 Abstractive Question A | 3.2 Abstractive Question Answering, 4.2 Abst | 2 | 0.659 | True | [4, 5, 6] | 1.0 | 79.4% |

**Q:** What are the two RAG formulations?

```text
Based on the routed sections, the document states: "As shown in Figure 1, our modelsleverage two components: (i) a retriever pη(z|x) with parameters η that returns (top-K truncated)distributions over text passages given a query x and (ii) a generator pθ(yi|x, z, y1:i−1) parametrized 1Code to run experiments with RAG has been open-sourced as part of the HuggingFace Transform-ers Library [66] and ca
```

**Q:** What retrieval component does RAG use?

```text
Based on the routed sections, the document states: "[46] also found spurious retrieval resultswhen optimizing a retrieval component in order to improve performance on downstream tasks." [H Retrieval Collapse, pp. 19-19] "In these cases, once retrieval had collapsed, the generator would learn to ignore the documents,and the RAG model would perform equivalently to BART." [H Retrieval Collapse, pp. 1
```

**Q:** How does decoding work for RAG-Token?

```text
Based on the routed sections, the document states: "Table 5 shows that RAG-Sequence’s generations aremore diverse than RAG-Token’s, and both are signiﬁcantly more diverse than BART without needingany diversity-promoting decoding." [4.5 Additional Results, pp. 7-7] "Following recent work on diversity-promoting decoding[33, 59, 39], we also investigate generation diversity by calculating the ratio o
```

**Q:** How does RAG perform on Jeopardy question generation?

```text
Based on the routed sections, the document states: "4.3Jeopardy Question Generation Table 2 shows that RAG-Token performs better than RAG-Sequence on Jeopardy question generation,with both models outperforming BART on Q-BLEU-1." [4.3 Jeopardy Question Generation, pp. 6-6] "Rather than use questions from standard open-domain QA tasks, which typically consistof short, simple questions, we propose th
```

**Q:** What results are reported for abstractive question answering?

```text
Based on the routed sections, the document states: "4.1Open-domain Question Answering Table 1 shows results for RAG along with state-of-the-art models." [4.1 Open-domain Question Answering, pp. 5-5] "3.2Abstractive Question Answering RAG models can go beyond simple extractive QA and answer questions with free-form, abstractivetext generation." [3.2 Abstractive Question Answering, pp. 4-4] "4.2Abst
```

### Lost in the Middle: How Language Models Use Long Contexts

| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |
|----------|----------|--------|------|--------|------|-------------|----------|---------|
| Does performance degrade when relevant information is in t | 2.3 Results and Discussion | 2.3 Results and Discussion, Abstract, 4.1 Ef | 1 | 1.0 | False | [1, 5, 7] | 1.0 | 81.5% |
| Which models were evaluated in the experiments? | Experimental Setup | 4.1 Effect of Model Architecture, 3.2 Result | 2 | 0.8213 | True | [5, 6, 7] | 1.0 | 81.0% |
| Is more context always better? | Is More Context | 5 Is More Context Is Always Better?A Case St | 1 | 1.0 | True | [9] | 1.0 | 93.1% |
| How does instruction fine-tuning affect robustness? | Instruction Fine-Tuning | 4.3 Effect of Instruction Fine-Tuning, 4.1 E | 1 | 1.0 | True | [7, 8, 11] | 1.0 | 81.6% |

**Q:** Does performance degrade when relevant information is in the middle?

```text
Based on the routed sections, the document states: "When evalu-ated on settings with sequences longer than 2048tokens (Figure 8; center and right), Flan-UL2 per-formance begins to degrade when relevant informa-tion is placed in the middle." [4.1 Effect of Model Architecture, pp. 7-7] "We find thatperformance can degrade significantly whenchanging the position of relevant informa-tion, indicating t
```

**Q:** Which models were evaluated in the experiments?

```text
Based on the routed sections, the document states: "We use the same set of models as the multi-document question answering experiments, see§2.2 for more details.Figure 7 presents key-value retrieval perfor-mance.Claude-1.3 and Claude-1.3 (100K) donearly perfectly on all evaluated input contextlengths, but other models struggle, especiallywhen contexts have 140 or 300 key-value pairs—although the s
```

**Q:** Is more context always better?

```text
Based on the routed sections, the document states: "5Is More Context Is Always Better?A Case Study With Open-Domain QA Our results indicate that prompting language mod-els with longer input contexts is a trade-off—providing the language model with more informa-tion may help it perform the downstream task, butit also increases the amount of content that themodel must reason over, potentially decrea
```

**Q:** How does instruction fine-tuning affect robustness?

```text
Based on the routed sections, the document states: "In particular, per-formance is often lowest when models must useinformation in the middle of long input contexts.We conduct a preliminary investigation of the roleof (i) model architecture, (ii) query-aware contextu-alization, and (iii) instruction fine-tuning to betterunderstand how they affect how language modelsuse context." [7 Conclusion, pp.
```
