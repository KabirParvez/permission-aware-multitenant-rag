-- Stage 3: only a narrow, authenticated RPC can persist a fully embedded document.
begin;

alter table public.documents
    add column content_sha256 text check (content_sha256 ~ '^[0-9a-f]{64}$'),
    add column embedding_model text,
    add constraint documents_tenant_hash_unique unique (tenant_id, content_sha256);

alter table public.chunks
    add column source_method text check (source_method in ('text','markdown','docx','pdf_text','ocr')),
    add column token_count integer check (token_count between 1 and 200);

create function public.ingest_document(
    p_tenant_id uuid,
    p_filename text,
    p_media_type text,
    p_content_sha256 text,
    p_chunks jsonb
)
returns table(document_id uuid, created boolean, chunk_count integer)
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_id uuid;
    v_count integer;
    v_chunk jsonb;
    v_ordinal bigint;
    v_text text;
    v_page integer;
    v_method text;
    v_tokens integer;
    v_vector extensions.vector(384);
    v_norm double precision;
    v_model constant text := 'Qdrant/bge-small-en-v1.5-onnx-Q@1f3d275a6ce3ce89dcdd43f3332af99a65d34fd6';
begin
    -- Check actual authenticated subject, lock authoritative rows against concurrent removal.
    perform 1 from public.tenants t
    join public.memberships m on m.tenant_id = t.id
    where t.id = p_tenant_id and t.active and m.user_id = auth.uid() and m.role = 'admin'
    for share of t, m;
    if not found then
        raise insufficient_privilege using message = 'Tenant administrator permission required.';
    end if;

    if p_filename is null or length(trim(p_filename)) not between 1 and 255
       or strpos(p_filename, '/') > 0 or strpos(p_filename, chr(92)) > 0
       or p_filename ~ '[[:cntrl:]]'
       or p_media_type is null or p_media_type not in (
          'application/pdf','application/vnd.openxmlformats-officedocument.wordprocessingml.document',
          'text/plain','text/markdown','image/png','image/jpeg')
       or p_content_sha256 is null or p_content_sha256 !~ '^[0-9a-f]{64}$'
       or p_chunks is null or jsonb_typeof(p_chunks) <> 'array'
    then
        raise invalid_parameter_value using message = 'Invalid ingestion payload.';
    end if;
    v_count := jsonb_array_length(p_chunks);
    if v_count not between 1 and 192 or octet_length(p_chunks::text) > 4500000 then
        raise invalid_parameter_value using message = 'Chunk payload exceeds bounds.';
    end if;

    -- Same bytes in the same tenant can be retried without duplicating rows.
    -- A matching hash in a different tenant is independent.
    insert into public.documents (tenant_id, filename, media_type, content_sha256,
        embedding_model, access_level, publication_status, processing_status)
    values (p_tenant_id, p_filename, p_media_type, p_content_sha256,
        v_model, 'restricted', 'draft', 'ready')
    on conflict (tenant_id, content_sha256) do nothing
    returning id into v_id;

    if v_id is null then
        select d.id into v_id from public.documents d
          where d.tenant_id = p_tenant_id and d.content_sha256 = p_content_sha256
            and d.embedding_model = v_model and d.processing_status = 'ready';
        if not found then
            raise invalid_parameter_value using message = 'Existing document requires review.';
        end if;
        return query select v_id, false, count(*)::integer from public.chunks c
            where c.tenant_id = p_tenant_id and c.document_id = v_id;
        return;
    end if;

    for v_chunk, v_ordinal in select value, ordinality
        from jsonb_array_elements(p_chunks) with ordinality
    loop
        if jsonb_typeof(v_chunk) <> 'object'
           or jsonb_typeof(v_chunk->'content') is distinct from 'string'
           or jsonb_typeof(v_chunk->'source_method') is distinct from 'string'
           or jsonb_typeof(v_chunk->'token_count') is distinct from 'number'
           or not (v_chunk ? 'source_page')
           or jsonb_typeof(v_chunk->'source_page') not in ('number', 'null')
           or jsonb_typeof(v_chunk->'embedding') is distinct from 'array'
        then
            raise invalid_parameter_value using message = 'Invalid chunk fields.';
        end if;
        if jsonb_array_length(v_chunk->'embedding') <> 384
           or exists (select 1 from jsonb_array_elements(v_chunk->'embedding') e where jsonb_typeof(e) <> 'number')
        then
            raise invalid_parameter_value using message = 'Invalid vector dimension or components.';
        end if;
        v_text := v_chunk->>'content';
        v_method := v_chunk->>'source_method';
        v_tokens := (v_chunk->>'token_count')::integer;
        v_page := (v_chunk->>'source_page')::integer;
        if length(trim(v_text)) not between 1 and 4096
           or v_method not in ('text','markdown','docx','pdf_text','ocr')
           or v_tokens not between 1 and 200
           or (v_page is not null and v_page < 1)
        then
            raise invalid_parameter_value using message = 'Chunk metadata exceeds bounds.';
        end if;
        v_vector := (v_chunk->'embedding')::text::extensions.vector(384);
        v_norm := extensions.vector_norm(v_vector);
        if v_norm is null or not (v_norm between 0.99 and 1.01) then
            raise invalid_parameter_value using message = 'Embedding must have unit norm.';
        end if;
        insert into public.chunks (tenant_id, document_id, chunk_index, content, source_page,
            source_method, token_count, embedding)
        values (p_tenant_id, v_id, (v_ordinal - 1)::integer, v_text, v_page,
            v_method, v_tokens, v_vector);
    end loop;
    return query select v_id, true, v_count;
end;
$$;

revoke all on function public.ingest_document(uuid,text,text,text,jsonb) from public, anon, authenticated;
grant execute on function public.ingest_document(uuid,text,text,text,jsonb) to authenticated;
commit;
