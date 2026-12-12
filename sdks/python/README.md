# rag-refinement (Python SDK)

Thin, typed client for the RAG Refinement routing API.

```python
from rag_refinement import RagRefinementClient, ApiError

client = RagRefinementClient(api_key=os.environ["RAG_API_KEY"])
try:
    result = client.route("doc_123", "What is the refund window?")
except ApiError as exc:
    if exc.code == "QUOTA_EXCEEDED":
        print(exc.problem["upgrade_url"])
    raise

# Feed the routed scope into whatever retriever you already use.
scope = result.routed_scope()          # ["sec_ab12", ...]
pages = result.page_numbers()          # {12, 13}
```

## Drop-in in front of your existing RAG

```python
# Qdrant
result = client.route(doc_id, question)
hits = qdrant.search(
    collection_name="docs",
    query_vector=embed(question),
    query_filter=Filter(must=[FieldCondition(key="section_id", match=MatchAny(any=result.routed_scope()))]),
    limit=8,
)
```

See `docs/site/integrations/` for LangChain, LlamaIndex, Pinecone, Weaviate and
pgvector variants.

## Errors

Every non-2xx response raises `ApiError` with `.status`, `.code`, `.detail` and
`.problem` (the full RFC 7807 document). Transient failures (408/429/5xx and
network errors) are retried with jittered backoff up to `max_retries`.
