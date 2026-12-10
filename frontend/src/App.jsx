import { useEffect, useState } from "react";
import { apiFetch, clearSession, getSession, saveSession } from "./api.js";

const TABS = [
  { id: "chat", label: "AI Assistant" },
  { id: "orders", label: "Orders" },
  { id: "inventory", label: "Inventory" },
  { id: "customers", label: "Customers" },
  { id: "approvals", label: "Approvals" },
  { id: "audit", label: "Audit Log" },
];

const QUICK_PROMPTS = [
  "Which products are below 50 in stock?",
  "Show me all pending orders",
  "Cancel order 5, the customer changed their mind",
];

function StatusBadge({ status }) {
  const cls =
    status === "delivered" || status === "ok" || status === "approved"
      ? "badge ok"
      : status === "cancelled" || status === "denied" || status === "rejected"
      ? "badge danger"
      : "badge warn";
  return <span className={cls}>{status}</span>;
}

export default function App() {
  const [session, setSession] = useState(() => getSession());
  const [tab, setTab] = useState("chat");

  // Login state
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState("");

  // Token modal/panel
  const [mcpToken, setMcpToken] = useState("");
  const [copied, setCopied] = useState(false);

  // Chat state
  const [messages, setMessages] = useState([]);
  const [chatInput, setChatInput] = useState("");
  const [threadId, setThreadId] = useState(null);
  const [chatBusy, setChatBusy] = useState(false);

  // Data state
  const [orders, setOrders] = useState([]);
  const [statusFilter, setStatusFilter] = useState("");
  const [selectedOrder, setSelectedOrder] = useState(null);
  const [products, setProducts] = useState([]);
  const [reports, setReports] = useState(null);
  const [customers, setCustomers] = useState([]);
  const [approvals, setApprovals] = useState([]);
  const [approvalsMsg, setApprovalsMsg] = useState("");
  const [notes, setNotes] = useState({});
  const [auditEntries, setAuditEntries] = useState([]);
  const [tabError, setTabError] = useState("");

  const handleLogout = () => {
    clearSession();
    setSession(null);
    setMessages([]);
    setThreadId(null);
    setMcpToken("");
  };

  async function handleLogin(e) {
    e.preventDefault();
    setLoginError("");
    const res = await apiFetch("/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    if (!res.ok) {
      setLoginError(res.data.detail || "Login failed.");
      return;
    }
    saveSession(res.data.access_token, res.data.user);
    setSession({ token: res.data.access_token, user: res.data.user });
    setPassword("");
  }

  async function generateMcpToken() {
    setCopied(false);
    const res = await apiFetch(
      "/auth/mcp-token",
      { method: "POST", body: JSON.stringify({ ttl_seconds: 900 }) },
      handleLogout
    );
    if (res.ok) setMcpToken(res.data.mcp_token);
  }

  async function sendChat(text) {
    const trimmed = text.trim();
    if (!trimmed || chatBusy) return;
    setChatInput("");
    setMessages((prev) => [...prev, { role: "user", text: trimmed }]);
    setChatBusy(true);
    const res = await apiFetch(
      "/chat",
      { method: "POST", body: JSON.stringify({ message: trimmed, thread_id: threadId }) },
      handleLogout
    );
    setChatBusy(false);
    if (!res.ok) {
      setMessages((prev) => [
        ...prev,
        { role: "assistant", text: `Error: ${res.data.detail || "Chat failed."}`, tools: [] },
      ]);
      return;
    }
    setThreadId(res.data.thread_id);
    setMessages((prev) => [
      ...prev,
      {
        role: "assistant",
        text: res.data.reply,
        tools: res.data.tools || [],
        warnings: res.data.warnings || [],
        blocked: Boolean(res.data.blocked),
      },
    ]);
  }

  async function loadTab(currentTab) {
    if (!session) return;
    setTabError("");
    if (currentTab === "orders") {
      const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
      const res = await apiFetch(`/orders${qs}`, {}, handleLogout);
      if (!res.ok) setTabError(res.data.detail || "Failed to load orders.");
      else setOrders(res.data.orders || []);
    } else if (currentTab === "inventory") {
      const [prodRes, repRes] = await Promise.all([
        apiFetch("/products", {}, handleLogout),
        apiFetch("/reports/summary", {}, handleLogout),
      ]);
      if (!prodRes.ok) setTabError(prodRes.data.detail || "Failed to load products.");
      else setProducts(prodRes.data.products || []);
      setReports(repRes.ok ? repRes.data : null);
    } else if (currentTab === "customers") {
      const res = await apiFetch("/customers", {}, handleLogout);
      if (!res.ok) setTabError(res.data.detail || "Failed to load customers.");
      else setCustomers(res.data.customers || []);
    } else if (currentTab === "approvals") {
      const res = await apiFetch("/approvals", {}, handleLogout);
      if (res.status === 403) setTabError("Manager role required to view and decide approvals.");
      else if (!res.ok) setTabError(res.data.detail || "Failed to load approvals.");
      else setApprovals(res.data.approvals || []);
    } else if (currentTab === "audit") {
      const res = await apiFetch("/audit-log", {}, handleLogout);
      if (res.status === 403) setTabError("Manager role required to view audit log.");
      else if (!res.ok) setTabError(res.data.detail || "Failed to load audit log.");
      else setAuditEntries(res.data.entries || []);
    }
  }

  useEffect(() => {
    loadTab(tab);
  }, [tab, statusFilter, session]);

  async function inspectOrder(orderId) {
    const res = await apiFetch(`/orders/${orderId}`, {}, handleLogout);
    if (res.ok) setSelectedOrder(res.data);
  }

  async function decideApproval(id, approve) {
    setApprovalsMsg("");
    const res = await apiFetch(
      `/approvals/${id}/decide`,
      { method: "POST", body: JSON.stringify({ approve, note: notes[id] || null }) },
      handleLogout
    );
    if (!res.ok) {
      setApprovalsMsg(res.data.detail || "Decision failed.");
      return;
    }
    setApprovalsMsg(`Approval #${id} ${res.data.status}.`);
    loadTab("approvals");
  }

  if (!session) {
    return (
      <div className="auth-page">
        <section className="auth-card">
          <div className="auth-header">
            <h1>ERP MCP Console</h1>
            <div className="muted">RBAC · Human-in-the-Loop Approvals · Audit Trail</div>
          </div>
          <form onSubmit={handleLogin} className="auth-form">
            <div className="field">
              <label htmlFor="login-username">Username</label>
              <input
                id="login-username"
                type="text"
                placeholder="e.g. op1 or alice"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoComplete="username"
                required
              />
            </div>
            <div className="field">
              <label htmlFor="login-password">Password</label>
              <input
                id="login-password"
                type="password"
                placeholder="Enter your password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                required
              />
            </div>
            <button type="submit" className="auth-submit">
              Sign in
            </button>
          </form>
          {loginError && <div className="error" style={{ textAlign: "center" }}>{loginError}</div>}
        </section>
      </div>
    );
  }

  return (
    <div className="layout">
      <header className="header">
        <div>
          <h1>ERP MCP — Operations &amp; AI Console</h1>
          <div className="muted">Every write requires human approval · Every call is audited</div>
        </div>
        <div className="row">
          <span className="badge">
            {session.user.username} ({session.user.role} · user:{session.user.id})
          </span>
          <button className="secondary" onClick={generateMcpToken}>
            Mint CLI Token
          </button>
          <button className="secondary" onClick={handleLogout}>
            Log out
          </button>
        </div>
      </header>

      {mcpToken && (
        <div className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <strong>15m MCP Token (for CLI agent)</strong>
            <div className="row">
              <button
                className="secondary"
                onClick={async () => {
                  await navigator.clipboard.writeText(`$env:MCP_TOKEN = "${mcpToken}"`);
                  setCopied(true);
                }}
              >
                {copied ? "Copied!" : "Copy PowerShell"}
              </button>
              <button className="secondary" onClick={() => setMcpToken("")}>
                Hide
              </button>
            </div>
          </div>
          <pre>{`$env:MCP_TOKEN = "${mcpToken}"`}</pre>
        </div>
      )}

      <nav className="tabs">
        {TABS.map((t) => (
          <button
            key={t.id}
            className={`tab ${tab === t.id ? "active" : ""}`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      {tab === "chat" && (
        <section className="card">
          <h2>AI Assistant (Qwen via MCP)</h2>
          <div className="row" style={{ marginBottom: "0.75rem" }}>
            {QUICK_PROMPTS.map((q) => (
              <button key={q} className="secondary" onClick={() => sendChat(q)} disabled={chatBusy}>
                {q}
              </button>
            ))}
          </div>
          <div className="chat-box">
            {messages.length === 0 && (
              <div className="muted">
                Ask about orders, stock, customers, or request a cancellation/stock adjustment.
              </div>
            )}
            {messages.map((m, idx) => (
              <div key={idx} className={`msg ${m.role}`}>
                <div>{m.text}</div>
                {m.role === "assistant" && (
                  <div className="tool-pills">
                    {m.tools?.length > 0 ? (
                      m.tools.map((tool, i) => (
                        <span key={i} className="badge">
                          tool: {tool}
                        </span>
                      ))
                    ) : (
                      <span className="badge warn">no tools called</span>
                    )}
                    {m.blocked && (
                      <span className="badge danger">answer withheld: unverified approval ID</span>
                    )}
                    {!m.blocked &&
                      m.warnings?.map((warning, i) => (
                        <span key={`w${i}`} className="badge warn">
                          {warning}
                        </span>
                      ))}
                  </div>
                )}
              </div>
            ))}
          </div>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              sendChat(chatInput);
            }}
          >
            <input
              style={{ flex: 1 }}
              placeholder="Ask the ERP assistant..."
              value={chatInput}
              onChange={(e) => setChatInput(e.target.value)}
              disabled={chatBusy}
            />
            <button type="submit" disabled={chatBusy}>
              {chatBusy ? "Thinking..." : "Send"}
            </button>
          </form>
        </section>
      )}

      {tab === "orders" && (
        <section className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>Orders</h2>
            <div className="row">
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="">All statuses</option>
                <option value="pending">pending</option>
                <option value="shipped">shipped</option>
                <option value="delivered">delivered</option>
                <option value="cancelled">cancelled</option>
              </select>
              <button className="secondary" onClick={() => loadTab("orders")}>
                Refresh
              </button>
            </div>
          </div>
          {tabError && <div className="error">{tabError}</div>}
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Customer ID</th>
                <th>Status</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {orders.map((o) => (
                <tr key={o.id} className="clickable" onClick={() => inspectOrder(o.id)}>
                  <td>#{o.id}</td>
                  <td>{o.customer_id}</td>
                  <td>
                    <StatusBadge status={o.status} />
                  </td>
                  <td>{new Date(o.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {selectedOrder && (
            <div className="card" style={{ marginTop: "1rem", background: "#0b1120" }}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <strong>
                  Order #{selectedOrder.id} ({selectedOrder.status}) — Total: {selectedOrder.total}
                </strong>
                <button className="secondary" onClick={() => setSelectedOrder(null)}>
                  Close
                </button>
              </div>
              <table>
                <thead>
                  <tr>
                    <th>SKU</th>
                    <th>Qty</th>
                    <th>Unit Price</th>
                    <th>Line Total</th>
                  </tr>
                </thead>
                <tbody>
                  {selectedOrder.items.map((item, i) => (
                    <tr key={i}>
                      <td>{item.sku}</td>
                      <td>{item.quantity}</td>
                      <td>{item.unit_price}</td>
                      <td>{item.line_total}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {tab === "inventory" && (
        <>
          {reports && (
            <div className="grid-2">
              <section className="card">
                <h2>Low Stock (&lt; 50)</h2>
                <table>
                  <thead>
                    <tr>
                      <th>SKU</th>
                      <th>Stock</th>
                    </tr>
                  </thead>
                  <tbody>
                    {reports.low_stock.map((p) => (
                      <tr key={p.sku}>
                        <td>{p.sku}</td>
                        <td>
                          <span className="badge danger">{p.stock}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
              <section className="card">
                <h2>Top Selling (30d)</h2>
                <table>
                  <thead>
                    <tr>
                      <th>SKU</th>
                      <th>Units</th>
                      <th>Revenue</th>
                    </tr>
                  </thead>
                  <tbody>
                    {reports.top_selling.map((p) => (
                      <tr key={p.sku}>
                        <td>{p.sku}</td>
                        <td>{p.units_sold}</td>
                        <td>{p.revenue}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            </div>
          )}
          <section className="card">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <h2>All Products</h2>
              <button className="secondary" onClick={() => loadTab("inventory")}>
                Refresh
              </button>
            </div>
            {tabError && <div className="error">{tabError}</div>}
            <table>
              <thead>
                <tr>
                  <th>SKU</th>
                  <th>Name</th>
                  <th>Stock</th>
                  <th>Unit Price</th>
                </tr>
              </thead>
              <tbody>
                {products.map((p) => (
                  <tr key={p.sku}>
                    <td>{p.sku}</td>
                    <td>{p.name}</td>
                    <td>
                      <span className={`badge ${p.stock < 50 ? "danger" : "ok"}`}>{p.stock}</span>
                    </td>
                    <td>{p.unit_price}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </>
      )}

      {tab === "customers" && (
        <section className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>Customers</h2>
            <button className="secondary" onClick={() => loadTab("customers")}>
              Refresh
            </button>
          </div>
          {tabError && <div className="error">{tabError}</div>}
          <table>
            <thead>
              <tr>
                <th>ID</th>
                <th>Name</th>
                <th>Email</th>
                <th>City</th>
              </tr>
            </thead>
            <tbody>
              {customers.map((c) => (
                <tr key={c.id}>
                  <td>#{c.id}</td>
                  <td>{c.name}</td>
                  <td>{c.email}</td>
                  <td>{c.city}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {tab === "approvals" && (
        <section className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>Pending Approvals</h2>
            <button className="secondary" onClick={() => loadTab("approvals")}>
              Refresh
            </button>
          </div>
          {tabError && <div className="error">{tabError}</div>}
          {approvalsMsg && <div className="success">{approvalsMsg}</div>}
          {!tabError && approvals.length === 0 && <div className="muted">No pending approvals.</div>}
          {approvals.length > 0 && (
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Action</th>
                  <th>Payload</th>
                  <th>Requested By</th>
                  <th>Decision</th>
                </tr>
              </thead>
              <tbody>
                {approvals.map((a) => (
                  <tr key={a.id}>
                    <td>#{a.id}</td>
                    <td>{a.action}</td>
                    <td>
                      <code>{JSON.stringify(a.payload)}</code>
                    </td>
                    <td>{a.requested_by}</td>
                    <td>
                      <div className="row">
                        <input
                          style={{ width: 130 }}
                          placeholder="Optional note"
                          value={notes[a.id] || ""}
                          onChange={(e) => setNotes({ ...notes, [a.id]: e.target.value })}
                        />
                        <button className="ok" onClick={() => decideApproval(a.id, true)}>
                          Approve
                        </button>
                        <button className="danger" onClick={() => decideApproval(a.id, false)}>
                          Reject
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {tab === "audit" && (
        <section className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2>Audit Log (Latest 50)</h2>
            <button className="secondary" onClick={() => loadTab("audit")}>
              Refresh
            </button>
          </div>
          {tabError && <div className="error">{tabError}</div>}
          {!tabError && (
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Actor</th>
                  <th>Tool / Action</th>
                  <th>Outcome</th>
                  <th>Args</th>
                  <th>Time</th>
                </tr>
              </thead>
              <tbody>
                {auditEntries.map((e) => (
                  <tr key={e.id}>
                    <td>#{e.id}</td>
                    <td>{e.actor}</td>
                    <td>{e.tool}</td>
                    <td>
                      <StatusBadge status={e.outcome} />
                    </td>
                    <td>
                      <code>{JSON.stringify(e.args)}</code>
                    </td>
                    <td>{new Date(e.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </div>
  );
}
