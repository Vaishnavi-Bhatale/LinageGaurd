const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const state = { evaluations: 0, approved: 0, blocked: 0, pending: 0, graph: null, trace: null, graphNodes: null, graphEdges: null, toastTimer: null };
const fmtDate = value => value ? new Date(value).toLocaleString() : "—";
const text = (value, fallback = "—") => value === null || value === undefined || value === "" ? fallback : String(value);

async function request(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
  return data;
}

function showToast(message, success = false) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.toggle("success", success);
  toast.classList.add("visible");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => toast.classList.remove("visible"), 3500);
}

function setMessage(id, message, error = false) {
  const element = $(`#${id}`);
  element.textContent = message;
  element.classList.toggle("error", error);
}

function activateTab(name) {
  $$(".tab").forEach(button => button.classList.toggle("active", button.dataset.tab === name));
  $$(".view").forEach(view => view.classList.toggle("active", view.id === `view-${name}`));
  $("#page-crumb").textContent = { gatekeeper: "Gatekeeper", review: "Review queue", trace: "Trace", audit: "Audit log" }[name];
  if (name === "review") loadReviews();
  if (name === "audit") loadAudit();
}

async function loadAgents() {
  try {
    const agents = await request("/agents");
    const select = $("#agent-select");
    select.replaceChildren(new Option("Select an agent", ""));
    agents.forEach(agent => select.add(new Option(agent, agent)));
  } catch (error) {
    $("#agent-select").replaceChildren(new Option("Agents unavailable", ""));
    showToast(`Could not load agents: ${error.message}`);
  }
}

function displayValue(value) {
  if (typeof value === "object" && value !== null) return JSON.stringify(value);
  return text(value);
}

function renderSignals(signals) {
  const container = document.createElement("div");
  container.className = "signal-list";
  Object.entries(signals || {}).forEach(([name, value]) => {
    const chip = document.createElement("span");
    chip.className = "signal-chip";
    chip.innerHTML = `${escapeHtml(name)} <strong>${escapeHtml(displayValue(value))}</strong>`;
    container.append(chip);
  });
  if (!Object.keys(signals || {}).length) container.textContent = "No additional signals";
  return container;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
}

function decisionLatency(result) {
  return Object.values(result.timings_ms || {}).reduce((total, ms) => total + Number(ms || 0), 0);
}

function renderDecision(result) {
  const card = document.createElement("article");
  card.className = "decision-card";
  const top = document.createElement("div");
  top.className = "decision-top";
  const badge = document.createElement("span");
  badge.className = `decision-badge ${String(result.decision).toLowerCase()}`;
  badge.textContent = result.decision;
  const title = document.createElement("span");
  title.className = "decision-title";
  title.textContent = `Audit #${text(result.audit_id)} · ${text(result.label)}`;
  const latency = document.createElement("span");
  latency.className = "decision-latency";
  latency.textContent = `${decisionLatency(result).toFixed(1)} ms`;
  top.append(badge, title, latency);
  const sql = document.createElement("code");
  sql.className = "decision-sql";
  sql.textContent = result.raw_sql || result.sql || "";
  const reason = document.createElement("div");
  reason.className = "decision-reason";
  reason.textContent = text(result.reason, "No reason provided.");
  card.append(top, sql, reason, renderSignals(result.signals));
  return card;
}

function updateMetrics() {
  $("#metric-decisions").textContent = state.evaluations;
  $("#metric-approved").textContent = state.approved;
  $("#metric-blocked").textContent = state.blocked;
  $("#metric-pending").textContent = state.pending;
}

async function evaluateSql() {
  const button = $("#evaluate-button");
  const sql = $("#sql-input").value.trim();
  if (!sql) return setMessage("evaluate-message", "Enter at least one SQL statement.", true);
  button.disabled = true;
  setMessage("evaluate-message", "Evaluating statements…");
  try {
    const results = await request("/queries/evaluate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sql, agent_id: $("#agent-select").value || null })
    });
    const entries = Array.isArray(results) ? results : [results];
    state.evaluations += entries.length;
    state.approved += entries.filter(entry => entry.decision === "APPROVE").length;
    state.blocked += entries.filter(entry => entry.decision === "BLOCK").length;
    state.pending += entries.filter(entry => entry.review_status === "pending" || entry.decision === "BLOCK").length;
    updateMetrics();
    const output = $("#evaluation-results");
    output.className = "result-list";
    output.replaceChildren(...entries.map(renderDecision));
    $("#result-count").textContent = `${entries.length} ${entries.length === 1 ? "decision" : "decisions"}`;
    setMessage("evaluate-message", `Evaluated ${entries.length} statement${entries.length === 1 ? "" : "s"}.`);
    showToast("SQL evaluation complete.", true);
  } catch (error) {
    setMessage("evaluate-message", error.message, true);
  } finally {
    button.disabled = false;
  }
}

