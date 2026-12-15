// add-expense: upload-only expense intake for the Muse expense agent.
//
// Security model (least privilege):
// - Muse holds ONLY a shared agent secret for this one endpoint.
// - Dropbox credentials and the Supabase service key stay server-side here.
// - This function exposes exactly one operation: POST a new expense with a
//   receipt. There is no list, read, update, or delete path, for Dropbox
//   or for Supabase.
// - Uploads use Dropbox WriteMode "add" (never overwrite) unless the caller
//   explicitly confirms a duplicate expense, and duplicates are rejected
//   before anything is uploaded.
//
// Deploy: supabase functions deploy add-expense --no-verify-jwt
// Secrets (supabase secrets set ...):
//   AGENT_SECRET            long random string shared only with Muse's vault
//   DROPBOX_REFRESH_TOKEN   same values the Streamlit app uses
//   DROPBOX_APP_KEY
//   DROPBOX_APP_SECRET
//   DROPBOX_FOLDER_PATH     optional, same value as the Streamlit app
//   OWNER_USER_ID           interim multi-tenant stamp: the owner's
//                           auth.users id, so Muse uploads belong to the
//                           owner until per-user agent keys exist
// SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are provided by the platform.

const MAX_FILE_BYTES = 25 * 1024 * 1024;
const ALLOWED_EXTENSIONS = new Set([".jpg", ".jpeg", ".png", ".pdf"]);

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function timingSafeEqual(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const ab = enc.encode(a);
  const bb = enc.encode(b);
  if (ab.length !== bb.length) return false;
  let diff = 0;
  for (let i = 0; i < ab.length; i++) diff |= ab[i] ^ bb[i];
  return diff === 0;
}

function receiptFilename(
  category: string,
  expenseDate: string, // YYYY-MM-DD
  amount: number,
  extension: string,
): string {
  const categoryPart = category.trim().replace(/[^A-Za-z0-9]+/g, "_");
  const [y, m, d] = expenseDate.split("-");
  const datePart = `${d}-${m}-${y}`;
  const amountPart = amount.toFixed(2);
  return `${categoryPart}-${datePart}:${amountPart}${extension}`;
}

function supabaseServiceKey(): string {
  const legacy = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (legacy) return legacy;
  // Newer projects expose secret keys as a JSON map.
  const secretKeys = Deno.env.get("SUPABASE_SECRET_KEYS");
  if (secretKeys) {
    const parsed = JSON.parse(secretKeys);
    const first = Object.values(parsed)[0];
    if (typeof first === "string") return first;
  }
  throw new Error("No Supabase service key available in function env");
}

async function supabaseRest(
  method: string,
  path: string,
  body?: unknown,
): Promise<unknown> {
  const url = `${Deno.env.get("SUPABASE_URL")}/rest/v1/${path}`;
  const key = supabaseServiceKey();
  const res = await fetch(url, {
    method,
    headers: {
      apikey: key,
      Authorization: `Bearer ${key}`,
      "Content-Type": "application/json",
      Prefer: "return=representation",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`Supabase ${method} ${path} failed: ${res.status} ${text}`);
  return text ? JSON.parse(text) : null;
}

async function dropboxAccessToken(refreshToken: string): Promise<string> {
  const res = await fetch("https://api.dropboxapi.com/oauth2/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "refresh_token",
      refresh_token: refreshToken,
      client_id: Deno.env.get("DROPBOX_APP_KEY") ?? "",
      client_secret: Deno.env.get("DROPBOX_APP_SECRET") ?? "",
    }),
  });
  if (!res.ok) throw new Error(`Dropbox token refresh failed: ${res.status}`);
  const data = await res.json();
  return data.access_token as string;
}

