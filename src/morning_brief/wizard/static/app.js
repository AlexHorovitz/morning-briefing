const $ = (id) => document.getElementById(id);
const screens = ["basics", "model", "sources", "style", "delivery", "settings"];
const state = { config: null, secrets: {} };

const SECRET_LABEL = {
  env: "Set in the environment.",
  keyring: "Saved in the keychain.",
  missing: "Not set yet.",
  unavailable: "The keychain could not be reached. Export the variable instead.",
};

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      ...(options.headers || {}),
    },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || "The request failed.");
  }
  return data;
}

function lines(value) {
  return String(value || "")
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function setStatus(id, message, kind) {
  const node = $(id);
  node.textContent = message || "";
  node.className = "result" + (kind ? " " + kind : "");
}

function show(name) {
  if (!screens.includes(name)) name = "basics";
  for (const screen of screens) {
    $("screen-" + screen).hidden = screen !== name;
  }
  document.querySelectorAll("[data-step]").forEach((button) => {
    button.classList.toggle("active", button.dataset.step === name);
  });
  if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
  if (name === "style") loadPreview(false);
  if (name === "settings") loadSettings();
}

function fill(cfg) {
  $("name").value = cfg.name || "";
  $("timezone").value = cfg.timezone || "";
  $("send_time").value = cfg.send_time || "07:45";
  $("weekend_mode").value = cfg.weekend_mode || "light";
  $("recipient").value = cfg.recipient || "";
  $("footer").value = cfg.footer || "";
  const days = new Set(cfg.days || []);
  document.querySelectorAll("#days input").forEach((box) => {
    box.checked = days.has(box.value);
  });
  const llm = cfg.llm || {};
  $("llm_provider").value = llm.provider || "sample";
  $("llm_base_url").value = llm.base_url || "";
  $("llm_temperature").value = llm.temperature ?? 0.4;
  if ($("azure_endpoint")) $("azure_endpoint").value = llm.azure_endpoint || "";
  if ($("azure_deployment")) $("azure_deployment").value = llm.azure_deployment || "";
  const modelAuth = llm.auth === "signin" ? "signin" : "key";
  document.querySelectorAll('input[name="model_google_auth"], input[name="model_azure_auth"]').forEach((node) => {
    node.checked = node.value === modelAuth;
  });
  const sources = cfg.sources || {};
  const cal = sources.calendar || {};
  $("cal_enabled").checked = !!cal.enabled;
  $("cal_type").value = cal.type || "sample";
  $("cal_file").value = cal.file || "";
  $("caldav_url").value = cal.caldav_url || "";
  const email = sources.email || {};
  $("email_enabled").checked = !!email.enabled;
  $("email_type").value = email.type || "sample";
  $("email_host").value = email.host || "";
  $("email_port").value = email.port || 993;
  $("email_folders").value = (email.folders || []).join(", ");
  const tasks = sources.tasks || {};
  $("tasks_enabled").checked = !!tasks.enabled;
  $("tasks_type").value = tasks.type || "sample";
  $("tasks_path").value = tasks.path || "";
  const chat = sources.chat || {};
  $("chat_enabled").checked = !!chat.enabled;
  $("chat_type").value = chat.type || "export_file";
  $("chat_path").value = chat.path || "";
  $("chat_adapter").value = chat.adapter || "";
  const lens = cfg.lens || {};
  $("tradition").value = lens.tradition || "stoic";
  $("custom_description").value = lens.custom_description || "";
  $("tone").value = cfg.tone || "";
  $("length").value = cfg.length || "medium";
  $("practices_count").value = cfg.practices_count || 5;
  $("minimal_data").checked = !!cfg.minimal_data;
  $("growth_areas").value = (cfg.growth_areas || []).join("\n");
  $("exclude_topics").value = (cfg.exclude_topics || []).join("\n");
  $("exclude_senders").value = (cfg.exclude_senders || []).join("\n");
  const delivery = cfg.delivery || {};
  $("delivery_method").value = delivery.method || "smtp";
  $("http_url").value = (delivery.http || {}).url || "";
  const smtp = cfg.smtp || {};
  $("smtp_host").value = smtp.host || "";
  $("smtp_port").value = smtp.port || 587;
  $("smtp_starttls").checked = smtp.starttls !== false;
  $("smtp_ssl").checked = !!smtp.ssl;
  $("from_address").value = smtp.from_address || "";
  const accounts = cfg.accounts || {};
  const google = accounts.google || {};
  $("google_client_id").value = google.client_id || "";
  if ($("model_google_client_id")) $("model_google_client_id").value = google.client_id || "";
  $("google_send").checked = !!google.send;
  const microsoft = accounts.microsoft || {};
  $("microsoft_client_id").value = microsoft.client_id || "";
  $("microsoft_tenant").value = microsoft.tenant || "common";
  if ($("model_microsoft_client_id")) $("model_microsoft_client_id").value = microsoft.client_id || "";
  if ($("model_microsoft_tenant")) $("model_microsoft_tenant").value = microsoft.tenant || "common";
  $("microsoft_send").checked = !!microsoft.send;
  paintSecrets();
  paintAccounts();
  syncVisibility();
  loadModels();
}

function paintSecrets() {
  document.querySelectorAll(".secret").forEach((node) => {
    const name = node.dataset.secret || node.id.replace("secret-", "");
    const source = state.secrets[name] || "missing";
    node.textContent = SECRET_LABEL[source] || "";
  });
}

function paintAccounts() {
  paintAccount("google", "BRIEF_GOOGLE_REFRESH_TOKEN", "https://www.googleapis.com/auth/gmail.send");
  paintAccount("microsoft", "BRIEF_MICROSOFT_REFRESH_TOKEN", "https://graph.microsoft.com/Mail.Send");
  paintModelAccount("gemini", "BRIEF_GEMINI_REFRESH_TOKEN");
  paintModelAccount("azure", "BRIEF_AZURE_OPENAI_REFRESH_TOKEN");
}

function paintAccount(provider, secretName, sendScope) {
  const account = ((state.config || {}).accounts || {})[provider] || {};
  const source = (state.secrets || {})[secretName] || "missing";
  const present = source === "keyring" || source === "env";
  const email = account.email || "";
  $(provider + "_signin").hidden = present;
  $(provider + "_reconnect").hidden = !present;
  $(provider + "_signout").hidden = !present;
  $(provider + "_who").hidden = !present;
  $(provider + "_who").textContent = email ? "Signed in as " + email : "Signed in.";
  const scopes = account.scopes || [];
  const needsSend = !!account.send && present && !scopes.includes(sendScope);
  $(provider + "_send_note").hidden = !needsSend;
  $(provider + "_manual").hidden = true;
  $(provider + "_manual").textContent = "";
}

function paintModelAccount(provider, secretName) {
  if (!$(provider + "_signin")) return;
  const account = ((state.config || {}).accounts || {})[provider] || {};
  const source = (state.secrets || {})[secretName] || "missing";
  const present = source === "keyring" || source === "env";
  const email = account.email || "";
  $(provider + "_signin").hidden = present;
  $(provider + "_reconnect").hidden = !present;
  $(provider + "_signout").hidden = !present;
  $(provider + "_who").hidden = !present;
  $(provider + "_who").textContent = email ? "Signed in as " + email : "Signed in.";
  const manual = $(provider + "_manual");
  if (manual) {
    manual.hidden = true;
    manual.textContent = "";
  }
}

function readAll() {
  const cfg = state.config;
  cfg.name = $("name").value.trim();
  cfg.timezone = $("timezone").value.trim();
  cfg.send_time = $("send_time").value || "07:45";
  cfg.weekend_mode = $("weekend_mode").value;
  cfg.days = [...document.querySelectorAll("#days input:checked")].map((box) => box.value);
  cfg.recipient = $("recipient").value.trim();
  cfg.footer = $("footer").value.trim();
  cfg.llm.provider = $("llm_provider").value;
  cfg.llm.base_url = $("llm_base_url").value.trim();
  if (cfg.llm.provider !== "sample") {
    cfg.llm.model = currentModelId();
  }
  cfg.llm.azure_endpoint = ($("azure_endpoint") && $("azure_endpoint").value.trim()) || "";
  const typedDeployment = ($("azure_deployment") && $("azure_deployment").value.trim()) || "";
  cfg.llm.azure_deployment = typedDeployment;
  if (cfg.llm.provider === "azure") {
    cfg.llm.azure_deployment = typedDeployment || currentModelId();
    if (cfg.llm.azure_deployment) cfg.llm.model = cfg.llm.azure_deployment;
  }
  if (cfg.llm.provider === "google" || cfg.llm.provider === "azure") {
    cfg.llm.auth = currentAuth();
  }
  cfg.llm.temperature = Number($("llm_temperature").value || 0.4);
  cfg.sources.calendar.enabled = $("cal_enabled").checked;
  cfg.sources.calendar.type = $("cal_type").value;
  cfg.sources.calendar.file = $("cal_file").value.trim();
  cfg.sources.calendar.caldav_url = $("caldav_url").value.trim();
  cfg.sources.email.enabled = $("email_enabled").checked;
  cfg.sources.email.type = $("email_type").value;
  cfg.sources.email.host = $("email_host").value.trim();
  cfg.sources.email.port = Number($("email_port").value || 993);
  cfg.sources.email.folders = $("email_folders").value.split(",").map((part) => part.trim()).filter(Boolean);
  cfg.sources.tasks.enabled = $("tasks_enabled").checked;
  cfg.sources.tasks.type = $("tasks_type").value;
  cfg.sources.tasks.path = $("tasks_path").value.trim();
  cfg.sources.chat.enabled = $("chat_enabled").checked;
  cfg.sources.chat.type = $("chat_type").value;
  cfg.sources.chat.path = $("chat_path").value.trim();
  cfg.sources.chat.adapter = $("chat_adapter").value.trim();
  cfg.lens.tradition = $("tradition").value;
  cfg.lens.custom_description = $("custom_description").value.trim();
  cfg.tone = $("tone").value.trim();
  cfg.length = $("length").value;
  cfg.practices_count = Number($("practices_count").value || 5);
  cfg.minimal_data = $("minimal_data").checked;
  cfg.growth_areas = lines($("growth_areas").value);
  cfg.exclude_topics = lines($("exclude_topics").value);
  cfg.exclude_senders = lines($("exclude_senders").value);
  cfg.delivery.method = $("delivery_method").value;
  cfg.delivery.http.url = $("http_url").value.trim();
  cfg.smtp.host = $("smtp_host").value.trim();
  cfg.smtp.port = Number($("smtp_port").value || 587);
  cfg.smtp.starttls = $("smtp_starttls").checked;
  cfg.smtp.ssl = $("smtp_ssl").checked;
  cfg.smtp.from_address = $("from_address").value.trim();
  if (!cfg.smtp.from_address && cfg.recipient) cfg.smtp.from_address = cfg.recipient;
  cfg.accounts = cfg.accounts || {};
  cfg.accounts.google = cfg.accounts.google || {};
  const googleId = $("model_google_client_id").value.trim() || $("google_client_id").value.trim();
  $("google_client_id").value = googleId;
  $("model_google_client_id").value = googleId;
  cfg.accounts.google.client_id = googleId;
  cfg.accounts.google.send = $("google_send").checked;
  cfg.accounts.microsoft = cfg.accounts.microsoft || {};
  const microsoftId = $("model_microsoft_client_id").value.trim() || $("microsoft_client_id").value.trim();
  const tenant = ($("model_microsoft_tenant").value || $("microsoft_tenant").value || "common").trim();
  $("microsoft_client_id").value = microsoftId;
  $("model_microsoft_client_id").value = microsoftId;
  $("microsoft_tenant").value = tenant;
  $("model_microsoft_tenant").value = tenant;
  cfg.accounts.microsoft.client_id = microsoftId;
  cfg.accounts.microsoft.tenant = tenant;
  cfg.accounts.microsoft.send = $("microsoft_send").checked;
}

async function saveConfig() {
  readAll();
  const data = await api("/api/config", { method: "POST", body: JSON.stringify({ config: state.config }) });
  state.config = data.config;
  fill(state.config);
  return data.config;
}

async function saveSecret(name, value) {
  if (!value.trim()) {
    setStatus("status", "Type the secret into the field first. It is stored in the keychain, not in the chat.", "bad");
    return;
  }
  await saveConfig();
  const data = await api("/api/secret", { method: "POST", body: JSON.stringify({ name, value }) });
  state.secrets[name] = data.stored;
  const input = document.querySelector(`[data-input-for="${name}"]`);
  document.querySelectorAll(`[data-save-secret="${name}"]`).forEach((button) => {
    const field = $(button.dataset.input);
    if (field) field.value = "";
  });
  paintSecrets();
  setStatus("status", "Saved in the keychain. The value is not shown again.", "ok");
  if (input) input.value = "";
}

function currentAuth() {
  const provider = $("llm_provider").value;
  const name = provider === "google" ? "model_google_auth" : provider === "azure" ? "model_azure_auth" : "";
  if (!name) return "key";
  const picked = document.querySelector(`input[name="${name}"]:checked`);
  return picked ? picked.value : "key";
}

function syncVisibility() {
  const provider = $("llm_provider").value;
  const auth = currentAuth();
  document.querySelectorAll("[data-provider], [data-auth]").forEach((node) => {
    const providers = node.dataset.provider ? node.dataset.provider.split(/\s+/) : null;
    const auths = node.dataset.auth ? node.dataset.auth.split(/\s+/) : null;
    const providerOk = !providers || providers.includes(provider);
    const authOk = !auths || auths.includes(auth);
    node.hidden = !(providerOk && authOk);
  });
  document.querySelectorAll("[data-access]").forEach((node) => {
    node.classList.toggle("active", node.dataset.access === provider);
  });
  const pairs = [
    ["calendar", $("cal_type").value],
    ["email", $("email_type").value],
    ["tasks", $("tasks_type").value],
    ["chat", $("chat_type").value],
    ["delivery", $("delivery_method").value],
    ["tradition", $("tradition").value],
  ];
  for (const [key, value] of pairs) {
    document.querySelectorAll(`[data-${key}]`).forEach((node) => {
      node.hidden = !node.dataset[key].split(" ").includes(value);
    });
  }
  if (provider === "ollama" && !$("llm_base_url").value) {
    $("llm_base_url").value = "http://127.0.0.1:11434";
  }
  if (provider === "openai_compatible" && !$("llm_base_url").value) {
    $("llm_base_url").value = "https://api.openai.com/v1";
  }
}

const MODEL_PROVIDERS = ["xai", "openai", "openai_compatible", "anthropic", "google", "azure", "ollama"];
const KEY_NAMES = {
  xai: "BRIEF_XAI_API_KEY",
  openai: "BRIEF_OPENAI_API_KEY",
  openai_compatible: "BRIEF_LLM_API_KEY",
  anthropic: "BRIEF_ANTHROPIC_API_KEY",
  google: "BRIEF_GEMINI_API_KEY",
  azure: "BRIEF_AZURE_OPENAI_API_KEY",
};
let modelLoad = 0;

function currentModelId() {
  if (!$("llm_model")) return "";
  if ($("llm_model").value === "__custom__") return $("llm_model_custom").value.trim();
  return ($("llm_model").value || "").trim();
}

function modelToKeep() {
  const provider = $("llm_provider").value;
  if (state.modelChoice && state.modelChoice.provider === provider && state.modelChoice.id) {
    return state.modelChoice.id;
  }
  const saved = state.config && state.config.llm ? state.config.llm : {};
  if ((saved.provider || "sample") === provider && (saved.model || "").trim()) {
    return saved.model.trim();
  }
  return "";
}

function rememberModel() {
  const provider = $("llm_provider").value;
  if (!MODEL_PROVIDERS.includes(provider)) return;
  state.modelChoice = { provider, id: currentModelId() };
}

function syncCustomModel() {
  const custom = $("llm_model").value === "__custom__";
  $("llm_model_custom_wrap").hidden = !custom;
}

function renderModelOptions(data, keep) {
  const select = $("llm_model");
  const models = [...(data.models || [])];
  const saved = (keep || "").trim();
  if (saved && !models.includes(saved)) models.unshift(saved);
  select.innerHTML = "";
  for (const name of models) {
    const option = document.createElement("option");
    option.value = name;
    option.textContent = name;
    select.appendChild(option);
  }
  const custom = document.createElement("option");
  custom.value = "__custom__";
  custom.textContent = "Custom…";
  select.appendChild(custom);
  if (saved && (models.includes(saved) || saved === "__custom__")) {
    select.value = models.includes(saved) ? saved : "__custom__";
    if (!models.includes(saved)) $("llm_model_custom").value = saved;
  } else if (data.default && [...select.options].some((option) => option.value === data.default)) {
    select.value = data.default;
  } else if (models.length) {
    select.value = models[0];
  }
  syncCustomModel();
  const note = $("model_list_note");
  note.textContent = data.note || "";
  note.hidden = !data.note;
}

async function loadModels() {
  const ticket = ++modelLoad;
  const provider = $("llm_provider").value;
  if (!MODEL_PROVIDERS.includes(provider)) {
    $("model_list_note").textContent = "";
    return;
  }
  const keep = modelToKeep();
  $("llm_model").innerHTML = "";
  $("model_list_note").textContent = "Loading models...";
  const params = new URLSearchParams({
    provider,
    base_url: $("llm_base_url").value.trim(),
    auth: currentAuth(),
    azure_endpoint: ($("azure_endpoint") && $("azure_endpoint").value.trim()) || "",
    azure_deployment: ($("azure_deployment") && $("azure_deployment").value.trim()) || "",
  });
  const headers = {};
  const typed = ($("llm_key") && $("llm_key").value.trim()) || "";
  if (typed) headers["X-Brief-Key"] = typed;
  try {
    const data = await api("/api/models?" + params.toString(), { headers });
    if (ticket !== modelLoad) return;
    renderModelOptions(data, keep);
  } catch (error) {
    if (ticket !== modelLoad) return;
    $("model_list_note").textContent = error.message;
  }
}

function fitFrame(frame, html) {
  const apply = () => {
    try {
      const doc = frame.contentDocument;
      const height = Math.max(doc.body.scrollHeight, doc.documentElement.scrollHeight);
      frame.style.height = height + 8 + "px";
    } catch (error) {
      frame.style.height = "1100px";
    }
  };
  frame.onload = apply;
  if (html !== undefined) {
    frame.srcdoc = html;
  } else {
    apply();
  }
}

async function loadPreview(sample) {
  setStatus("preview_status", "Writing the preview...");
  try {
    await saveConfig();
    const data = await api("/api/preview", {
      method: "POST",
      body: JSON.stringify({ sample: !!sample }),
    });
    fitFrame($("preview"), data.html);
    setStatus("preview_status", data.message + " Subject: " + data.subject, "ok");
  } catch (error) {
    setStatus("preview_status", error.message, "bad");
  }
}

async function loadSettings() {
  $("config_path").textContent = "Config file: " + (state.homeConfig || "");
  try {
    const report = await api("/api/doctor");
    renderDoctor(report);
    const logs = await api("/api/logs");
    $("log").textContent = logs.lines.length ? logs.lines.join("\n") : "No log lines yet.";
    const history = await api("/api/history");
    const box = $("history");
    box.innerHTML = "";
    const items = history.archives || [];
    if (!items.length) {
      box.textContent = "No saved copy yet. A dry run writes one.";
      return;
    }
    for (const item of items) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "quiet";
      button.textContent = item.name;
      button.addEventListener("click", () => {
        const frame = $("archive_view");
        frame.hidden = false;
        frame.onload = () => fitFrame(frame);
        frame.src = "/api/archive?name=" + encodeURIComponent(item.name);
      });
      box.appendChild(button);
    }
  } catch (error) {
    setStatus("settings_result", error.message, "bad");
  }
}

