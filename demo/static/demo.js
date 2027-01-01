"use strict";
const $ = (id) => document.getElementById(id);
const state = { token: null, persona: null, lastDoc: null, busy: false };
const examples = Array.from(document.querySelectorAll("[data-query]"));

function notice(id, message, kind = "") {
  const node = $(id);
  node.textContent = message;
  node.className = "notice" + (kind ? " " + kind : "");
}

function badge(id, label, kind) {
  const node = $(id);
  node.textContent = label;
  node.className = "chip " + kind;
}

function controls() {
  const enabled = !!state.token && !state.busy;
  for (const id of ["target", "question", "answer", "search", "file", "upload"]) $(id).disabled = !enabled;
  for (const e of examples) e.disabled = !enabled;
  $("share").disabled = !enabled || !state.lastDoc || state.lastDoc.tenant !== $("target").value;
  $("login").disabled = state.busy;
  $("persona").disabled = state.busy;
  $("lock").disabled = state.busy;
  $("result-panel").setAttribute("aria-busy", String(state.busy));
  badge("request-state", state.busy ? "Processing" : enabled ? "Authenticated" : "Locked", enabled && !state.busy ? "good" : "neutral");
}

function resetResponse(message = "Start a session, select a target tenant, and ask a question.") {
  $("result-heading").textContent = "Response";
  $("result-meta").textContent = "No request sent";
  badge("result-badge", "Waiting", "neutral");
  const response = $("response");
  response.className = "response empty";
  response.replaceChildren();
  const strong = document.createElement("strong"); strong.textContent = "Ready when you are";
  const p = document.createElement("p"); p.textContent = message;
  response.append(strong,p);
  $("citation-section").hidden = true;
  $("citations").replaceChildren();
}

function lock() {
  state.token = null; state.persona = null; state.lastDoc = null;
  $("code").value = "";
  $("target").replaceChildren(new Option("Start a session", ""));
  $("active-persona").textContent = "";
  $("session-info").hidden = true;
  $("login").textContent = "Start session";
  $("file").value = "";
  $("question").value = "";
  notice("session-status","");
  notice("upload-status","");
  resetResponse();
  controls();
}

// Never render untrusted document excerpts or errors as HTML.
async function call(path, init = {}) {
  const started = performance.now();
  const response = await fetch(path, {
    cache: "no-store", credentials: "omit", redirect: "error", ...init,
  });
  let data;
  try { data = await response.json(); }
  catch { data = {detail:"Server returned an unexpected response."}; }
  return {ok:response.ok, status:response.status, data, ms:Math.round(performance.now()-started)};
}

function detail(data) {
  if (typeof data.detail === "string") return data.detail;
  if (data.detail && typeof data.detail.message === "string") return data.detail.message;
  return "The request could not be completed.";
}

function api(path, method, body, extraHeaders = {}) {
  const tenant = encodeURIComponent($("target").value);
  return call("/api/tenants/" + tenant + "/" + path, {
    method, headers:{"Authorization":"Bearer "+state.token, ...extraHeaders}, body,
  });
}

$("unlock-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const code = $("code").value;
  state.busy = true; controls(); notice("session-status","Unlocking session…");
  try {
    const result = await call("/demo/session", {method:"POST", headers:{
      "Authorization":"Bearer "+code, "Content-Type":"application/json"},
      body: JSON.stringify({persona:$("persona").value})});
    if (!result.ok) {
      notice("session-status",detail(result.data),"error");
      return;
    }
    // Keep only active real user JWT in memory. Never persist the unlock code/token.
    state.token = result.data.access_token;
    state.persona = result.data.persona;
    state.lastDoc = null;
    $("target").replaceChildren(...result.data.tenants.map(t => new Option(t.name,t.id)));
    $("target").value = state.persona.tenant_id;
    $("active-persona").textContent = state.persona.name;
    $("session-info").hidden = false;
    $("login").textContent = "Switch session";
    $("code").value = "";
    $("file").value = "";
    $("question").value = "";
    notice("session-status","Identity verified. Request scope can now be changed.","success");
    notice("upload-status","");
    resetResponse("Choose a preset or ask a question.");
  } catch (_) { notice("session-status","Could not connect to the local launcher.","error"); }
  finally { $("code").value = ""; state.busy = false; controls(); }
});
$("lock").addEventListener("click", lock);
$("target").addEventListener("change", () => {
  state.lastDoc = null;
  resetResponse("Target tenant changed. Send a request to test its access boundary.");
  notice("upload-status","");
  controls();
});
for (const button of examples) button.addEventListener("click", () => {
  $("question").value = button.dataset.query;
  $("question").focus();
});

function sourceCard(item, index, mode) {
  const card = document.createElement("article"); card.className = "citation";
  const head = document.createElement("div"); head.className = "citation-head";
  const title = document.createElement("b");
  title.textContent = (mode === "answer" ? "[" + index + "] " : "") + item.filename;
  const score = document.createElement("span");
  score.textContent = "Chunk cosine: " + Number(item.similarity).toFixed(3);
  head.append(title,score);
  const quote = document.createElement("p"); quote.textContent = mode === "answer" ? item.quote : item.content;
  const metadata = document.createElement("small");
  metadata.textContent = "Chunk " + item.chunk_index + (item.source_page ? " · Page " + item.source_page : "")
    + " · " + item.source_method + (mode === "answer" ? " · Characters " + item.char_start + "–" + item.char_end : "");
  card.append(head,quote,metadata);
  return card;
}