async function dropboxUpload(
  token: string,
  path: string,
  bytes: Uint8Array,
  overwrite: boolean,
): Promise<void> {
  const res = await fetch("https://content.dropboxapi.com/2/files/upload", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/octet-stream",
      "Dropbox-API-Arg": JSON.stringify({
        path,
        mode: overwrite ? "overwrite" : "add",
        autorename: false,
        mute: true,
      }),
    },
    body: bytes,
  });
  if (res.status === 409) {
    throw new Error("RECEIPT_FILE_EXISTS");
  }
  if (!res.ok) throw new Error(`Dropbox upload failed: ${res.status} ${await res.text()}`);
}

async function dropboxSharedLink(token: string, path: string): Promise<string | null> {
  const create = await fetch(
    "https://api.dropboxapi.com/2/sharing/create_shared_link_with_settings",
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ path }),
    },
  );
  if (create.ok) {
    const data = await create.json();
    return data.url as string;
  }
  const errText = await create.text();
  if (errText.includes("shared_link_already_exists")) {
    const list = await fetch("https://api.dropboxapi.com/2/sharing/list_shared_links", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ path, direct_only: true }),
    });
    if (list.ok) {
      const data = await list.json();
      if (data.links?.length) return data.links[0].url as string;
    }
  }
  // Mirror the Streamlit app: a failed shared link does not block the expense.
  return null;
}