function renderDoctor(report) {
  const root = $("doctor");
  root.innerHTML = "";
  const summary = document.createElement("p");
  summary.className = "help";
  summary.textContent = report.ready_to_send
    ? "Ready to send a real daily brief."
    : "Not ready for a real daily send yet. The notes below say what is still sample data or still missing.";
  root.appendChild(summary);
  for (const check of report.checks || []) {
    const block = document.createElement("div");
    block.className = "check " + check.severity;
    const title = document.createElement("strong");
    title.textContent = check.summary;
    block.appendChild(title);
    if (check.fix) {
      const fix = document.createElement("p");
      fix.textContent = check.fix;
      block.appendChild(fix);
    }
    root.appendChild(block);
  }
}

function showManual(provider, data) {
  const node = $(provider + "_manual");
  if (!data || data.mode === "browser" || !data.url) {
    node.hidden = true;
    node.textContent = "";
    return;
  }
  node.hidden = false;
  node.textContent = data.mode === "device"
    ? (data.message || ("Open " + data.url + " and enter " + (data.user_code || "")))
    : "Open this address in a browser on this computer: " + data.url;
}

async function startSignIn(provider) {
  if (provider === "gemini") {
    const radio = document.querySelector('input[name="model_google_auth"][value="signin"]');
    if (radio) radio.checked = true;
    syncVisibility();
  }
  if (provider === "azure") {
    const radio = document.querySelector('input[name="model_azure_auth"][value="signin"]');
    if (radio) radio.checked = true;
    syncVisibility();
  }
  const slot = provider + "_status";
  const button = $(provider + "_signin");
  button.disabled = true;
  setStatus(slot, "Waiting for you to finish sign-in in the browser.");
  try {
    await saveConfig();
    const data = await api("/api/oauth/start", {
      method: "POST",
      body: JSON.stringify({ provider }),
    });
    showManual(provider, data);
    if (data.state === "error") {
      setStatus(slot, data.message || "Sign-in did not finish.", "bad");
      return;
    }
    if (data.mode === "device" || data.mode === "url") {
      setStatus(slot, data.message || "Open the address below to finish sign-in.");
    }
    for (let i = 0; i < 200; i++) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      const status = await api("/api/oauth/status?provider=" + encodeURIComponent(provider));
      if (status.state === "signed_in") {
        const boot = await api("/api/bootstrap");
        state.config = boot.config;
        state.secrets = boot.secrets || {};
        fill(state.config);
        const who = status.email ? "Signed in as " + status.email + "." : "Signed in.";
        setStatus(slot, who, "ok");
        return;
      }
      if (status.state === "error") {
        setStatus(slot, status.message || "Sign-in did not finish.", "bad");
        return;
      }
    }
    setStatus(slot, "Sign-in is still waiting. Finish it in the browser, or press Sign in again.", "bad");
  } catch (error) {
    setStatus(slot, error.message, "bad");
  } finally {
    button.disabled = false;
  }
}

