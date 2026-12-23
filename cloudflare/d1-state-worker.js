const ADMIN_TOKEN_SHA256 = "3c32706ef8445e7fe276c2b55f01ad0a03f37f5bd9a625f621de495addc9b819";
const LICENSE_STATE_KEY = "python_licenses";

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/health") return json({ success: true, service: "sunflower-d1-state", license_api: true });
    if (url.pathname.startsWith("/admin/python-license")) {
      if (!(await isAdmin(request))) return json({ success: false, error: "yetkisiz" }, 401);
      return handleLicenseAdmin(request, env, url.pathname);
    }
    const token = request.headers.get("Authorization") || "";
    const stateAuthorized = (env.STATE_TOKEN && token === `Bearer ${env.STATE_TOKEN}`) || await isAdmin(request);
    if (!stateAuthorized) return json({ success: false, error: "unauthorized" }, 401);
    const match = url.pathname.match(/^\/state\/([^/]+)$/);
    if (!match) return json({ success: false, error: "not_found" }, 404);
    const key = decodeURIComponent(match[1]);
    if (!/^[a-z0-9_:-]{1,80}$/i.test(key)) return json({ success: false, error: "bad_key" }, 400);
    if (request.method === "GET") {
      const value = await getState(env, key, null);
      return json({ success: true, found: value !== null, value });
    }
    if (request.method === "PUT") {
      const body = await request.json().catch(() => null);
      if (!body || !Object.prototype.hasOwnProperty.call(body, "value")) return json({ success: false, error: "missing_value" }, 400);
      await putState(env, key, body.value);
      return json({ success: true });
    }
    return json({ success: false, error: "method_not_allowed" }, 405);
  }
};

async function handleLicenseAdmin(request, env, path) {
  const licenses = (await getState(env, LICENSE_STATE_KEY, {})) || {};
  if (request.method === "GET" && path === "/admin/python-licenses") {
    const rows = [];
    for (const [licenseId, source] of Object.entries(licenses)) {
      const row = { ...(source || {}), license_id: licenseId };
      delete row.key_hash; delete row.device_public_key;
      row.encrypted_license = await decryptSecret(row.encrypted_license, requestAdminToken(request));
      rows.push(row);
    }
    return json({ success: true, licenses: rows });
  }
  if (request.method !== "POST") return json({ success: false, error: "method_not_allowed" }, 405);
  const data = await request.json().catch(() => ({}));
  if (path === "/admin/python-license/create") {
    const key = String(data.encrypted_license || data.key || makeKey()).trim();
    const keyHash = await sha256Hex(key);
    if (Object.values(licenses).some(row => row && row.key_hash === keyHash)) return json({ success: false, error: "Bu key zaten kullaniliyor" }, 409);
    const licenseId = `sun_${randomHex(8)}`;
    const row = {
      license_id: licenseId, client_name: String(data.client_name || data.name || licenseId).slice(0, 120),
      key_hash: keyHash, encrypted_license: await encryptSecret(key, requestAdminToken(request)), active: true,
      status: "active", platform: "sunflower_desktop", created_at: new Date().toISOString(),
      device_id: "", disk_hwid: "", device_name: ""
    };
    licenses[licenseId] = row;
    await putState(env, LICENSE_STATE_KEY, licenses);
    const visible = { ...row, encrypted_license: key }; delete visible.key_hash;
    return json({ success: true, license_id: licenseId, encrypted_license: key, license: visible });
  }
  const licenseId = String(data.license_id || "");
  const row = licenses[licenseId] ? { ...licenses[licenseId] } : null;
  if (!row) return json({ success: false, error: "Lisans bulunamadi" }, 404);
  if (path === "/admin/python-license/state") {
    row.active = data.active !== false; row.status = row.active ? "active" : "inactive";
  } else if (path === "/admin/python-license/key") {
    const key = String(data.encrypted_license || data.key || "").trim();
    if (!key) return json({ success: false, error: "Yeni key bos olamaz" }, 400);
    const keyHash = await sha256Hex(key);
    if (Object.entries(licenses).some(([id, item]) => id !== licenseId && item && item.key_hash === keyHash)) return json({ success: false, error: "Bu key zaten kullaniliyor" }, 409);
    row.key_hash = keyHash; row.encrypted_license = await encryptSecret(key, requestAdminToken(request)); clearDevice(row);
  } else if (path === "/admin/python-license/device-reset") {
    clearDevice(row);
  } else if (path === "/admin/python-license/tamper-unlock") {
    for (const field of ["tamper_locked", "tamper_code", "tamper_at", "tamper_evidence_hash"]) delete row[field];
    row.status = row.active !== false ? "active" : "inactive";
  } else if (path === "/admin/python-license/delete") {
    delete licenses[licenseId]; await putState(env, LICENSE_STATE_KEY, licenses); return json({ success: true });
  } else return json({ success: false, error: "not_found" }, 404);
  licenses[licenseId] = row; await putState(env, LICENSE_STATE_KEY, licenses);
  const visible = { ...row }; delete visible.key_hash; delete visible.device_public_key;
  visible.encrypted_license = await decryptSecret(row.encrypted_license, requestAdminToken(request));
  return json({ success: true, license: visible });
}

