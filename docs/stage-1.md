# Stage 1: Database and API foundation

## Goal
Build the storage and authorization foundation first. This stage deliberately
does not contain embeddings, file parsers, public chatbot retrieval or LLM calls.

## Entities
- tenants: one business, with an active/suspended flag.
- memberships: authenticated Supabase user, tenant and admin/member role.
- documents: ownership, filename, media type, processing status, access level
  and publication status. Default restricted and draft.
- document_permissions: an explicit per-document grant to a member of the
  same tenant.
- chunks: document-linked text, future source-page metadata and optional
  384-dimensional vector. The composite foreign key prevents a chunk being
  attached to a document in the wrong tenant. Vectors are not calculated yet.

## Authorization
All five data tables have row-level security. Anonymous users lack data access.
Authenticated users have SELECT privileges only. Admins can read their own
active tenant's documents; ordinary members can read tenant-shared documents
and restricted documents explicitly granted to them. Both document and chunk
rows use the same policy predicate. Memberships and grants are scoped as well.

The small private security-definer helpers use the database-authenticated
identity (auth.uid()), not a user ID sent by the client. Their fixed empty
search path and schema-qualified references avoid name shadowing. They only
return boolean permission decisions and are not public REST functions.
A tenant suspension or grant deletion immediately removes access on a later
query. These enforcement claims must be confirmed by the SQL tests.

Published status does NOT make a document publicly readable. The future
chatbot must use an independently reviewed publication policy and trusted
tenant binding. A user with tenant access may see eligible internal drafts,
but visitors must not. No public chatbot route exists now.

## Choices and trade-offs
- One database with tenant IDs, foreign keys and RLS: simpler than one database
  per company and suited to a junior portfolio. It requires rigorous tests.
- 384 embedding dimensions: a lightweight model family is intended for the
  MVP. No model is downloaded in this stage; model revision and indexing
  strategy must be fixed before embeddings are stored.
- Explicit ACLs with a tenant-shared option: avoids treating company membership
  as automatic access to all documents. Admins are the tenant's trusted role.
- Read-only end-user DB grants initially: fail closed until ingestion and
  mutation endpoints receive their own authorization review.
- No vector index yet: for small datasets, exact search provides a correctness
  baseline. Evaluate ANN indexes in the retrieval stage.
- Local ports separate from MotleyFlow. No integration and no service-role
  credential in any application code.

## Verification record (1 January 2027)
| Check | Result |
| --- | --- |
| Python API health, no document routes, OpenAPI | 3 tests passed in cloud |
| Python compilation | passed |
| SQL pgTAP test plan | 27 authored assertions, count checked |
| PostgreSQL migration + pgvector + RLS assertions | 27/27 passed in hosted CI run 53139481771 |
| Actual token/sign-in and retrieval | not implemented / not tested |
| GitHub CI | API and database jobs passed: https://github.com/KabirParvez/permission-aware-multitenant-rag/actions/runs/53139481771 |

Stage 1 acceptance completed with the verified hosted migration and SQL suite. Actual token-backed API testing is implemented separately in Stage 2.