async function signOut(provider) {
  const slot = provider + "_status";
  setStatus(slot, "Signing out...");
  try {
    const data = await api("/api/oauth/signout", {
      method: "POST",
      body: JSON.stringify({ provider }),
    });
    const boot = await api("/api/bootstrap");
    state.config = boot.config;
    state.secrets = boot.secrets || {};
    fill(state.config);
    setStatus(slot, data.message || "Signed out.", data.state === "signed_in" ? "bad" : "ok");
  } catch (error) {
    setStatus(slot, error.message, "bad");
  }
}

function watch() {
  document.querySelectorAll("[data-step]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await saveConfig();
        show(button.dataset.step);
      } catch (error) {
        setStatus("status", error.message, "bad");
      }
    });
  });
  document.querySelectorAll("[data-next]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await saveConfig();
        if (button.dataset.next === "delivery" && !$("from_address").value.trim()) {
          $("from_address").value = $("recipient").value.trim();
        }
        show(button.dataset.next);
      } catch (error) {
        setStatus("status", error.message, "bad");
      }
    });
  });
  ["cal_type", "email_type", "tasks_type", "chat_type", "delivery_method", "tradition"].forEach((id) => {
    $(id).addEventListener("change", syncVisibility);
  });
  $("llm_provider").addEventListener("change", () => {
    syncVisibility();
    setStatus("model_result", "");
    loadModels();
  });
  document.querySelectorAll('input[name="model_google_auth"], input[name="model_azure_auth"]').forEach((node) => {
    node.addEventListener("change", () => {
      syncVisibility();
      loadModels();
    });
  });
  ["model_google_client_id", "google_client_id"].forEach((id) => {
    $(id).addEventListener("input", () => {
      const other = id === "google_client_id" ? "model_google_client_id" : "google_client_id";
      $(other).value = $(id).value;
    });
  });
  ["model_microsoft_client_id", "microsoft_client_id"].forEach((id) => {
    $(id).addEventListener("input", () => {
      const other = id === "microsoft_client_id" ? "model_microsoft_client_id" : "microsoft_client_id";
      $(other).value = $(id).value;
    });
  });
  ["model_microsoft_tenant", "microsoft_tenant"].forEach((id) => {
    $(id).addEventListener("input", () => {
      const other = id === "microsoft_tenant" ? "model_microsoft_tenant" : "microsoft_tenant";
      $(other).value = $(id).value;
    });
  });
  if ($("azure_endpoint")) $("azure_endpoint").addEventListener("change", () => loadModels());
  if ($("azure_deployment")) {
    $("azure_deployment").addEventListener("change", () => {
      const typed = $("azure_deployment").value.trim();
      if ($("llm_provider").value === "azure" && typed) {
        state.modelChoice = { provider: "azure", id: typed };
      }
      loadModels();
    });
  }
  $("llm_base_url").addEventListener("change", () => loadModels());
  document.querySelectorAll("[data-open]").forEach((node) => {
    node.addEventListener("click", async (event) => {
      event.preventDefault();
      try {
        const data = await api("/api/open", {
          method: "POST",
          body: JSON.stringify({ id: node.dataset.open }),
        });
        if (!data.opened) {
          setStatus("model_result", "No browser opened. Open this address: " + data.url, "bad");
        }
      } catch (error) {
        setStatus("model_result", error.message, "bad");
      }
    });
  });
  $("refresh_models").addEventListener("click", () => loadModels());
  $("llm_model").addEventListener("change", () => {
    syncCustomModel();
    rememberModel();
    if ($("llm_provider").value === "azure" && $("llm_model").value && $("llm_model").value !== "__custom__") {
      $("azure_deployment").value = $("llm_model").value;
    }
  });
  $("llm_model_custom").addEventListener("input", rememberModel);
  $("llm_model_custom").addEventListener("change", rememberModel);
  ["google", "microsoft", "gemini", "azure"].forEach((provider) => {
    $(provider + "_signin").addEventListener("click", () => startSignIn(provider));
    $(provider + "_reconnect").addEventListener("click", () => startSignIn(provider));
    $(provider + "_signout").addEventListener("click", () => signOut(provider));
  });
  document.querySelectorAll("[data-save-secret]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        const input = $(button.dataset.input);
        await saveSecret(button.dataset.saveSecret, input ? input.value : "");
      } catch (error) {
        setStatus("status", error.message, "bad");
      }
    });
  });
  $("save_llm_key").addEventListener("click", async () => {
    try {
      const provider = $("llm_provider").value;
      if (provider === "google" || provider === "azure") {
        const radio = document.querySelector(`input[name="model_${provider}_auth"][value="key"]`);
        if (radio) radio.checked = true;
      }
      await saveSecret(KEY_NAMES[provider] || "BRIEF_LLM_API_KEY", $("llm_key").value);
      $("llm_key").value = "";
      await loadModels();
    } catch (error) {
      setStatus("model_result", error.message, "bad");
    }
  });
  $("test_llm").addEventListener("click", async () => {
    setStatus("model_result", "Testing...");
    try {
      await saveConfig();
      const data = await api("/api/test/llm", { method: "POST", body: "{}" });
      setStatus("model_result", data.message, "ok");
      await loadModels();
    } catch (error) {
      setStatus("model_result", error.message, "bad");
    }
  });
  document.querySelectorAll("[data-test-source]").forEach((button) => {
    button.addEventListener("click", async () => {
      const name = button.dataset.testSource;
      const slot = "result-" + name;
      setStatus(slot, "Testing...");
      try {
        await saveConfig();
        const data = await api("/api/test/source", { method: "POST", body: JSON.stringify({ source: name }) });
        setStatus(slot, data.message, "ok");
      } catch (error) {
        setStatus(slot, error.message, "bad");
      }
    });
  });
  $("refresh_preview").addEventListener("click", () => loadPreview(false));
  $("preview_sample").addEventListener("click", () => loadPreview(true));
  $("send_test").addEventListener("click", async () => {
    setStatus("delivery_result", "Sending a test to your address...");
    try {
      await saveConfig();
      const data = await api("/api/send-test", { method: "POST", body: "{}" });
      setStatus("delivery_result", data.message, "ok");
    } catch (error) {
      setStatus("delivery_result", error.message, "bad");
    }
  });
  $("schedule_on").addEventListener("click", () => schedule("on"));
  $("schedule_off").addEventListener("click", () => schedule("off"));
  $("run_doctor").addEventListener("click", loadSettings);
  $("send_now").addEventListener("click", () => runNow(false));
  $("dry_now").addEventListener("click", () => runNow(true));
  window.addEventListener("hashchange", () => show(location.hash.replace("#", "")));
}

