begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions;
select plan(21);

insert into auth.users(id,aud,role,email) values
 ('11000000-0000-4000-8000-000000000001','authenticated','authenticated','ingest-admin@example.invalid'),
 ('11000000-0000-4000-8000-000000000002','authenticated','authenticated','ingest-member@example.invalid'),
 ('11000000-0000-4000-8000-000000000003','authenticated','authenticated','ingest-other@example.invalid');
insert into public.tenants(id,name) values
 ('21000000-0000-4000-8000-000000000001','Fictional alpha'),
 ('21000000-0000-4000-8000-000000000002','Fictional beta');
insert into public.memberships(tenant_id,user_id,role) values
 ('21000000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000001','admin'),
 ('21000000-0000-4000-8000-000000000001','11000000-0000-4000-8000-000000000002','member'),
 ('21000000-0000-4000-8000-000000000002','11000000-0000-4000-8000-000000000003','admin');

select set_config('rag.test_chunks', jsonb_build_array(jsonb_build_object(
 'content','Breakfast is at seven', 'source_page',1, 'source_method','pdf_text',
 'token_count',5, 'embedding',to_jsonb(array_prepend(1::double precision,array_fill(0::double precision,array[383])))
 ))::text,true);

select ok(not has_function_privilege('anon','public.ingest_document(uuid,text,text,text,jsonb)','EXECUTE'),'anon cannot call RPC');
select ok(not has_table_privilege('authenticated','public.documents','INSERT'),'direct document insert remains denied');
select ok(not has_table_privilege('authenticated','public.chunks','INSERT'),'direct chunk insert remains denied');

set local role authenticated;
select set_config('request.jwt.claim.sub','11000000-0000-4000-8000-000000000001',true);
select is((select created from public.ingest_document('21000000-0000-4000-8000-000000000001','menu.pdf','application/pdf',repeat('a',64),current_setting('rag.test_chunks')::jsonb)),true,'admin can ingest');
select is((select count(*) from public.documents),1::bigint,'one document stored');
select is((select count(*) from public.chunks),1::bigint,'one chunk stored');
select is((select access_level from public.documents),'restricted','default restricted');
select is((select publication_status from public.documents),'draft','default draft');
select is((select vector_dims(embedding) from public.chunks),384,'384 dimensions stored');
select is((select source_page from public.chunks),1,'page provenance');
select is((select created from public.ingest_document('21000000-0000-4000-8000-000000000001','renamed.pdf','application/pdf',repeat('a',64),current_setting('rag.test_chunks')::jsonb)),false,'same bytes deduplicated');
select is((select count(*) from public.documents),1::bigint,'retry creates no duplicate document');
select throws_ok($$select * from public.ingest_document('21000000-0000-4000-8000-000000000002','menu.pdf','application/pdf',repeat('a',64),current_setting('rag.test_chunks')::jsonb)$$,'42501',null,'foreign tenant denied');
select throws_ok($$select * from public.ingest_document('21000000-0000-4000-8000-000000000001','bad.pdf','application/pdf',repeat('b',64),current_setting('rag.test_chunks')::jsonb || '[{"content":"bad vector", "source_method":"pdf_text","source_page":2,"token_count":2,"embedding":[1,0]}]'::jsonb)$$,'22023',null,'later malformed chunk fails whole transaction');
select is((select count(*) from public.documents where content_sha256=repeat('b',64)),0::bigint,'invalid document rolled back');
select is((select count(*) from public.chunks),1::bigint,'invalid transaction leaves no partial chunks');

select set_config('request.jwt.claim.sub','11000000-0000-4000-8000-000000000002',true);
select throws_ok($$select * from public.ingest_document('21000000-0000-4000-8000-000000000001','menu.pdf','application/pdf',repeat('c',64),current_setting('rag.test_chunks')::jsonb)$$,'42501',null,'ordinary member cannot ingest');
select is((select count(*) from public.chunks),0::bigint,'ordinary member cannot read new restricted draft');

select set_config('request.jwt.claim.sub','11000000-0000-4000-8000-000000000003',true);
select is((select count(*) from public.chunks),0::bigint,'foreign tenant cannot read chunks');
select is((select created from public.ingest_document('21000000-0000-4000-8000-000000000002','menu.pdf','application/pdf',repeat('a',64),current_setting('rag.test_chunks')::jsonb)),true,'same bytes independent in another tenant');
reset role;
update public.tenants set active=false where id='21000000-0000-4000-8000-000000000001';
set local role authenticated;
select set_config('request.jwt.claim.sub','11000000-0000-4000-8000-000000000001',true);
select throws_ok($$select * from public.ingest_document('21000000-0000-4000-8000-000000000001','menu.pdf','application/pdf',repeat('d',64),current_setting('rag.test_chunks')::jsonb)$$,'42501',null,'suspended admin cannot ingest');
reset role;
select * from finish();
rollback;