function showResult(result, mode) {
  const response = $("response"), d = result.data;
  $("result-heading").textContent = mode === "answer" ? "Response" : "Authorized retrieval results";
  $("result-meta").textContent = "HTTP " + result.status + " · " + result.ms + " ms";
  $("citations").replaceChildren();
  $("citation-section").hidden = true;
  response.className = "response";
  if (!result.ok) {
    badge("result-badge",result.status === 403 ? "Access denied" : result.status === 401 ? "Unauthorized" : "Request failed","bad");
    response.className = "response problem";
    response.textContent = detail(d);
    return;
  }
  if (mode === "answer") {
    response.textContent = d.answer;
    badge("result-badge",d.status === "answered" ? "Answered" : "Abstained",d.status === "answered" ? "good" : "warn");
    $("result-meta").textContent += " · " + d.matched_chunks + " retrieved chunks · " + d.evidence_candidates + " eligible spans";
    if (d.reason) $("result-meta").textContent += " · " + d.reason.replaceAll("_"," ");
    const quotes = Array.isArray(d.citations) ? d.citations : [];
    if (quotes.length) {
      $("citation-section").hidden = false;
      $("citation-heading").textContent = "Verified source excerpts";
      $("citations").append(...quotes.map((c,i)=>sourceCard(c,i+1,mode)));
    }
  } else {
    const matches = Array.isArray(d.matches) ? d.matches : [];
    badge("result-badge",matches.length + " permitted chunks","good");
    response.textContent = matches.length ? "These chunks were returned by permission-scoped vector retrieval, before sentence reranking." : "No eligible chunks matched the request.";
    if (matches.length) {
      $("citation-section").hidden = false;
      $("citation-heading").textContent = "Retrieved chunks";
      $("citations").append(...matches.map((c,i)=>sourceCard(c,i+1,mode)));
    }
  }
}

async function question(mode) {
  if (!state.token || state.busy || !$("question").reportValidity()) return;
  state.busy = true; controls();
  badge("result-badge","Processing","neutral");
  $("result-meta").textContent = "Waiting for local API";
  $("response").className = "response";
  $("response").textContent = mode === "answer" ? "Retrieving and selecting evidence…" : "Retrieving authorized chunks…";
  $("citation-section").hidden = true; $("citations").replaceChildren();
  try {
    showResult(await api(mode,"POST",JSON.stringify({query:$("question").value,top_k:5}),
      {"Content-Type":"application/json"}), mode);
  } catch (_) {
    $("response").className = "response problem"; $("response").textContent = "Local API unavailable.";
    badge("result-badge","Request failed","bad");
  } finally {state.busy = false; controls();}
}
$("query-form").addEventListener("submit", e=>{e.preventDefault();question("answer");});
$("search").addEventListener("click", ()=>question("search"));

$("upload-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!state.token || state.busy) return;
  const file = $("file").files[0];
  if (!file) return;
  if (file.size > 10 * 1024 * 1024) { notice("upload-status","Maximum file size is 10 MiB.","error");return; }
  state.lastDoc = null; state.busy = true; controls(); notice("upload-status","Extracting text and embedding chunks…");
  try {
    const result = await api("documents","POST",file,{"X-Filename":file.name});
    if (!result.ok) {notice("upload-status","HTTP "+result.status+" · "+detail(result.data),"error");return;}
    state.lastDoc = {id:result.data.document_id, tenant:$("target").value};
    notice("upload-status",file.name+" · "+result.data.chunk_count+" chunks · "+
      (result.data.created ? "Private draft saved. Share explicitly to grant tenant-wide access." :
       "Existing duplicate returned; its access has not changed."),"success");
  } catch (_) {notice("upload-status","Upload failed. Use a supported file with an ASCII filename.","error");}
  finally {state.busy = false;controls();}
});

$("share").addEventListener("click", async () => {
  if (!state.token || state.busy || !state.lastDoc || state.lastDoc.tenant !== $("target").value) return;
  if (!window.confirm("Grant all authenticated members of this tenant access to this document?")) return;
  state.busy = true; controls();
  try {
    const result = await api("documents/"+encodeURIComponent(state.lastDoc.id)+"/access","PUT",
      JSON.stringify({access_level:"tenant",allowed_user_ids:[]}),{"Content-Type":"application/json"});
    if (!result.ok) {notice("upload-status","HTTP "+result.status+" · "+detail(result.data),"error");return;}
    notice("upload-status","Tenant-wide internal access granted. No public access was created.","success");
    state.lastDoc = null;
  } catch (_) {notice("upload-status","Sharing request failed.","error");}
  finally {state.busy = false;controls();}
});
controls();