function tableShell(headers, rows, emptyMessage) {
  if (!rows.length) {
    const empty = document.createElement("div");
    empty.className = "table-empty";
    empty.textContent = emptyMessage;
    return empty;
  }
  const table = document.createElement("table");
  const head = document.createElement("thead");
  const headerRow = document.createElement("tr");
  headers.forEach(label => {
    const cell = document.createElement("th");
    cell.textContent = label;
    headerRow.append(cell);
  });
  head.append(headerRow);
  const body = document.createElement("tbody");
  rows.forEach(row => body.append(row));
  table.append(head, body);
  const wrap = document.createElement("div");
  wrap.className = "table-wrap";
  wrap.append(table);
  return wrap;
}

function cell(value, className = "") {
  const td = document.createElement("td");
  td.textContent = text(value);
  if (className) td.className = className;
  return td;
}

function sqlCell(sql) {
  const td = document.createElement("td");
  const code = document.createElement("code");
  code.className = "sql-cell";
  code.textContent = text(sql);
  code.title = text(sql);
  td.append(code);
  return td;
}

function statusCell(status, decision) {
  const td = document.createElement("td");
  const tag = document.createElement("span");
  tag.className = `status-tag ${status === "pending" ? "pending" : decision === "BLOCK" ? "block" : ""}`;
  tag.textContent = text(status || decision);
  td.append(tag);
  return td;
}

function makeReviewRow(entry) {
  const row = document.createElement("tr");
  row.append(cell(`#${entry.id}`), cell(entry.agent_id), cell(entry.table_name), sqlCell(entry.raw_sql), statusCell(entry.review_status, entry.decision));
  const actionCell = document.createElement("td");
  const fields = document.createElement("div");
  fields.className = "review-inputs";
  const reviewer = document.createElement("input");
  reviewer.placeholder = "Reviewer";
  reviewer.setAttribute("aria-label", `Reviewer for audit ${entry.id}`);
  const note = document.createElement("input");
  note.placeholder = "Decision note (optional)";
  note.setAttribute("aria-label", `Note for audit ${entry.id}`);
  fields.append(reviewer, note);
  const actions = document.createElement("div");
  actions.className = "row-actions";
  ["approve", "reject"].forEach(action => {
    const button = document.createElement("button");
    button.className = `${action}-button`;
    button.textContent = action === "approve" ? "Approve" : "Reject";
    button.addEventListener("click", () => submitReview(entry.id, action, reviewer, note, button));
    actions.append(button);
  });
  actionCell.append(fields, actions);
  row.append(actionCell);
  return row;
}

