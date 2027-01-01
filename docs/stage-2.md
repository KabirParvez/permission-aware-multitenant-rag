# Stage 2 — Authorized extraction preview

## What and why
This stage converts uploaded document bytes into normalized text sections with
source-page and extraction-method metadata. It does not persist uploaded files,
create documents/chunks, generate embeddings, call a language model, or publish
any data. Those are separate, reviewable stages.

- TXT and Markdown: UTF-8 (BOM accepted) or BOM-marked UTF-16.
- DOCX: paragraph and ordinary table text through python-docx; ZIP limits checked
  first. Legacy DOC, macros, embedded-image OCR and layout/rendered page numbers
  are not supported.
- PDF: pypdf first; if a page yields fewer than 20 alphanumeric characters,
  pypdfium2 renders it for English Tesseract OCR. The fallback is per page, not
  per file. Page numbers are one-based. Text-rich pages containing additional
  scanned images are not independently OCR'd in this MVP.
- PNG/JPG/JPEG: Pillow verifies the declared image format; Tesseract extracts
  text after orientation normalization.
- The PDF parser/renderer are chosen as separate packages instead of PyMuPDF;
  review all dependency licensing before any commercial MotleyFlow use.

## Secure preview contract
POST /tenants/{tenant_id}/documents/extract accepts a RAW file body, not
multipart/form-data. Headers: Authorization: Bearer <user token>,
X-Filename: <plain filename>, Content-Type: application/octet-stream.
It returns an array of text sections, one-based page if known, method, text
character count, OCR usage, and persisted=false. Successful responses are
no-store. A text extraction preview is not a persisted document upload.

For each request, the server first asks Supabase Auth to validate the token and
then reads the user's own tenant membership through user-scoped RLS. The token,
not the tenant ID from the URL, determines the authenticated identity. Only
admins of active tenants may preview extraction. Foreign tenants, suspended
tenants, ordinary members, missing/invalid tokens and upstream failures are
denied before reading the file body. The server uses only an anon/publishable
key, never a service key for this operation. The real-token test harness uses a
service credential only for temporary synthetic test fixtures.

## Bounds
- 10 MiB raw body, 15s upload deadline, 25 PDF pages, at most 8 sparse/OCR PDF pages
- 12 million pixels per rendered/input image, 200,000 extracted text characters
- Word package: 1,000 ZIP entries, 32 MiB expanded size, no encrypted/duplicate
  entries or macros
- 12s per OCR call, 90s parser process timeout, 2 concurrent extraction slots
  per API process, POSIX worker address-space and CPU limits
- File extension validation and parser/magic checks; reject invalid/empty content.
- Separate worker subprocess with credential-minimized environment. This is
  resource isolation, NOT a full malware sandbox. Robust external sandboxing,
  global/per-tenant quotas, malware screening, proxy-level body/rate limits and
  broader hostile-file stress tests are production gates. POSIX resource limits
  are not applied on Windows. Accuracy on complex scans, handwriting, tables
  and non-English languages is not guaranteed.

## Verification
Cloud run: 35 unit/API/extraction tests passed, including actual English OCR on
PNG/JPG/JPEG, image-only PDF and mixed PDF, malformed formats, limits, and
mocked upstream authorization (see tests/). Compilation passed. Original
Stage 1 SQL suite passed 27/27 on CI run 53139481771.
New hosted run pending at commit time. Its database job reruns the SQL suite
and creates local, synthetic Auth users and real bearer tokens for seven
allow/deny cases plus two assertions that no document or chunk is created.
No hosted customer data or LLM requests are involved.

Next: embedding model, chunking and carefully authorized durable ingest.
