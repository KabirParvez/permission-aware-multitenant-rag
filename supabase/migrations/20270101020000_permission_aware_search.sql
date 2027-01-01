-- Stage 4: internal, authenticated retrieval and narrow document ACL management.
begin;

create function public.search_chunks(
    p_tenant_id uuid,
    p_query jsonb,
    p_limit integer default 5,
    p_min_similarity double precision default 0.3
)
returns table (
    tenant_id uuid, document_id uuid, chunk_id uuid, filename text,
    chunk_index integer, content text, source_page integer, source_method text,
    token_count integer, similarity double precision
)
language plpgsql stable security invoker set search_path = ''
as $$
declare
    v_query extensions.vector(384);
    v_model constant text := 'Qdrant/bge-small-en-v1.5-onnx-Q@1f3d275a6ce3ce89dcdd43f3332af99a65d34fd6';
begin
    -- RLS is active for the caller; reject unauthorised scope also on empty datasets.
    if not rag_private.is_member(p_tenant_id) then
        raise insufficient_privilege using message = 'Active tenant membership required.';
    end if;
    if p_query is null or jsonb_typeof(p_query) <> 'array'
       or p_limit is null or p_limit not between 1 and 20
       or p_min_similarity is null or not (p_min_similarity between -1 and 1)
    then
        raise invalid_parameter_value using message = 'Invalid search parameters.';
    end if;
    if jsonb_array_length(p_query) <> 384 or octet_length(p_query::text) > 16000
       or exists (select 1 from jsonb_array_elements(p_query) e where jsonb_typeof(e) <> 'number')
    then
        raise invalid_parameter_value using message = 'Invalid query embedding.';
    end if;
    v_query := p_query::text::extensions.vector(384);
    if not (extensions.vector_norm(v_query) between 0.99 and 1.01) then
        raise invalid_parameter_value using message = 'Query embedding must have unit norm.';
    end if;

    -- Materialize eligible rows *before* distance computation so unauthorized chunks
    -- cannot consume top-k slots or be included in ranking. No approximate index yet.
    return query
    with eligible as materialized (
        select c.tenant_id, c.document_id, c.id as chunk_id, d.filename,
               c.chunk_index, c.content, c.source_page, c.source_method,
               c.token_count, c.embedding
        from public.chunks c
        join public.documents d on d.tenant_id = c.tenant_id and d.id = c.document_id
        where c.tenant_id = p_tenant_id
          and d.processing_status = 'ready' and d.embedding_model = v_model
          and c.embedding is not null and c.token_count is not null and c.source_method is not null
          and rag_private.can_read_document(c.tenant_id, c.document_id)
    ), scored as materialized (
        select e.*, greatest(-1.0::double precision, least(1.0::double precision,
                 1.0 - (e.embedding operator(extensions.<=>) v_query))) as score
        from eligible e
    )
    select s.tenant_id, s.document_id, s.chunk_id, s.filename,
           s.chunk_index, s.content, s.source_page, s.source_method, s.token_count, s.score
    from scored s
    where s.score >= p_min_similarity
    order by s.score desc, s.document_id, s.chunk_index, s.chunk_id
    limit p_limit;
end;
$$;

revoke all on function public.search_chunks(uuid,jsonb,integer,double precision) from public, anon, authenticated;
grant execute on function public.search_chunks(uuid,jsonb,integer,double precision) to authenticated;

create function public.set_document_access(
    p_tenant_id uuid, p_document_id uuid, p_access_level text, p_allowed_user_ids uuid[]
)
returns table(document_id uuid, access_level text, granted_count integer)
language plpgsql security definer set search_path = ''
as $$
begin
    -- Same trusted admin boundary as ingestion. Lock current membership and tenant.
    perform 1 from public.tenants t join public.memberships m on m.tenant_id = t.id
    where t.id = p_tenant_id and t.active and m.user_id = auth.uid() and m.role = 'admin'
    for share of t, m;
    if not found then
        raise insufficient_privilege using message = 'Tenant administrator permission required.';
    end if;
    if p_access_level is null or p_access_level not in ('tenant', 'restricted')
       or p_allowed_user_ids is null or cardinality(p_allowed_user_ids) > 50
       or (p_access_level = 'tenant' and cardinality(p_allowed_user_ids) <> 0)
       or exists(select 1 from unnest(p_allowed_user_ids) u(id) where u.id is null)
       or cardinality(p_allowed_user_ids) <> (select count(distinct u.id) from unnest(p_allowed_user_ids) u(id))
    then
        raise invalid_parameter_value using message = 'Invalid access settings.';
    end if;
    perform 1 from public.documents d where d.tenant_id = p_tenant_id and d.id = p_document_id for update;
    if not found then
        raise insufficient_privilege using message = 'Document is not accessible in this tenant.';
    end if;
    if exists (
        select 1 from unnest(p_allowed_user_ids) u(id)
        where not exists (select 1 from public.memberships m where m.tenant_id = p_tenant_id and m.user_id = u.id)
    ) then
        raise invalid_parameter_value using message = 'Every grant must belong to the selected tenant.';
    end if;
    -- Composite foreign keys also prevent a concurrent removal from leaving invalid grants.
    update public.documents d set access_level = p_access_level
      where d.tenant_id = p_tenant_id and d.id = p_document_id;
    delete from public.document_permissions p where p.tenant_id = p_tenant_id and p.document_id = p_document_id;
    insert into public.document_permissions(tenant_id, document_id, user_id)
      select p_tenant_id, p_document_id, u.id from unnest(p_allowed_user_ids) u(id);
    -- Does not change publication_status: all retrieval here is internal.
    return query select p_document_id, p_access_level, cardinality(p_allowed_user_ids);
end;
$$;

revoke all on function public.set_document_access(uuid,uuid,text,uuid[]) from public, anon, authenticated;
grant execute on function public.set_document_access(uuid,uuid,text,uuid[]) to authenticated;
commit;