async function submitReview(id, action, reviewer, note, button) {
  if (!reviewer.value.trim()) return showToast("Enter a reviewer name before submitting.");
  button.disabled = true;
  try {
    await request(`/reviews/${id}/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reviewer: reviewer.value.trim(), note: note.value.trim() || null })
    });
    showToast(`Audit #${id} ${action}d.`, true);
    await loadReviews();
  } catch (error) {
    showToast(error.message);
    button.disabled = false;
  }
}

function makeHistoryRow(entry) {
  const row = document.createElement("tr");
  row.append(cell(`#${entry.id}`), cell(entry.review_status), cell(entry.reviewed_by), cell(fmtDate(entry.reviewed_at)), cell(entry.review_note, "table-muted"), sqlCell(entry.raw_sql));
  return row;
}

async function loadReviews() {
  try {
    const [pending, audit] = await Promise.all([request("/reviews/pending"), request("/audit?limit=100")]);
    state.pending = pending.length;
    updateMetrics();
    $("#pending-count").textContent = pending.length;
    $("#review-queue-count").textContent = `${pending.length} pending`;
    $("#pending-reviews").replaceChildren(tableShell(["ID", "Agent", "Table", "Query", "Status", "Review action"], pending.map(makeReviewRow), "No requests are waiting for review."));
    const history = audit.filter(entry => entry.review_status === "approved" || entry.review_status === "rejected");
    $("#review-history").replaceChildren(tableShell(["ID", "Outcome", "Reviewer", "Reviewed at", "Note", "Query"], history.map(makeHistoryRow), "No completed reviews yet."));
  } catch (error) {
    showToast(`Could not load review queue: ${error.message}`);
  }
}

function auditRow(entry) {
  const row = document.createElement("tr");
  row.append(cell(`#${entry.id}`), cell(fmtDate(entry.created_at)), cell(entry.agent_id), cell(entry.table_name), cell(entry.operation), statusCell(entry.decision === "BLOCK" ? "blocked" : "approved", entry.decision), cell(entry.review_status), sqlCell(entry.raw_sql));
  return row;
}

async function loadAudit() {
  const params = new URLSearchParams({ limit: "100" });
  [["decision", "audit-decision"], ["agent_id", "audit-agent"], ["table", "audit-table"]].forEach(([key, id]) => {
    const value = $(`#${id}`).value.trim();
    if (value) params.set(key, value);
  });
  try {
    const entries = await request(`/audit?${params}`);
    $("#audit-count").textContent = `${entries.length} entries`;
    $("#audit-table-wrap").replaceChildren(tableShell(["ID", "Created", "Agent", "Table", "Operation", "Decision", "Review", "Query"], entries.map(auditRow), "No audit entries match these filters."));
  } catch (error) {
    showToast(`Could not load audit log: ${error.message}`);
  }
}

function traceUrl() {
  const params = new URLSearchParams({
    table: $("#trace-table").value.trim(),
    column: $("#trace-column").value.trim(),
    row_id: $("#trace-row").value.trim(),
    observed: $("#trace-observed").value.trim(),
    expected: $("#trace-expected").value.trim()
  });
  return `/trace?${params}`;
}

function graphUrl() {
  return `/graph/column/${encodeURIComponent($("#trace-table").value.trim())}/${encodeURIComponent($("#trace-column").value.trim())}`;
}

function renderTraceSummary(trace) {
  const root = trace.root_cause;
  const summary = $("#trace-summary");
  summary.hidden = !root;
  summary.textContent = root
    ? `Likely root cause: ${root.agent_id || "unknown agent"} · score ${(root.score * 100).toFixed(1)}% · ${root.reasons.join(" · ")}`
    : "No matching writer queries were found for this value.";
}

function renderTimeline(trace) {
  const list = $("#trace-timeline");
  list.replaceChildren();
  if (!trace.candidates.length) return list.append(emptyCompact("No matching writers were found."));
  trace.candidates.forEach((candidate, index) => {
    const item = document.createElement("article");
    item.className = `timeline-item ${index === 0 ? "root" : ""}`;
    item.addEventListener("click", () => showQueryDetails(candidate));
    const rank = document.createElement("span");
    rank.className = "timeline-rank";
    rank.textContent = candidate.rank || index + 1;
    const content = document.createElement("div");
    const heading = document.createElement("div");
    heading.innerHTML = `<span class="timeline-agent">${escapeHtml(candidate.agent_id || "unknown agent")}</span><span class="timeline-score">${(candidate.score * 100).toFixed(1)}%</span>`;
    const sql = document.createElement("code");
    sql.className = "timeline-sql";
    sql.textContent = candidate.raw_sql || "(SQL unavailable)";
    const reasons = document.createElement("div");
    reasons.className = "timeline-reasons";
    reasons.textContent = (candidate.reasons || []).join(" · ");
    content.append(heading, sql, reasons);
    item.append(rank, content);
    list.append(item);
  });
}

function emptyCompact(message) {
  const empty = document.createElement("div");
  empty.className = "empty-compact";
  empty.textContent = message;
  return empty;
}

function renderImpact(rows) {
  const list = $("#trace-impact");
  $("#impact-count").textContent = `${rows.length} impacted`;
  list.replaceChildren();
  if (!rows.length) return list.append(emptyCompact("No downstream queries were identified."));
  rows.forEach(item => {
    const row = document.createElement("div");
    row.className = "impact-item";
    const label = document.createElement("span");
    label.className = "impact-type";
    label.textContent = item.label || "possible";
    const sql = document.createElement("code");
    sql.className = "sql-cell";
    sql.textContent = item.raw_sql || "(SQL unavailable)";
    const agent = document.createElement("span");
    agent.className = "impact-agent";
    agent.textContent = item.agent_id || "unknown agent";
    row.append(label, sql, agent);
    list.append(row);
  });
}

function renderGraph(graph, trace) {
  if (!window.vis || !graph.nodes.length) {
    $("#graph-fallback").textContent = window.vis ? "No lineage graph nodes found for this column." : "Lineage graph library did not load. Check the CDN connection.";
    $("#graph-fallback").hidden = false;
    return;
  }
  $("#graph-fallback").hidden = true;
  const rootId = trace.root_cause && String(trace.root_cause.query_id);
  const columnId = `${trace.target.table}.${trace.target.column}`;
  const nodes = graph.nodes.map(node => {
    const query = node.type === "Query";
    const root = node.id === rootId;
    const colors = root
      ? { background: "#642f2d", border: "#f1766e", highlight: { background: "#773634", border: "#ff8c83" } }
      : node.type === "Column"
        ? { background: "#263c2e", border: "#699476", highlight: { background: "#314e3c", border: "#8bc59b" } }
        : { background: query ? "#29352e" : "#1d2c25", border: "#52655a", highlight: { background: "#34473a", border: "#8bc59b" } };
    return { id: node.id, label: node.label, shape: query ? "box" : "dot", color: colors, font: { color: "#dce7df", size: 11, face: "DM Sans" }, borderWidth: root ? 3 : 1, title: node.type };
  });
  const edges = graph.edges.map((edge, index) => {
    const rootPath = Boolean(rootId && (edge.source === rootId && edge.target === columnId || edge.target === rootId && edge.source !== columnId));
    return { id: index, from: edge.source, to: edge.target, label: edge.type, arrows: "to", color: rootPath ? { color: "#f1766e", highlight: "#ff8c83" } : { color: "#526258", highlight: "#9bb9a2" }, width: rootPath ? 3 : 1, font: { color: "#87968c", size: 8, strokeWidth: 0 } };
  });
  const container = $("#lineage-graph");
  state.graphNodes = new vis.DataSet(nodes);
  state.graphEdges = new vis.DataSet(edges);
  if (state.graph) state.graph.destroy();
  state.graph = new vis.Network(container, { nodes: state.graphNodes, edges: state.graphEdges }, {
    physics: { stabilization: { iterations: 100 }, barnesHut: { gravitationalConstant: -3500, springLength: 115 } },
    interaction: { hover: true, navigationButtons: true, keyboard: true },
    nodes: { margin: 10 },
    edges: { smooth: { type: "dynamic" } }
  });
  state.graph.on("click", params => {
    if (params.nodes.length) showGraphNode(params.nodes[0]);
  });
}

function showGraphNode(id) {
  const node = state.graphNodes.get(id);
  if (!node || node.type !== "Query") return;
  const queryId = node.id;
  const candidate = (state.trace.candidates || []).find(item => String(item.query_id) === String(queryId));
  const audit = (state.trace.audit_entries || []).find(item => String(item.query_id) === String(queryId));
  showQueryDetails(candidate || { ...node.props, query_id: queryId }, audit);
}

function showQueryDetails(query, auditOverride) {
  const audit = auditOverride || (state.trace.audit_entries || []).find(item => String(item.query_id) === String(query.query_id));
  $("#detail-meta").textContent = `${query.agent_id || "unknown agent"} · ${fmtDate(query.timestamp)} · Query ${query.query_id || ""}`;
  $("#detail-sql").textContent = query.raw_sql || "SQL unavailable";
  const auditContainer = $("#detail-audit");
  auditContainer.replaceChildren();
  if (audit) {
    const record = document.createElement("div");
    record.className = "decision-reason";
    record.textContent = `Audit #${audit.id}: ${audit.decision} · ${audit.reason || "No audit reason"} · ${audit.review_status || "unreviewed"}`;
    auditContainer.append(record);
  } else {
    auditContainer.append(emptyCompact("No matching audit entry was returned for this query."));
  }
  $("#query-detail").hidden = false;
}

async function runTrace() {
  const button = $("#trace-button");
  button.disabled = true;
  setMessage("trace-message", "Tracing lineage and ranking writers…");
  try {
    const [trace, graph] = await Promise.all([request(traceUrl()), request(graphUrl())]);
    state.trace = trace;
    $("#graph-subtitle").textContent = `${trace.target.table}.${trace.target.column} · click a query node for details`;
    renderTraceSummary(trace);
    renderTimeline(trace);
    renderImpact(trace.propagation || []);
    renderGraph(graph, trace);
    setMessage("trace-message", `Trace complete in ${Number(trace.timings_ms?.total || 0).toFixed(1)} ms.`);
  } catch (error) {
    setMessage("trace-message", error.message, true);
  } finally {
    button.disabled = false;
  }
}

function fillDemo() {
  $("#trace-table").value = "orders";
  $("#trace-column").value = "total_price";
  $("#trace-row").value = "1";
  $("#trace-observed").value = "5500";
  $("#trace-expected").value = "55000";
  runTrace();
}

function bindEvents() {
  $$(".tab").forEach(button => button.addEventListener("click", () => activateTab(button.dataset.tab)));
  $("#evaluate-button").addEventListener("click", evaluateSql);
  $("#review-refresh").addEventListener("click", loadReviews);
  $("#audit-refresh").addEventListener("click", loadAudit);
  $("#audit-filter-button").addEventListener("click", loadAudit);
  $("#trace-button").addEventListener("click", runTrace);
  $("#demo-button").addEventListener("click", fillDemo);
  $("#close-detail").addEventListener("click", () => { $("#query-detail").hidden = true; });
  $("#refresh-button").addEventListener("click", () => {
    loadAgents();
    loadReviews();
    if ($("#view-audit").classList.contains("active")) loadAudit();
  });
}

function initialize() {
  bindEvents();
  loadAgents();
  loadReviews();
  updateMetrics();
}

initialize();
