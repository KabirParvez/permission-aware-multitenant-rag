# Stage 4: Permission-aware internal semantic retrieval

## Flow

Active user membership is checked using Supabase Auth and RLS. Only then does
the API accept a bounded JSON search request. The local pinned BGE model
tokenizes and embeds the query, refusing anything over 256 model tokens.
The user's own access token authenticates the PostgREST RPC; the API never
uses a service role for retrieval.

The SQL search function uses SECURITY INVOKER and the original RLS policies.
It rechecks membership, explicitly scopes the tenant, joins documents and
chunks on both tenant and document ID, checks ACLs, processing readiness and
the exact embedding-model revision. A MATERIALIZED candidate CTE creates
the authorized candidate set before cosine similarity ranking. Sort by score
descending with deterministic document/chunk tie-breakers, apply the score
threshold and then return at most top_k results. Results include text and source
references, not embeddings. Unauthorized documents cannot consume top-k slots.
There is no public access and no LLM call.

## ACL management

Ingestion creates private restricted drafts. An authenticated tenant admin
may replace internal access settings through PUT /tenants/{tenant_id}/documents/
{document_id}/access. The definer RPC checks current active admin membership,
locks the target document, checks every grantee's tenant membership, and
atomically replaces the old grants. Direct authenticated table writes remain
denied. The database's composite foreign keys prevent foreign ACLs.

- `tenant`: all active members of the tenant may read, no individual grants.
- `restricted` and a list: only admins and specified tenant members may read.
- `restricted` and empty list: admin-only. Removes any previous grants.

This stage is for private authenticated users, including authorized internal
drafts. Sharing does not change publication status. The future public chatbot
will require separately reviewed tenant binding and publication enforcement.

## Limits and decisions

- Exact cosine similarity for correctness on small document collections; no ANN
  index yet. Materializing the eligible set means scanning all eligible chunks.
  Measure performance before adding HNSW/IVFFlat or hybrid search. No benchmark
  claim is made yet.
- Default top_k=5, allowable 1–20; minimum similarity default 0.3 (adjustable
  from -1 to 1). This threshold is not calibrated, and similarity is not a
  probability or answer confidence. Stage 6 will evaluate quality and tune it.
- Query body capped at 16 KiB; question ≤2,000 characters and ≤256 model tokens.
  Single model session reused by uploads and queries. No external inference.
- No result caching or public data. Permission changes affect subsequent
  queries under a fresh database snapshot, not data already read/copied by
  a caller. A request already in flight may reflect its earlier snapshot.
- The public auth API key plus authenticated session is used for search; admin
  ACL mutation uses a narrowly granted security-definer function. Admins are
  trusted to set document access within their own tenant.
- Only search evidence is returned; no answer synthesis or prompt-injection
  defense layer for a future LLM yet.

## Verification

52 stage-3 Python tests + 18 stage-4 tests (70 total), the real tokenizer
regression, 48 existing SQL assertions + 27 search and permission assertions
(75 total), and real-token integration scripts execute in GitHub Actions.
Stage 4 fixtures cover hidden highest-score matches, top-k, threshold,
wrong/boundary vector cases, tenant scope even for dual members, grant/revoke,
tenant sharing, cross-tenant permission changes, suspension, and actual BGE
query/document embeddings. Test results are recorded by Actions, not implied
by test authorship. Stage 6 will add a larger labeled retrieval evaluation.