Deno.serve(async (req: Request) => {
  if (req.method !== "POST") return json(405, { error: "POST only" });

  const presented = req.headers.get("x-agent-secret") ?? "";
  if (!presented) return json(401, { error: "unauthorized" });

  // Per-user agent key first: hash the presented key and look up its owner.
  // Legacy fallback: the shared AGENT_SECRET + OWNER_USER_ID (owner's Muse).
  let ownerUserId = "";
  try {
    const digest = await crypto.subtle.digest(
      "SHA-256",
      new TextEncoder().encode(presented),
    );
    const keyHash = [...new Uint8Array(digest)]
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
    const rows = await supabaseRest(
      "GET",
      `agent_keys?select=id,user_id&key_hash=eq.${keyHash}&revoked_at=is.null`,
    ) as Array<{ id: unknown; user_id: string }>;
    if (rows.length) {
      ownerUserId = rows[0].user_id;
      // Best-effort last-used stamp; never block the upload on it.
      supabaseRest("PATCH", `agent_keys?id=eq.${rows[0].id}`, {
        last_used_at: new Date().toISOString(),
      }).catch(() => {});
    }
  } catch {
    // Fall through to legacy check below.
  }
  if (!ownerUserId) {
    const agentSecret = Deno.env.get("AGENT_SECRET") ?? "";
    if (!agentSecret || !timingSafeEqual(presented, agentSecret)) {
      return json(401, { error: "unauthorized" });
    }
    ownerUserId = Deno.env.get("OWNER_USER_ID") ?? "";
    if (!ownerUserId) {
      return json(500, { error: "OWNER_USER_ID secret is not set" });
    }
  }

  let form: FormData;
  try {
    form = await req.formData();
  } catch {
    return json(400, { error: "expected multipart form data" });
  }

  const file = form.get("file");
  const category = String(form.get("category") ?? "").trim().toUpperCase();
  const expenseDate = String(form.get("date") ?? "").trim();
  const amount = Number(form.get("amount"));
  const allowDuplicate = String(form.get("allow_duplicate") ?? "") === "true";

  if (!(file instanceof File)) return json(400, { error: "file is required" });
  if (file.size === 0 || file.size > MAX_FILE_BYTES) {
    return json(400, { error: "file size out of range" });
  }
  if (!category) return json(400, { error: "category is required" });
  if (!/^\d{4}-\d{2}-\d{2}$/.test(expenseDate) ||
      Number.isNaN(Date.parse(expenseDate))) {
    return json(400, { error: "date must be YYYY-MM-DD" });
  }
  if (!Number.isFinite(amount) || amount <= 0) {
    return json(400, { error: "amount must be greater than 0" });
  }

  const dot = file.name.lastIndexOf(".");
  const extension = dot >= 0 ? file.name.slice(dot) : "";
  if (!ALLOWED_EXTENSIONS.has(extension.toLowerCase())) {
    return json(400, { error: "receipt must be PNG, JPG, or PDF" });
  }

  try {
    // Validate category and check duplicates BEFORE uploading anything.
    const ownerFilter = `&user_id=eq.${encodeURIComponent(ownerUserId)}`;
    const categories = await supabaseRest(
      "GET",
      `categories?select=id&name=eq.${encodeURIComponent(category)}${ownerFilter}`,
    ) as Array<{ id: unknown }>;
    if (!categories.length) {
      return json(422, { error: `Category does not exist: ${category}` });
    }
    const categoryId = categories[0].id;

    const duplicates = await supabaseRest(
      "GET",
      "expenses?select=id,date,amount,category_id,receipt_url" +
        `&date=eq.${expenseDate}` +
        `&amount=eq.${amount.toFixed(2)}` +
        `&category_id=eq.${encodeURIComponent(String(categoryId))}`,
    ) as unknown[];
    if (duplicates.length && !allowDuplicate) {
      return json(409, { error: "duplicate_expense", existing: duplicates });
    }

    const filename = receiptFilename(category, expenseDate, amount, extension);
    const folder = (Deno.env.get("DROPBOX_FOLDER_PATH") ?? "").replace(/^\/+|\/+$/g, "");
    const path = folder ? `/${folder}/${filename}` : `/${filename}`;

    // Receipts go to the user's own Dropbox. Owner-env fallback only for
    // the owner account (OWNER_DROPBOX_USER_ID) until he connects his.
    let userRefresh = "";
    try {
      const conns = await supabaseRest(
        "GET",
        `dropbox_connections?select=refresh_token_encrypted&user_id=eq.${encodeURIComponent(ownerUserId)}`,
      ) as Array<{ refresh_token_encrypted: string }>;
      if (conns.length) userRefresh = conns[0].refresh_token_encrypted;
    } catch { /* fall through */ }
    if (!userRefresh) {
      if (ownerUserId === (Deno.env.get("OWNER_DROPBOX_USER_ID") ?? "")) {
        userRefresh = Deno.env.get("DROPBOX_REFRESH_TOKEN") ?? "";
      }
    }
    if (!userRefresh) {
      return json(422, { error: "dropbox_not_connected" });
    }
    const token = await dropboxAccessToken(userRefresh);
    const bytes = new Uint8Array(await file.arrayBuffer());
    try {
      // "add" mode: an existing receipt with this name is never overwritten,
      // unless the user explicitly confirmed this is a genuine duplicate.
      await dropboxUpload(token, path, bytes, allowDuplicate);
    } catch (e) {
      if (e instanceof Error && e.message === "RECEIPT_FILE_EXISTS") {
        return json(409, { error: "receipt_file_exists", filename });
      }
      throw e;
    }

    const receiptUrl = await dropboxSharedLink(token, path);

    let inserted: unknown;
    try {
      inserted = await supabaseRest("POST", "expenses", {
        amount,
        category_id: categoryId,
        date: expenseDate,
        receipt_url: receiptUrl,
        user_id: ownerUserId,
        source: "muse",
      });
    } catch (e) {
      // The receipt is uploaded; nothing here deletes it. Report enough for
      // manual reconciliation instead of silently losing the entry.
      return json(500, {
        error: "receipt_uploaded_but_insert_failed",
        filename,
        receipt_url: receiptUrl,
        detail: e instanceof Error ? e.message : String(e),
      });
    }

    return json(201, {
      status: "inserted",
      filename,
      receipt_url: receiptUrl,
      category,
      date: expenseDate,
      amount,
      row: inserted,
    });
  } catch (e) {
    return json(500, { error: e instanceof Error ? e.message : String(e) });
  }
});
