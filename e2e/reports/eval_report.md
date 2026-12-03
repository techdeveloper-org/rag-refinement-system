# Retrieval Quality Evaluation — real PDFs

**Verdict: FAIL** (6/9 gates, 14 questions over 3 real papers, 11.8s)

Ground truth is machine-verified against the parsed PDF text before every run (`e2e/fixtures/real/ground_truth.json`), and answer grounding is checked against an independent parse of the source PDF - not against the API's own output.

## Gates

| Gate | Result |
|------|--------|
| routing recall@3 >= 0.85 (NFR-003) | FAIL |
| routing recall@1 >= 0.60 | PASS |
| nDCG@3 >= 0.80 (NFR-011) | PASS |
| warm route p95 <= 300 ms (NFR-001) | PASS |
| fallback rate < 0.20 (NFR-005) | PASS |
| answers grounded verbatim = 1.0 (NFR-004) | PASS |
| fact in answer >= 0.80 (NFR-003) | FAIL |
| retrieval recall@k >= 0.80 (FR-006) | FAIL |
| token savings >= 40% (product thesis) | PASS |

## Aggregate

| Metric | Value |
|--------|-------|
| routing recall@1 | 0.6429 |
| routing recall@3 | 0.7857 |
| nDCG@3 | 0.8515 |
| answer accuracy (fact present) | 0.7857 |
| retrieval recall@k | 0.7143 |
| verbatim grounding rate | 1.0 |
| router fallback rate | 0.0 |
| route cold start | 3005.46 ms |
| route p50 / p95 | 24.4 / 54.09 ms |
| answer p50 / p95 | 45.95 / 96.47 ms |
| median token savings | 86.2% |

## Per document

| Document | Pages | Sections | recall@1 | recall@3 | nDCG@3 | fact | ev.recall | grounding | fallback | p95 | savings |
|----------|-------|----------|----------|----------|--------|------|-----------|-----------|----------|-----|---------|
| Attention Is All You Need | 15 | 9 | 1.0 | 1.0 | 1.0 | 0.8 | 1.0 | 1.0 | 0.0 | 26.13 ms | 86.2% |
| Retrieval-Augmented Generation for Knowled | 19 | 12 | 0.4 | 0.8 | 0.658 | 0.6 | 0.6 | 1.0 | 0.0 | 54.09 ms | 84.6% |
| Lost in the Middle: How Language Models Us | 18 | 9 (heuristic) | 0.5 | 0.5 | 0.9077 | 1.0 | 0.5 | 1.0 | 0.0 | 44.57 ms | 86.7% |

## Per question

### Attention Is All You Need

| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |
|----------|----------|--------|------|--------|------|-------------|----------|---------|
| What is the dimension dmodel of the model? | Encoder and Decoder Stacks | Encoder and Decoder Stacks, Applications of  | 1 | 1.0 | True | [3, 5, 9] | 1.0 | 79.8% |
| Which optimizer and learning rate schedule were used? | Training | Training | 1 | 1.0 | False | [7] | 1.0 | 91.2% |
| What BLEU score does the big transformer achieve on Englis | Results | Results | 1 | 1.0 | True | [8] | 1.0 | 91.5% |
| How is the model applied to English constituency parsing? | English Constituency Parsi | English Constituency Parsing, Conclusion | 1 | 1.0 | True | [9, 10] | 1.0 | 86.2% |
| How are positional encodings computed? | Positional Encoding | Positional Encoding, English Constituency Pa | 1 | 1.0 | True | [6, 9] | 1.0 | 84.5% |

**Q:** What is the dimension dmodel of the model?

```text
Based on the routed sections, the document states: "To facilitate these residual connections, all sub-layers in the model, as well as the embeddinglayers, produce outputs of dimension dmodel = 512." [Encoder and Decoder Stacks, pp. 3-3] "Due to the reduced dimension of each head, the total computational costis similar to that of single-head attention with full dimensionality." [Applications of Att
```

