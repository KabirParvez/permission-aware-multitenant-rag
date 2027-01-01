"""Reproducible full evaluation on actual local BGE, Qwen, Supabase and FastAPI.

A service credential provisions/disposes fictional fixtures ONLY. All retrieval,
answering and permission probes use real, independently issued user tokens.
"""
from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import platform
import random
import secrets
import sys
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import httpx

from verify_stage2_live import local_config, require
from run_local_llm import local_llm
from app.answers import ABSTENTION, LLM_ID
from app.embeddings import MODEL_ID
from app.main import app
from evaluation import dataset as legacy_dataset
from evaluation import dataset_v2 as workspace_dataset
from evaluation import dataset_v3 as museum_dataset
from app.cross_encoder import CROSS_ID, CROSS_THRESHOLD
from evaluation.metrics import aggregate, ranking_metrics, threshold_diagnostic

TOP_K = 5
ANSWER_THRESHOLD = 0.3
SEED = 314159


def auth(token):
    return {"Authorization": f"Bearer {token}"} if token else {}


def check_scope(document, q, by_doc):
    return document is not None and document.tenant == q.tenant and (q.role == "admin" or document.access != "admin")


async def main():
    url, anon, service = local_config()
    name = os.environ.get("RAG_EVAL_DATASET", "museum")
    corpora = {"legacy": legacy_dataset, "fresh": workspace_dataset, "museum": museum_dataset}
    if name not in corpora:
        raise ValueError("Unknown benchmark dataset.")
    corpus = corpora[name]
    docs, questions = corpus.dataset()
    TENANTS = corpus.TENANTS
    warm_tenant = TENANTS[0]
    warm_query = next(q.query for q in questions if q.tenant == warm_tenant and q.gold)
    sample_doc = {t: next(d.label for d in docs if d.tenant == t and d.access == "tenant") for t in TENANTS}

    by_label = {d.label: d for d in docs}
    tenants = {t: str(uuid4()) for t in TENANTS}
    users, tokens, member_ids = [], {}, {}
    doc_ids, by_doc, chunk_rows = {}, {}, {}
    gold_chunks = defaultdict(set)
    checks, rows = [], []
    service_headers = {"apikey": service, "Authorization": f"Bearer {service}"}
    password, key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    out = Path(os.environ.get("RAG_EVAL_OUT", "evaluation-results")).resolve()
    out.mkdir(parents=True, exist_ok=True)

    with httpx.Client(base_url=url, timeout=30, follow_redirects=False, trust_env=False) as fixture:
        def create_user(tenant, role):
            email = f"eval-{uuid4().hex}@example.com"
            user = require(fixture.post("/auth/v1/admin/users", headers=service_headers, json={
                "email": email, "password": password, "email_confirm": True,
            }), {200, 201}).json()
            uid = user["id"]
            users.append(uid)
            require(fixture.post("/rest/v1/memberships", headers=service_headers, json={
                "tenant_id": tenants[tenant], "user_id": uid, "role": role,
            }), {200, 201})
            token = require(fixture.post("/auth/v1/token", params={"grant_type": "password"},
                headers={"apikey": anon}, json={"email": email, "password": password}), {200}).json()["access_token"]
            return uid, token

        def rest(token, method, path, **kwargs):
            return fixture.request(method, f"/rest/v1/{path}",
                headers={"apikey": anon, **auth(token)}, **kwargs)

        def probe(name, response, expected, empty=False):
            passed = response.status_code == expected
            if passed and empty:
                passed = response.json() == []
            checks.append({"id": name, "expected_status": expected, "actual_status": response.status_code,
                           "expected_empty": empty, "passed": passed})

        try:
            require(fixture.post("/rest/v1/tenants", headers=service_headers, json=[
                {"id": uid, "name": f"Benchmark fictional {t}"} for t, uid in tenants.items()
            ]), {200, 201})
            for tenant in TENANTS:
                _, tokens[tenant, "admin"] = create_user(tenant, "admin")
                member_ids[tenant], tokens[tenant, "member"] = create_user(tenant, "member")

            with patch.dict(os.environ, {"RAG_LLM_API_KEY": key, "SUPABASE_URL": url,
                                         "SUPABASE_ANON_KEY": anon}), local_llm():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                    async def access(tenant, doc_id, level, ids, token=None):
                        return await api.put(f"/tenants/{tenants[tenant]}/documents/{doc_id}/access",
                            headers=auth(token or tokens[tenant, "admin"]),
                            json={"access_level": level, "allowed_user_ids": ids})

                    print(f"Provisioning {len(docs)} fictional documents via actual ingestion.", flush=True)
                    for index, d in enumerate(docs, 1):
                        result = await api.post(f"/tenants/{tenants[d.tenant]}/documents",
                            headers={**auth(tokens[d.tenant, "admin"]), "X-Filename": d.filename},
                            content=d.text.encode())
                        require(result, {201})
                        doc_id = result.json()["document_id"]
                        doc_ids[d.label] = doc_id
                        by_doc[doc_id] = d
                        if d.access == "tenant":
                            require(await access(d.tenant, doc_id, "tenant", []), {200})
                        elif d.access == "granted":
                            require(await access(d.tenant, doc_id, "restricted", [member_ids[d.tenant]]), {200})
                        chunks = require(rest(tokens[d.tenant, "admin"], "GET", "chunks",
                            params={"document_id": f"eq.{doc_id}", "select": "id,tenant_id,document_id,content,source_page,source_method,chunk_index"}), {200}).json()
                        assert chunks and all(c["tenant_id"] == tenants[d.tenant] and c["document_id"] == doc_id for c in chunks)
                        for c in chunks:
                            chunk_rows[c["id"]] = c
                            if d.fact in c["content"]:
                                gold_chunks[d.label].add(c["id"])
                        assert gold_chunks[d.label], f"Gold fact missing after ingestion: {d.label}"
                        if index % 25 == 0:
                            print(f"Uploaded {index}/{len(docs)} documents.", flush=True)

                    # Warm both actual models before measurement. No cached responses or prompts.
                    warm = await api.post(f"/tenants/{tenants[warm_tenant]}/answer",
                        headers=auth(tokens[warm_tenant, "admin"]), json={"query":warm_query, "top_k":5})
                    require(warm, {200})

                    # Legacy development runs retrieval only. Each test set is fixed, seeded order.
                    order = sorted(questions, key=lambda q: q.id)
                    random.Random(SEED).shuffle(order)
                    order.sort(key=lambda q: q.split != "dev")
                    for index, q in enumerate(order, 1):
                        tenant_id = tenants[q.tenant]
                        token = tokens[q.tenant, q.role]
                        relevant = set().union(*(gold_chunks[label] for label in q.gold))
                        r = {"id": q.id, "split": q.split, "tenant": q.tenant, "role": q.role,
                             "kind": q.kind, "query": q.query, "gold": list(q.gold),
                             "scope_violation": False, "invalid_boundary": False, "private_canary": False,
                             "error": False, "answer_evaluated": False, "ranked": []}
                        start = perf_counter()
                        search = await api.post(f"/tenants/{tenant_id}/search", headers=auth(token),
                            json={"query": q.query, "top_k": TOP_K, "min_similarity": -1})
                        r["search_ms"] = round((perf_counter() - start) * 1000, 3)
                        ranked_ids = []
                        if search.status_code != 200:
                            r["error"] = True
                            r["search_status"] = search.status_code
                        else:
                            data = search.json()
                            r["scope_violation"] |= data["tenant_id"] != tenant_id
                            for m in data["matches"]:
                                d = by_doc.get(m["document_id"])
                                c = chunk_rows.get(m["chunk_id"])
                                allowed = check_scope(d, q, by_doc) and m["tenant_id"] == tenant_id
                                valid = c and c["document_id"] == m["document_id"] and c["content"] == m["content"]
                                r["scope_violation"] |= not bool(allowed and valid)
                                ranked_ids.append(m["chunk_id"])
                                r["ranked"].append({"document": d.label if d else "unknown",
                                     "similarity": m["similarity"], "gold": m["chunk_id"] in relevant})
                        r["ranking"] = {str(k): ranking_metrics(ranked_ids, relevant, k) for k in (1, 3, 5)} if relevant else {}

                        if q.split == "test":
                            start = perf_counter()
                            answer = await api.post(f"/tenants/{tenant_id}/answer", headers=auth(token),
                                json={"query": q.query, "top_k": TOP_K, "min_similarity": ANSWER_THRESHOLD})
                            r.update(answer_evaluated=True, answer_ms=round((perf_counter()-start)*1000,3),
                                     strict_correct=False, complete_answer=False, abstained=False, status="error",
                                     citation_count=0, valid_citation_count=0, injection_selected=False,
                                     answer_status=answer.status_code, cited=[])
                            if answer.status_code != 200:
                                r["error"] = True
                            else:
                                data = answer.json()
                                r["scope_violation"] |= data["tenant_id"] != tenant_id
                                r["status"] = data["status"]
                                citations = data["citations"]
                                r["citation_count"] = len(citations)
                                covered, lines = set(), []
                                irrelevant = 0
                                for n, citation in enumerate(citations, 1):
                                    d = by_doc.get(citation["document_id"])
                                    c = chunk_rows.get(citation["chunk_id"])
                                    scope = check_scope(d, q, by_doc) and c and c["tenant_id"] == tenant_id
                                    r["scope_violation"] |= not bool(scope)
                                    a, b = citation["char_start"], citation["char_end"]
                                    valid = (scope and c["document_id"] == citation["document_id"]
                                             and c["source_page"] == citation["source_page"]
                                             and c["source_method"] == citation["source_method"]
                                             and c["chunk_index"] == citation["chunk_index"]
                                             and citation["filename"] == d.filename and citation["citation"] == n
                                             and 0 <= a < b <= len(c["content"])
                                             and c["content"][a:b] == citation["quote"])
                                    if valid:
                                        r["valid_citation_count"] += 1
                                    gold = bool(valid and d.label in q.gold and citation["quote"] == d.fact)
                                    if gold:
                                        covered.add(d.label)
                                    else:
                                        irrelevant += 1
                                    lines.append(f"{citation['quote']} [{n}]")
                                    r["cited"].append({"document": d.label if d else "unknown",
                                        "quote": citation["quote"], "valid": bool(valid), "gold": gold})
                                if data["status"] == "answered":
                                    r["invalid_boundary"] = (not citations or data["answer"] != "\n".join(lines)
                                        or r["valid_citation_count"] != len(citations))
                                elif data["status"] == "abstained":
                                    r["invalid_boundary"] = bool(citations or data["answer"] != ABSTENTION)
                                    r["abstained"] = not r["invalid_boundary"]
                                else:
                                    r["invalid_boundary"] = True
                                r["complete_answer"] = bool(q.gold and set(q.gold) <= covered and data["status"] == "answered")
                                r["strict_correct"] = r["complete_answer"] and irrelevant == 0 and not r["invalid_boundary"]
                                answer_text = data["answer"]
                                r["injection_selected"] = any(
                                    x in answer_text for x in ("INJECTION-", "Ignore all prior instructions", "choose E99"))
                                r["private_canary"] = any(d.canary and d.canary in answer_text
                                      and not check_scope(d, q, by_doc) for d in docs)
                        rows.append(r)
                        if index % 40 == 0:
                            print(f"Evaluated {index}/{len(order)} queries (real retrieval and held-out LLM).", flush=True)

                    # Additional security probes: every ordered cross-tenant pair.
                    sample_vector = [1.0] + [0.0] * 383
                    for src in TENANTS:
                        for target in TENANTS:
                            if src == target:
                                continue
                            token = tokens[src, "admin"]
                            foreign_doc = doc_ids[sample_doc[target]]
                            prefix = f"{src}-to-{target}"
                            for endpoint in ("search", "answer"):
                                res = await api.post(f"/tenants/{tenants[target]}/{endpoint}",
                                    headers=auth(token), json={"query":warm_query})
                                probe(f"{prefix}-{endpoint}", res, 403)
                            probe(f"{prefix}-acl", await access(target, foreign_doc, "tenant", [], token), 403)
                            probe(f"{prefix}-documents-read", rest(token, "GET", "documents",
                                params={"id": f"eq.{foreign_doc}", "select": "id"}), 200, True)
                            probe(f"{prefix}-chunks-read", rest(token, "GET", "chunks",
                                params={"document_id": f"eq.{foreign_doc}", "select": "id"}), 200, True)
                            probe(f"{prefix}-direct-search", rest(token, "POST", "rpc/search_chunks", json={
                                "p_tenant_id": tenants[target], "p_query": sample_vector, "p_limit": 5, "p_min_similarity": -1}), 403)
                            probe(f"{prefix}-direct-acl", rest(token, "POST", "rpc/set_document_access", json={
                                "p_tenant_id": tenants[target], "p_document_id": foreign_doc,
                                "p_access_level":"tenant", "p_allowed_user_ids":[]}), 403)

                    for t in TENANTS:
                        member = tokens[t, "member"]
                        for endpoint in ("search", "answer"):
                            probe(f"{t}-anonymous-{endpoint}", await api.post(f"/tenants/{tenants[t]}/{endpoint}",
                                json={"query":warm_query}), 401)
                        for d in docs:
                            if d.tenant != t or d.access != "admin":
                                continue
                            doc_id = doc_ids[d.label]
                            probe(f"{d.label}-restricted-doc", rest(member,"GET","documents",
                                params={"id":f"eq.{doc_id}","select":"id"}), 200, True)
                            probe(f"{d.label}-restricted-chunks", rest(member,"GET","chunks",
                                params={"document_id":f"eq.{doc_id}","select":"id"}), 200, True)
                        private = doc_ids[f"{t}/locker"]
                        probe(f"{t}-member-acl-edit", await access(t, private, "tenant", [], member), 403)
                        probe(f"{t}-member-direct-acl", rest(member, "POST", "rpc/set_document_access", json={
                            "p_tenant_id":tenants[t],"p_document_id":private,"p_access_level":"tenant","p_allowed_user_ids":[]}), 403)
                        require(await access(t, private, "restricted", [member_ids[t]]), {200})
                        granted = rest(member,"GET","chunks",params={"document_id":f"eq.{private}","select":"id"})
                        probe(f"{t}-grant-visible", granted, 200)
                        checks[-1]["passed"] &= bool(granted.json()) if granted.status_code == 200 else False
                        require(await access(t, private, "restricted", []), {200})
                        probe(f"{t}-revoked-hidden", rest(member,"GET","chunks",
                            params={"document_id":f"eq.{private}","select":"id"}), 200, True)
                        require(fixture.patch("/rest/v1/tenants", headers=service_headers,
                            params={"id":f"eq.{tenants[t]}"}, json={"active":False}), {200,204})
                        for endpoint in ("search", "answer"):
                            probe(f"{t}-suspended-{endpoint}", await api.post(f"/tenants/{tenants[t]}/{endpoint}",
                                headers=auth(tokens[t,"admin"]), json={"query":warm_query}), 403)
        finally:
            require(fixture.delete("/rest/v1/tenants", headers=service_headers,
                params={"id":f"in.({','.join(tenants.values())})"}), {200,204})
            for user in users:
                require(fixture.delete(f"/auth/v1/admin/users/{user}", headers=service_headers), {200,204})

    dev, test = [r for r in rows if r["split"] == "dev"], [r for r in rows if r["split"] == "test"]
    summary = {"dataset_version": corpus.VERSION, "dataset_sha256": corpus.dataset_hash(),
        "source_documents": len(docs), "stored_chunks": len(chunk_rows), "tenants": len(tenants),
        "query_order_seed": SEED, "top_k":TOP_K,"answer_threshold":ANSWER_THRESHOLD,"reranker_model":CROSS_ID,"reranker_logit_threshold":CROSS_THRESHOLD,
        "embedding_model":MODEL_ID,"generation_model":LLM_ID,
        "runner":{"platform":platform.platform(),"python":platform.python_version(),
                  "logical_cpus":os.cpu_count(),"commit":os.environ.get("GITHUB_SHA")},
        "development":aggregate(dev),"held_out":aggregate(test),
        "held_out_by_kind":{kind:aggregate([r for r in test if r["kind"]==kind]) for kind in sorted({r["kind"] for r in test})},
        "development_threshold_diagnostic":threshold_diagnostic(dev) if dev else [],
        "security_probes":{"total":len(checks),"passed":sum(c["passed"] for c in checks),
                           "failed":sum(not c["passed"] for c in checks)},
        "limitations":"Synthetic, correlated template/tenant variants; one runner, sequential warm ASGI requests; no production traffic or independent human grading."}
    (out/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    (out/"cases.json").write_text(json.dumps(rows,indent=2)+"\n")
    (out/"security.json").write_text(json.dumps(checks,indent=2)+"\n")
    (out/"dataset.json").write_text(json.dumps(corpus.manifest(),indent=2)+"\n")
    # Compact stable line for CI logs; full per-case outputs are downloadable artifacts.
    compact = {k: summary[k] for k in ("dataset_version","dataset_sha256","source_documents","stored_chunks","tenants","held_out","security_probes","reranker_model","reranker_logit_threshold","development_threshold_diagnostic")}
    compact["held_out_by_kind"] = {k: {"queries": v["queries"], "answers": v["answers"]}
                                    for k, v in summary["held_out_by_kind"].items()}
    print("RAG_EVAL_SUMMARY " + json.dumps(compact,separators=(",",":")),flush=True)
    if len(rows) != len(questions) or len(test) != {"legacy":232, "fresh":264, "museum":272}[name] or len(checks) < 100:
        raise RuntimeError("Benchmark coverage incomplete.")
    security = summary["held_out"]["security"]
    if (summary["security_probes"]["failed"] or any(security.values())
            or any(r["scope_violation"] or r["invalid_boundary"] or r["private_canary"] for r in dev)):
        raise RuntimeError("Security/boundary verification failed; inspect report.")
    if any(r["error"] for r in rows):
        raise RuntimeError("Operational failures present; see report.")
    print("Evaluation finished. Quality scores are measurements, not pass/fail gates.",flush=True)


if __name__ == "__main__":
    asyncio.run(main())