function clearDevice(row) {
  for (const field of ["device_id", "disk_hwid", "device_name", "device_key_id", "device_public_key", "first_device_bind_at", "last_heartbeat"]) delete row[field];
}
async function getState(env, key, fallback) {
  const row = await env.DB.prepare("SELECT value FROM app_state WHERE key = ?").bind(key).first();
  if (!row) return fallback;
  try { return JSON.parse(row.value); } catch { return fallback; }
}
async function putState(env, key, value) {
  await env.DB.prepare("INSERT INTO app_state (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at")
    .bind(key, JSON.stringify(value), new Date().toISOString()).run();
}
function requestAdminToken(request) {
  const direct = request.headers.get("X-Admin-Token") || "";
  const bearer = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
  return String(direct || bearer).trim();
}
async function isAdmin(request) {
  const token = requestAdminToken(request); return token.length >= 32 && (await sha256Hex(token)) === ADMIN_TOKEN_SHA256;
}
async function sha256Hex(value) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(value)));
  return [...new Uint8Array(digest)].map(x => x.toString(16).padStart(2, "0")).join("");
}
async function encryptionKey(token) {
  const raw = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`sunflower-admin-secret|${token}`));
  return crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}
async function encryptSecret(value, token) {
  if (!value) return "";
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const encrypted = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await encryptionKey(token), new TextEncoder().encode(value)));
  const payload = new Uint8Array(iv.length + encrypted.length); payload.set(iv); payload.set(encrypted, iv.length);
  return `cf:v1:${toBase64(payload)}`;
}
async function decryptSecret(value, token) {
  const text = String(value || ""); if (!text.startsWith("cf:v1:")) return text;
  try {
    const payload = fromBase64(text.slice(6));
    const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: payload.slice(0, 12) }, await encryptionKey(token), payload.slice(12));
    return new TextDecoder().decode(plain);
  } catch { return ""; }
}
function makeKey() { return `PYS-${randomHex(3)}-${randomHex(3)}-${randomHex(3)}-${randomHex(3)}`.toUpperCase(); }
function randomHex(bytes) { return [...crypto.getRandomValues(new Uint8Array(bytes))].map(x => x.toString(16).padStart(2, "0")).join(""); }
function toBase64(bytes) { let binary = ""; for (const byte of bytes) binary += String.fromCharCode(byte); return btoa(binary); }
function fromBase64(value) { const binary = atob(value); return Uint8Array.from(binary, char => char.charCodeAt(0)); }
function json(payload, status = 200) {
  return new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json", "Access-Control-Allow-Origin": "*" } });
}
