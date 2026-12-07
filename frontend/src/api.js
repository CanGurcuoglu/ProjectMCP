const TOKEN_KEY = "erp_api_token";
const USER_KEY = "erp_api_user";

export function getSession() {
  const token = sessionStorage.getItem(TOKEN_KEY);
  const raw = sessionStorage.getItem(USER_KEY);
  if (!token || !raw) return null;
  try {
    return { token, user: JSON.parse(raw) };
  } catch {
    return null;
  }
}

export function saveSession(token, user) {
  sessionStorage.setItem(TOKEN_KEY, token);
  sessionStorage.setItem(USER_KEY, JSON.stringify(user));
}

export function clearSession() {
  sessionStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(USER_KEY);
}

export async function apiFetch(path, options = {}, onUnauthorized = null) {
  const session = getSession();
  const headers = { ...(options.headers || {}) };
  if (session?.token) headers["Authorization"] = `Bearer ${session.token}`;
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && path !== "/auth/login") {
    clearSession();
    if (onUnauthorized) onUnauthorized();
  }
  return { ok: res.ok, status: res.status, data };
}
