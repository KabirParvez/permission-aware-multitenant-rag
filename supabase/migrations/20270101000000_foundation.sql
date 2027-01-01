-- Stage 1: standalone Supabase/PostgreSQL schema; all end-user writes denied.
begin;

create schema if not exists extensions;
create extension if not exists vector with schema extensions;
create schema if not exists rag_private;
revoke all on schema rag_private from public, anon, authenticated;
grant usage on schema rag_private to authenticated;

create table public.tenants (
    id uuid primary key default gen_random_uuid(),
    name text not null check (length(trim(name)) between 1 and 200),
    active boolean not null default true,
    created_at timestamptz not null default now()
);

create table public.memberships (
    tenant_id uuid not null references public.tenants(id) on delete cascade,
    user_id uuid not null references auth.users(id) on delete cascade,
    role text not null check (role in ('admin', 'member')),
    primary key (tenant_id, user_id)
);

create table public.documents (
    id uuid primary key default gen_random_uuid(),
    tenant_id uuid not null references public.tenants(id) on delete cascade,
    filename text not null check (length(trim(filename)) between 1 and 255),
    media_type text not null check (length(trim(media_type)) between 1 and 127),
    access_level text not null default 'restricted'
        check (access_level in ('tenant', 'restricted')),
    publication_status text not null default 'draft'
        check (publication_status in ('draft', 'published')),
    processing_status text not null default 'pending'
        check (processing_status in ('pending', 'ready', 'failed')),
    created_at timestamptz not null default now(),
    unique (tenant_id, id)
);

create table public.document_permissions (
    tenant_id uuid not null,
    document_id uuid not null,
    user_id uuid not null,
    primary key (tenant_id, document_id, user_id),
    foreign key (tenant_id, document_id)
        references public.documents(tenant_id, id) on delete cascade,
    foreign key (tenant_id, user_id)
        references public.memberships(tenant_id, user_id) on delete cascade
);

create table public.chunks (
    id uuid primary key default gen_random_uuid(),
    tenant_id uuid not null,
    document_id uuid not null,
    chunk_index integer not null check (chunk_index >= 0),
    content text not null check (length(trim(content)) > 0),
    source_page integer check (source_page >= 1),
    -- One local 384-dimensional embedding family for the first MVP.
    -- Switching dimensions/models requires a reviewed re-index migration.
    embedding extensions.vector(384),
    created_at timestamptz not null default now(),
    foreign key (tenant_id, document_id)
        references public.documents(tenant_id, id) on delete cascade,
    unique (document_id, chunk_index)
);

create index memberships_user_idx on public.memberships (user_id, tenant_id);
create index documents_tenant_idx on public.documents (tenant_id, id);
create index document_permissions_user_idx on public.document_permissions (tenant_id, user_id, document_id);
create index chunks_tenant_document_idx on public.chunks (tenant_id, document_id);

-- Definer helpers intentionally consult authoritative membership/ACL rows.
-- They accept no user identifier from the caller and have a fixed search_path.
-- Only the migration owner can replace these functions.
create function rag_private.is_member(p_tenant_id uuid)
returns boolean
language sql stable security definer set search_path = ''
as $$
    select exists (
        select 1 from public.memberships m
        join public.tenants t on t.id = m.tenant_id
        where m.tenant_id = p_tenant_id and m.user_id = auth.uid() and t.active
    );
$$;

create function rag_private.is_admin(p_tenant_id uuid)
returns boolean
language sql stable security definer set search_path = ''
as $$
    select exists (
        select 1 from public.memberships m
        join public.tenants t on t.id = m.tenant_id
        where m.tenant_id = p_tenant_id and m.user_id = auth.uid()
          and m.role = 'admin' and t.active
    );
$$;

create function rag_private.can_read_document(p_tenant_id uuid, p_document_id uuid)
returns boolean
language sql stable security definer set search_path = ''
as $$
    select exists (
        select 1 from public.documents d
        join public.memberships m on m.tenant_id = d.tenant_id
        join public.tenants t on t.id = d.tenant_id
        where d.tenant_id = p_tenant_id and d.id = p_document_id
          and m.user_id = auth.uid() and t.active
          and (
            m.role = 'admin'
            or d.access_level = 'tenant'
            or exists (
                select 1 from public.document_permissions p
                where p.tenant_id = d.tenant_id and p.document_id = d.id
                  and p.user_id = m.user_id
            )
          )
    );
$$;

revoke all on function rag_private.is_member(uuid) from public, anon, authenticated;
revoke all on function rag_private.is_admin(uuid) from public, anon, authenticated;
revoke all on function rag_private.can_read_document(uuid, uuid) from public, anon, authenticated;
grant execute on function rag_private.is_member(uuid) to authenticated;
grant execute on function rag_private.is_admin(uuid) to authenticated;
grant execute on function rag_private.can_read_document(uuid, uuid) to authenticated;

alter table public.tenants enable row level security;
alter table public.memberships enable row level security;
alter table public.documents enable row level security;
alter table public.document_permissions enable row level security;
alter table public.chunks enable row level security;

-- Explicit grants: no public access and no client mutations at Stage 1.
revoke all on public.tenants, public.memberships, public.documents,
    public.document_permissions, public.chunks from public, anon, authenticated;
grant select on public.tenants, public.memberships, public.documents,
    public.document_permissions, public.chunks to authenticated;

create policy tenants_read on public.tenants for select to authenticated
    using (rag_private.is_member(id));
create policy memberships_read on public.memberships for select to authenticated
    using (rag_private.is_member(tenant_id) and (user_id = auth.uid() or rag_private.is_admin(tenant_id)));
create policy documents_read on public.documents for select to authenticated
    using (rag_private.can_read_document(tenant_id, id));
create policy document_permissions_read on public.document_permissions for select to authenticated
    using (rag_private.is_member(tenant_id) and (user_id = auth.uid() or rag_private.is_admin(tenant_id)));
create policy chunks_read on public.chunks for select to authenticated
    using (rag_private.can_read_document(tenant_id, document_id));

-- Publication deliberately does NOT grant anonymous read access.
-- Future public bot retrieval requires separate explicit tenant-scoped design.
commit;