**Q:** Which optimizer and learning rate schedule were used?

```text
Based on the routed sections, the document states: "For English-French, we used" [Training, pp. 7-7] "length n is smaller than the representation dimensionality d, which is most often the case withsentence representations used by state-of-the-art models in machine translations, such as word-piece[38] and byte-pair [31] representations." [Training, pp. 7-7] All statements above are extracted verbat
```

**Q:** What BLEU score does the big transformer achieve on English-to-German?

```text
Based on the routed sections, the document states: "6Results 6.1Machine Translation On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big)in Table 2) outperforms the best previously reported models (including ensembles) by more than 2.0BLEU, establishing a new state-of-the-art BLEU score of 28.4." [Results, pp. 8-8] "Table 2: The Transformer achieves bette
```

**Q:** How is the model applied to English constituency parsing?

```text
Based on the routed sections, the document states: "Table 4: The Transformer generalizes well to English constituency parsing (Results are on Section 23of WSJ) ParserTrainingWSJ 23 F1Vinyals & Kaiser el al." [Conclusion, pp. 10-15] "6.3English Constituency Parsing To evaluate if the Transformer can generalize to other tasks we performed experiments on Englishconstituency parsing." [English Constit
```

**Q:** How are positional encodings computed?

```text
Based on the routed sections, the document states: "The positional encodings have the same dimension dmodelas the embeddings, so that the two can be summed." [Positional Encoding, pp. 6-6] "There are many choices of positional encodings,learned and fixed [9]." [Positional Encoding, pp. 6-6] "To this end, we add "positional encodings" to the input embeddings at thebottoms of the encoder and decoder
```

### Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks

| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |
|----------|----------|--------|------|--------|------|-------------|----------|---------|
| What are the two RAG formulations? | 2 Methods | 1 Introduction | None | 0.0 | False | [1] | 1.0 | 95.8% |
| What retrieval component does RAG use? | 2.1 Models | H Retrieval Collapse, 2.1 Models, 2 Methods | 2 | 0.659 | False | [2, 3, 19] | 1.0 | 84.6% |
| How does decoding work for RAG-Token? | 2.5 Decoding | A Implementation Details, 2.5 Decoding, 5 Re | 2 | 0.6309 | True | [17] | 1.0 | 96.0% |
| How does RAG perform on Jeopardy question generation? | 3.3 Jeopardy Question Gene | 3.3 Jeopardy Question Generation, 4.2 Abstra | 1 | 1.0 | True | [5, 6, 17] | 1.0 | 82.5% |
| What results are reported for abstractive question answeri | 4.2 Abstractive Question A | 4.2 Abstractive Question Answering, 3.3 Jeop | 1 | 1.0 | True | [5, 6, 18] | 1.0 | 79.3% |

**Q:** What are the two RAG formulations?

```text
Based on the routed sections, the document states: "We com-pare two RAG formulations, one which conditions on the same retrieved passagesacross the whole generated sequence, and another which can use different passagesper token." [1 Introduction, pp. 1-1] "For language generation tasks, we ﬁnd that RAG models generatemore speciﬁc, diverse and factual language than a state-of-the-art parametric-onl
```

**Q:** What retrieval component does RAG use?

```text
Based on the routed sections, the document states: "[46] also found spurious retrieval resultswhen optimizing a retrieval component in order to improve performance on downstream tasks." [H Retrieval Collapse, pp. 19-19] "In these cases, once retrieval had collapsed, the generator would learn to ignore the documents,and the RAG model would perform equivalently to BART." [H Retrieval Collapse, pp. 1
```

**Q:** How does decoding work for RAG-Token?

```text
Based on the routed sections, the document states: "Appendices for Retrieval-Augmented Generation forKnowledge-Intensive NLP Tasks AImplementation Details For Open-domain QA we report test numbers using 15 retrieved documents for RAG-Token models.For RAG-Sequence models, we report test results using 50 retrieved documents, and we use theThorough Decoding approach since answers are generally short.
```