async function schedule(action) {
  setStatus("schedule_result", action === "on" ? "Installing the daily job..." : "Removing the daily job...");
  try {
    await saveConfig();
    const data = await api("/api/schedule", { method: "POST", body: JSON.stringify({ action }) });
    setStatus("schedule_result", data.message, "ok");
  } catch (error) {
    setStatus("schedule_result", error.message, "bad");
  }
}

async function runNow(dry) {
  setStatus("settings_result", dry ? "Writing a dry run..." : "Sending...");
  try {
    await saveConfig();
    const data = await api("/api/run", { method: "POST", body: JSON.stringify({ dry_run: dry }) });
    setStatus("settings_result", data.message, data.ok ? "ok" : "bad");
    await loadSettings();
  } catch (error) {
    setStatus("settings_result", error.message, "bad");
  }
}

async function boot() {
  const data = await api("/api/bootstrap");
  state.config = data.config;
  state.secrets = data.secrets || {};
  state.homeConfig = data.config_path;
  if (!state.config.timezone || state.config.timezone === "UTC") {
    const guess = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (guess) state.config.timezone = guess;
  }
  fill(state.config);
  $("config_path").textContent = "Config file: " + data.config_path;
  watch();
  show(location.hash.replace("#", "") || "basics");
}

boot().catch((error) => setStatus("status", error.message, "bad"));
