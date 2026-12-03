# Retrieval Quality Evaluation — real PDFs

**Verdict: PASS** (9/9 gates, 14 questions over 3 real papers, 12.97s)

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
| nDCG@3 | 0.8742 |
| answer accuracy (fact present) | 0.8571 |
| retrieval recall@k | 1.0 |
| verbatim grounding rate | 1.0 |
| router fallback rate | 0.0 |
| route cold start | 89.17 ms |
| route p50 / p95 | 92.25 / 235.62 ms |
| answer p50 / p95 | 206.19 / 229.38 ms |
| median token savings | 81.7% |

## Per document

| Document | Pages | Sections | recall@1 | recall@3 | nDCG@3 | fact | ev.recall | grounding | fallback | p95 | savings |
|----------|-------|----------|----------|----------|--------|------|-----------|-----------|----------|-----|---------|
| Attention Is All You Need | 15 | 22 | 0.8 | 1.0 | 0.8839 | 1.0 | 1.0 | 1.0 | 0.0 | 65.69 ms | 91.2% |
| Retrieval-Augmented Generation for Knowled | 19 | 29 | 0.8 | 1.0 | 0.9124 | 0.8 | 1.0 | 1.0 | 0.0 | 235.62 ms | 79.5% |
| Lost in the Middle: How Language Models Us | 18 | 27 (heuristic) | 0.5 | 1.0 | 0.8145 | 0.75 | 1.0 | 1.0 | 0.0 | 207.42 ms | 81.7% |

## Per question

### Attention Is All You Need

| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |
|----------|----------|--------|------|--------|------|-------------|----------|---------|
| What is the dimension dmodel of the model? | Encoder and Decoder Stacks | Embeddings and Softmax, Positional Encoding, | 3 | 0.5 | True | [3, 4, 5, 6] | 1.0 | 71.1% |
| Which optimizer and learning rate schedule were used? | Training | Optimizer | 1 | 1.0 | True | [7] | 1.0 | 91.5% |
| What BLEU score does the big transformer achieve on Englis | Results | Machine Translation | 1 | 1.0 | True | [8] | 1.0 | 91.2% |
| How is the model applied to English constituency parsing? | English Constituency Parsi | English Constituency Parsing | 1 | 1.0 | True | [9] | 1.0 | 91.9% |
| How are positional encodings computed? | Positional Encoding | Positional Encoding, Encoder and Decoder Sta | 1 | 0.9197 | True | [3, 4, 5, 6] | 1.0 | 71.1% |

**Q:** What is the dimension dmodel of the model?

```text
Based on the routed sections, the document states: "To facilitate these residual connections, all sub-layers in the model, as well as the embedding layers, produce outputs of dimension dmodel = 512." [Encoder and Decoder Stacks, pp. 3-3] "Embeddings and Softmax Similarly to other sequence transduction models, we use learned embeddings to convert the input tokens and output tokens to vectors of dim
```

**Q:** Which optimizer and learning rate schedule were used?

```text
Based on the routed sections, the document states: "We varied the learning rate over the course of training, according to the formula: lrate = d−0.5 model · min(step_num−0.5, step_num · warmup_steps−1.5) (3) This corresponds to increasing the learning rate linearly for the first warmup_steps training steps, and decreasing it thereafter proportionally to the inverse square root of the step number."
```

**Q:** What BLEU score does the big transformer achieve on English-to-German?

```text
Based on the routed sections, the document states: "Machine Translation On the WMT 2014 English-to-German translation task, the big transformer model (Transformer (big) in Table 2) outperforms the best previously reported models (including ensembles) by more than 2.0 BLEU, establishing a new state-of-the-art BLEU score of 28.4." [Machine Translation, pp. 8-8] "On the WMT 2014 English-to-French tra
```

**Q:** How is the model applied to English constituency parsing?

```text
Based on the routed sections, the document states: "English Constituency Parsing To evaluate if the Transformer can generalize to other tasks we performed experiments on English constituency parsing." [English Constituency Parsing, pp. 9-9] "We performed only a small number of experiments to select the dropout, both attention and residual (section 5.4), learning rates and beam size on the Section 
```

**Q:** How are positional encodings computed?

```text
Based on the routed sections, the document states: "The positional encodings have the same dimension dmodel as the embeddings, so that the two can be summed." [Positional Encoding, pp. 6-6] "There are many choices of positional encodings, learned and fixed [9]." [Positional Encoding, pp. 6-6] "To this end, we add "positional encodings" to the input embeddings at the bottoms of the encoder and deco
```

### Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks

| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |
|----------|----------|--------|------|--------|------|-------------|----------|---------|
| What are the two RAG formulations? | 2 Methods | 2 Methods, 3.3 Jeopardy Question Generation, | 1 | 1.0 | True | [2, 3, 4, 5, 6] | 1.0 | 67.2% |
| What retrieval component does RAG use? | 2.2 Retriever: DPR | 2.2 Retriever: DPR, 2 Methods, 2.3 Generator | 1 | 0.9514 | True | [2, 3] | 1.0 | 87.6% |
| How does decoding work for RAG-Token? | 2.5 Decoding | 2.5 Decoding, 4.5 Additional Results, 4.3 Je | 1 | 1.0 | False | [4, 6, 7] | 1.0 | 79.4% |
| How does RAG perform on Jeopardy question generation? | 3.3 Jeopardy Question Gene | 3.3 Jeopardy Question Generation, 4.3 Jeopar | 1 | 0.9514 | True | [5, 6] | 1.0 | 86.4% |
| What results are reported for abstractive question answeri | 4.2 Abstractive Question A | 3.2 Abstractive Question Answering, 4.2 Abst | 2 | 0.659 | True | [4, 5, 6] | 1.0 | 79.5% |

