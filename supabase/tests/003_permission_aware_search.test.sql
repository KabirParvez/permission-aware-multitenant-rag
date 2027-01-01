begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions;
select plan(27);

insert into auth.users(id,aud,role,email) values
 ('12000000-0000-4000-8000-000000000001','authenticated','authenticated','search-admin@example.invalid'),
 ('12000000-0000-4000-8000-000000000002','authenticated','authenticated','search-member@example.invalid'),
 ('12000000-0000-4000-8000-000000000003','authenticated','authenticated','search-multi@example.invalid'),
 ('12000000-0000-4000-8000-000000000004','authenticated','authenticated','search-foreign@example.invalid');
insert into public.tenants(id,name) values
 ('22000000-0000-4000-8000-000000000001','Fictional search alpha'),
 ('22000000-0000-4000-8000-000000000002','Fictional search beta');
insert into public.memberships(tenant_id,user_id,role) values
 ('22000000-0000-4000-8000-000000000001','12000000-0000-4000-8000-000000000001','admin'),
 ('22000000-0000-4000-8000-000000000001','12000000-0000-4000-8000-000000000002','member'),
 ('22000000-0000-4000-8000-000000000001','12000000-0000-4000-8000-000000000003','member'),
 ('22000000-0000-4000-8000-000000000002','12000000-0000-4000-8000-000000000003','member'),
 ('22000000-0000-4000-8000-000000000002','12000000-0000-4000-8000-000000000004','member');

insert into public.documents(id,tenant_id,filename,media_type,access_level,processing_status,embedding_model)
select d.id::uuid,d.tenant_id::uuid,d.filename,'text/plain',d.access_level,d.status,
 case when d.filename='old.txt' then 'other-model' else 'Qdrant/bge-small-en-v1.5-onnx-Q@1f3d275a6ce3ce89dcdd43f3332af99a65d34fd6' end
from (values
 ('32000000-0000-4000-8000-000000000001','22000000-0000-4000-8000-000000000001','secret.txt','restricted','ready'),
 ('32000000-0000-4000-8000-000000000002','22000000-0000-4000-8000-000000000001','shared.txt','tenant','ready'),
 ('32000000-0000-4000-8000-000000000003','22000000-0000-4000-8000-000000000001','granted.txt','restricted','ready'),
 ('32000000-0000-4000-8000-000000000004','22000000-0000-4000-8000-000000000002','foreign.txt','tenant','ready'),
 ('32000000-0000-4000-8000-000000000005','22000000-0000-4000-8000-000000000001','pending.txt','tenant','pending'),
 ('32000000-0000-4000-8000-000000000006','22000000-0000-4000-8000-000000000001','old.txt','tenant','ready')
) d(id,tenant_id,filename,access_level,status);
insert into public.chunks(tenant_id,document_id,chunk_index,content,source_page,source_method,token_count,embedding)
select tenant_id,id,0,filename,1,'pdf_text',2,
 (case filename when 'shared.txt' then array[0.8::real,0.6::real] when 'granted.txt' then array[0.6::real,0.8::real] else array[1::real,0::real] end
 || array_fill(0::real,array[382]))::extensions.vector
from public.documents;
insert into public.document_permissions(tenant_id,document_id,user_id) values
 ('22000000-0000-4000-8000-000000000001','32000000-0000-4000-8000-000000000003','12000000-0000-4000-8000-000000000002');
select set_config('rag.query',to_jsonb(array[1::real,0::real] || array_fill(0::real,array[382]))::text,true);

select ok(not has_function_privilege('anon','public.search_chunks(uuid,jsonb,integer,double precision)','EXECUTE'),'anonymous search blocked');
select ok(not has_function_privilege('anon','public.set_document_access(uuid,uuid,text,uuid[])','EXECUTE'),'anonymous access edit blocked');
select ok(not (select prosecdef from pg_proc where oid='public.search_chunks(uuid,jsonb,integer,double precision)'::regprocedure),'search executes with caller privileges');
select ok(not has_table_privilege('authenticated','public.document_permissions','INSERT'),'direct ACL mutation remains blocked');

