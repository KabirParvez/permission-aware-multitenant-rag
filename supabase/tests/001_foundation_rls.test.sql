-- Run ONLY against a disposable local Supabase database; every fixture rolls back.
begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions;
select plan(27);

insert into auth.users (id, aud, role, email)
values
 ('10000000-0000-4000-8000-000000000001', 'authenticated', 'authenticated', 'admin-a@example.invalid'),
 ('10000000-0000-4000-8000-000000000002', 'authenticated', 'authenticated', 'member-a@example.invalid'),
 ('10000000-0000-4000-8000-000000000003', 'authenticated', 'authenticated', 'member-b@example.invalid'),
 ('10000000-0000-4000-8000-000000000004', 'authenticated', 'authenticated', 'outsider@example.invalid');

insert into public.tenants (id, name) values
 ('20000000-0000-4000-8000-000000000001', 'Fictional North'),
 ('20000000-0000-4000-8000-000000000002', 'Fictional South');

insert into public.memberships (tenant_id, user_id, role) values
 ('20000000-0000-4000-8000-000000000001', '10000000-0000-4000-8000-000000000001', 'admin'),
 ('20000000-0000-4000-8000-000000000001', '10000000-0000-4000-8000-000000000002', 'member'),
 ('20000000-0000-4000-8000-000000000002', '10000000-0000-4000-8000-000000000003', 'member');

insert into public.documents (id, tenant_id, filename, media_type, access_level, publication_status, processing_status) values
 ('30000000-0000-4000-8000-000000000001', '20000000-0000-4000-8000-000000000001', 'shared.md', 'text/markdown', 'tenant', 'published', 'ready'),
 ('30000000-0000-4000-8000-000000000002', '20000000-0000-4000-8000-000000000001', 'granted.pdf', 'application/pdf', 'restricted', 'draft', 'ready'),
 ('30000000-0000-4000-8000-000000000003', '20000000-0000-4000-8000-000000000001', 'admin-only.txt', 'text/plain', 'restricted', 'draft', 'ready'),
 ('30000000-0000-4000-8000-000000000004', '20000000-0000-4000-8000-000000000002', 'foreign.txt', 'text/plain', 'tenant', 'published', 'ready');

insert into public.document_permissions (tenant_id, document_id, user_id) values
 ('20000000-0000-4000-8000-000000000001', '30000000-0000-4000-8000-000000000002', '10000000-0000-4000-8000-000000000002');

insert into public.chunks (tenant_id, document_id, chunk_index, content, embedding)
select tenant_id, id, 0, filename || ' fixture', array_fill(1::real, array[384])::extensions.vector
from public.documents;

-- Database-level referential integrity prevents accidental cross-tenant links.
select throws_ok(
  $$insert into public.chunks (tenant_id, document_id, chunk_index, content)
    values ('20000000-0000-4000-8000-000000000002','30000000-0000-4000-8000-000000000001',1,'forged')$$,
  '23503', null, 'chunk cannot reference another tenant document'
);
select throws_ok(
  $$insert into public.document_permissions (tenant_id, document_id, user_id)
    values ('20000000-0000-4000-8000-000000000001','30000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000003')$$,
  '23503', null, 'cannot grant document access to foreign tenant member'
);
select ok(not has_table_privilege('anon', 'public.documents', 'SELECT'), 'anonymous document denied even if published');
select ok(not has_table_privilege('anon', 'public.chunks', 'SELECT'), 'anonymous chunk denied');
select ok(not has_table_privilege('authenticated', 'public.documents', 'INSERT'), 'end-user document insert denied');
select ok(not has_table_privilege('authenticated', 'public.memberships', 'UPDATE'), 'role escalation denied');
select ok(not has_table_privilege('authenticated', 'public.document_permissions', 'INSERT'), 'self-grant denied');
select ok(not has_table_privilege('authenticated', 'public.chunks', 'UPDATE'), 'chunk tampering denied');

-- Mimic database authentication context; actual JWT/PostgREST tests come later.
set local role authenticated;
select set_config('request.jwt.claim.sub', '10000000-0000-4000-8000-000000000002', true);
select is((select count(*) from public.tenants), 1::bigint, 'member A sees one tenant');
select is((select count(*) from public.memberships), 1::bigint, 'member A sees own membership');
select is((select count(*) from public.documents), 2::bigint, 'member A sees shared and explicitly granted docs');
select is((select count(*) from public.chunks), 2::bigint, 'member A sees only authorized chunks');
select is((select count(*) from public.documents where filename = 'admin-only.txt'), 0::bigint, 'restricted doc hidden');
select is((select count(*) from public.chunks where document_id = '30000000-0000-4000-8000-000000000004'), 0::bigint, 'explicit foreign ID cannot return chunk');
select is((select count(*) from public.document_permissions), 1::bigint, 'member A sees own ACL grant');
select throws_ok($$update public.documents set access_level = 'tenant'$$, '42501', null, 'member cannot change permissions');

select set_config('request.jwt.claim.sub', '10000000-0000-4000-8000-000000000001', true);
select is((select count(*) from public.memberships), 2::bigint, 'admin A sees own tenant memberships');
select is((select count(*) from public.documents), 3::bigint, 'admin A sees own tenant docs');
select is((select count(*) from public.chunks), 3::bigint, 'admin A sees own tenant chunks');

select set_config('request.jwt.claim.sub', '10000000-0000-4000-8000-000000000003', true);
select is((select count(*) from public.documents), 1::bigint, 'member B sees only B document');
select is((select count(*) from public.chunks), 1::bigint, 'member B sees only B chunk');
select is((select count(*) from public.documents where tenant_id = '20000000-0000-4000-8000-000000000001'), 0::bigint, 'foreign tenant ID filter yields no docs');

select set_config('request.jwt.claim.sub', '10000000-0000-4000-8000-000000000004', true);
select is((select count(*) from public.documents), 0::bigint, 'outsider has no docs');
select is((select count(*) from public.chunks), 0::bigint, 'outsider has no chunks');

reset role;
delete from public.document_permissions where document_id = '30000000-0000-4000-8000-000000000002';
set local role authenticated;
select set_config('request.jwt.claim.sub', '10000000-0000-4000-8000-000000000002', true);
select is((select count(*) from public.chunks), 1::bigint, 'revocation removes restricted chunk immediately');

reset role;
update public.tenants set active = false where id = '20000000-0000-4000-8000-000000000001';
set local role authenticated;
select set_config('request.jwt.claim.sub', '10000000-0000-4000-8000-000000000001', true);
select is((select count(*) from public.documents), 0::bigint, 'suspension removes admin document access');
select is((select count(*) from public.chunks), 0::bigint, 'suspension removes admin chunk access');

reset role;
select * from finish();
rollback;