**Q:** What are the two RAG formulations?

```text
Based on the routed sections, the document states: "As shown in Figure 1, our models leverage two components: (i) a retriever pη(z|x) with parameters η that returns (top-K truncated) distributions over text passages given a query x and (ii) a generator pθ(yi|x, z, y1:i−1) parametrized 1Code to run experiments with RAG has been open-sourced as part of the HuggingFace Transform- ers Library [66] and
```

**Q:** What retrieval component does RAG use?

```text
Based on the routed sections, the document states: "2.2 Retriever: DPR The retrieval component pη(z|x) is based on DPR [26]." [2.2 Retriever: DPR, pp. 3-3] "2 Methods We explore RAG models, which use the input sequence x to retrieve text documents z and use them as additional context when generating the target sequence y." [2 Methods, pp. 2-2] "2.3 Generator: BART The generator component pθ(yi|x, 
```

**Q:** How does decoding work for RAG-Token?

```text
Based on the routed sections, the document states: "2.5 Decoding At test time, RAG-Sequence and RAG-Token require different ways to approximate arg maxy p(y|x)." [2.5 Decoding, pp. 4-4] "Following recent work on diversity-promoting decoding [33, 59, 39], we also investigate generation diversity by calculating the ratio of distinct ngrams to total ngrams generated by different models." [4.5 Additio
```

**Q:** How does RAG perform on Jeopardy question generation?

```text
Based on the routed sections, the document states: "3.3 Jeopardy Question Generation To evaluate RAG’s generation abilities in a non-QA setting, we study open-domain question gen- eration." [3.3 Jeopardy Question Generation, pp. 5-5] "4.3 Jeopardy Question Generation Table 2 shows that RAG-Token performs better than RAG-Sequence on Jeopardy question generation, with both models outperforming BART 
```

**Q:** What results are reported for abstractive question answering?

```text
Based on the routed sections, the document states: "3.2 Abstractive Question Answering RAG models can go beyond simple extractive QA and answer questions with free-form, abstractive text generation." [3.2 Abstractive Question Answering, pp. 4-4] "4.1 Open-domain Question Answering Table 1 shows results for RAG along with state-of-the-art models." [4.1 Open-domain Question Answering, pp. 5-5] "4.2 
```

### Lost in the Middle: How Language Models Use Long Contexts

| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |
|----------|----------|--------|------|--------|------|-------------|----------|---------|
| Does performance degrade when relevant information is in t | 2.3 Results and Discussion | 2 Multi-Document Question Answering, 4.1 Eff | 3 | 0.5 | True | [3, 5, 7] | 1.0 | 79.3% |
| Which models were evaluated in the experiments? | Experimental Setup | 4.1 Effect of Model Architecture, 2.3 Result | 3 | 0.7579 | False | [5, 6, 7] | 1.0 | 81.4% |
| Is more context always better? | Is More Context | 5 Is More Context Is Always Better? A Case S | 1 | 1.0 | True | [9] | 1.0 | 93.2% |
| How does instruction fine-tuning affect robustness? | Instruction Fine-Tuning | 4.3 Effect of Instruction Fine-Tuning, 4.1 E | 1 | 1.0 | True | [4, 7, 8] | 1.0 | 82.0% |

**Q:** Does performance degrade when relevant information is in the middle?

```text
Based on the routed sections, the document states: "Flan-T5-XXL shows a similar trend, where longer input contexts result in a greater performance degradation when placing relevant information in the middle of the input con- text." [4.1 Effect of Model Architecture, pp. 7-7] "shaped performance curve—models are often much better at using relevant information that occurs at the very beginning (prim
```

**Q:** Which models were evaluated in the experiments?

```text
Based on the routed sections, the document states: "4.1 Effect of Model Architecture The open models we evaluated are all decoder-only models—at each timestep, they may only attend to prior tokens." [4.1 Effect of Model Architecture, pp. 7-7] "6We also evaluate GPT-4 (8K) on a subset of multi- document QA experiments, finding similar results and trends as other models (though GPT-4 has higher abso
```

**Q:** Is more context always better?

```text
Based on the routed sections, the document states: "5 Is More Context Is Always Better?" [5 Is More Context Is Always Better? A Case Study With Open-Domain QA, pp. 9-9] "The answer to this question is ultimately downstream task-specific since it de- pends on the marginal value of the added context and the model’s ability to effectively use long input contexts, but we perform a case study with open
```

**Q:** How does instruction fine-tuning affect robustness?

```text
Based on the routed sections, the document states: "4.3 Effect of Instruction Fine-Tuning The models we evaluated are all instruction fine- tuned—after their initial pre-training, they undergo supervised fine-tuning on a dataset of instructions and responses." [4.3 Effect of Instruction Fine-Tuning, pp. 8-8] "To better understand the potential effects of instruction fine-tuning on how language mod
```