**Q:** How does RAG perform on Jeopardy question generation?

```text
Based on the routed sections, the document states: "4.3Jeopardy Question Generation Table 2 shows that RAG-Token performs better than RAG-Sequence on Jeopardy question generation,with both models outperforming BART on Q-BLEU-1." [4.2 Abstractive Question Answering, pp. 6-6] "For Open-MSMarco and Jeopardy question generation,we report test numbers using ten retrieved documents for both RAG-Token an
```

**Q:** What results are reported for abstractive question answering?

```text
Based on the routed sections, the document states: "4.2Abstractive Question Answering As shown in Table 2, RAG-Sequence outperforms BART on Open MS-MARCO NLG by 2.6 Bleupoints and 2.6 Rouge-L points." [4.2 Abstractive Question Answering, pp. 6-6] "MSMARCO as an open-domain abstractive QA task." [3.3 Jeopardy Question Generation, pp. 5-5] "4.4Fact Veriﬁcation Table 2 shows our results on FEVER." [4
```

### Lost in the Middle: How Language Models Use Long Contexts

| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |
|----------|----------|--------|------|--------|------|-------------|----------|---------|
| Does performance degrade when relevant information is in t | Results and Discussion | Abstract, 3.1Experimental Setup, AAmbiguity  | None | 0.6309 | True | [1, 6, 14] | 1.0 | 82.8% |
| Which models were evaluated in the experiments? | Experimental Setup | 2.3Results and Discussion, GFull Multi-Docum | None | 1.0 | True | [5, 8, 18] | 1.0 | 85.8% |
| Is more context always better? | Is More Context | 5Is More Context Is Always Better?A Case Stu | 1 | 1.0 | True | [1, 9] | 1.0 | 87.6% |
| How does instruction fine-tuning affect robustness? | Instruction Fine-Tuning | 4.3Effect of Instruction Fine-Tuning | 1 | 1.0 | True | [8] | 1.0 | 94.3% |

**Q:** Does performance degrade when relevant information is in the middle?

```text
Based on the routed sections, the document states: "Although some models showperfect accuracy on this synthetic task (e.g., Claude-1.3 and Claude-1.3 (100K)), we see again that performance isoften highest when relevant information is occurs at the very start or end of the context, and rapidly degrades whenmodels must retrieve from the middle of the input context." [3.1Experimental Setup, pp. 6-7] 
```

**Q:** Which models were evaluated in the experiments?

```text
Based on the routed sections, the document states: "1st5th10thPosition of Document with the Answer 50 55 60 65 70 Accuracy 10 Total Retrieved Documents (~2K tokens) 1st5th10th15th20thPosition of Document with the Answer 50 55 60 65 70 Accuracy 20 Total Retrieved Documents (~4K tokens) 1st5th10th15th20th25th30thPosition of Document with the Answer 50 55 60 65 70 Accuracy 30 Total Retrieved Document
```

**Q:** Is more context always better?

```text
Based on the routed sections, the document states: "These results, coupled with theobservation that models are often better at retriev-ing and using information at the start or end ofthe input contexts, suggest that effective rerank-ing of retrieved documents (pushing relevant infor-mation closer to the start of the input context) orranked list truncation (retrieving fewer documentswhen appropriat
```

**Q:** How does instruction fine-tuning affect robustness?

```text
Based on the routed sections, the document states: "1st5th10th15th20thPosition of Document with the Answer 50 60 70 80 Accuracy 20 Total Retrieved Documents (~4K tokens, query-aware contextualization) claude-1.3claude-1.3-100kgpt-3.5-turbo-0613 gpt-3.5-turbo-16k-0613mpt-30b-instructlongchat-13b-16k Figure 9: Query-aware contextualization (placing thequery before and after the documents) does not s
```