set local role authenticated;
select set_config('request.jwt.claim.sub','12000000-0000-4000-8000-000000000002',true);
select is((select count(*) from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,20,-1)),2::bigint,'member sees only shared and granted, not pending or old model');
select is((select filename from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,1,-1)),'shared.txt','hidden exact match cannot occupy top-k');
select is((select filename from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,20,0.7)),'shared.txt','similarity threshold excludes lower scores');
select is((select count(*) from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,20,0.95)),0::bigint,'no answer evidence above threshold');
select ok((select abs(similarity-0.8)<0.00001 from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,1,-1)),'cosine similarity correct');
select is((select source_page from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,1,-1)),1,'source metadata returned');
select throws_ok($$select * from public.search_chunks('22000000-0000-4000-8000-000000000002',current_setting('rag.query')::jsonb,5,-1)$$,'42501',null,'foreign scope denied');
select throws_ok($$select * from public.search_chunks('22000000-0000-4000-8000-000000000001','[1,0]'::jsonb,5,-1)$$,'22023',null,'wrong dimension denied');
select throws_ok($$select * from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,21,-1)$$,'22023',null,'top-k limit enforced');
select throws_ok($$select * from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,5,1.1)$$,'22023',null,'invalid score threshold denied');
select throws_ok($$select * from public.search_chunks('22000000-0000-4000-8000-000000000001',to_jsonb(array_fill(0::real,array[384])),5,-1)$$,'22023',null,'zero vector denied');
select throws_ok($$select * from public.set_document_access('22000000-0000-4000-8000-000000000001','32000000-0000-4000-8000-000000000001','tenant','{}'::uuid[])$$,'42501',null,'member cannot grant own access');

select set_config('request.jwt.claim.sub','12000000-0000-4000-8000-000000000001',true);
select is((select filename from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,1,-1)),'secret.txt','admin can retrieve restricted exact match');
select throws_ok($$select * from public.set_document_access('22000000-0000-4000-8000-000000000001','32000000-0000-4000-8000-000000000004','tenant','{}'::uuid[])$$,'42501',null,'cannot edit foreign document by ID');
select throws_ok($$select * from public.set_document_access('22000000-0000-4000-8000-000000000001','32000000-0000-4000-8000-000000000001','restricted',array['12000000-0000-4000-8000-000000000004']::uuid[])$$,'22023',null,'cannot grant to foreign-only user');
select is((select granted_count from public.set_document_access('22000000-0000-4000-8000-000000000001','32000000-0000-4000-8000-000000000001','restricted',array['12000000-0000-4000-8000-000000000002']::uuid[])),1,'admin creates explicit grant');
select set_config('request.jwt.claim.sub','12000000-0000-4000-8000-000000000002',true);
select is((select filename from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,1,-1)),'secret.txt','grant changes subsequent retrieval');
select set_config('request.jwt.claim.sub','12000000-0000-4000-8000-000000000001',true);
select is((select granted_count from public.set_document_access('22000000-0000-4000-8000-000000000001','32000000-0000-4000-8000-000000000001','restricted','{}'::uuid[])),0,'admin revokes explicit grants');
select set_config('request.jwt.claim.sub','12000000-0000-4000-8000-000000000002',true);
select is((select filename from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,1,-1)),'shared.txt','revocation removes top match on next search');

select set_config('request.jwt.claim.sub','12000000-0000-4000-8000-000000000003',true);
select is((select count(*) from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,20,-1)),1::bigint,'dual member A search returns only A rows');
select is((select filename from public.search_chunks('22000000-0000-4000-8000-000000000002',current_setting('rag.query')::jsonb,1,-1)),'foreign.txt','dual member B search returns only B rows');
reset role;
update public.tenants set active=false where id='22000000-0000-4000-8000-000000000001';
set local role authenticated;
select set_config('request.jwt.claim.sub','12000000-0000-4000-8000-000000000001',true);
select throws_ok($$select * from public.search_chunks('22000000-0000-4000-8000-000000000001',current_setting('rag.query')::jsonb,1,-1)$$,'42501',null,'suspension blocks retrieval');
select throws_ok($$select * from public.set_document_access('22000000-0000-4000-8000-000000000001','32000000-0000-4000-8000-000000000001','tenant','{}'::uuid[])$$,'42501',null,'suspension blocks access changes');
reset role;
select * from finish();
rollback;
