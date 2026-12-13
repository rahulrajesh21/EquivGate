"use strict";

const ICONS = ["📄", "🚀", "📋", "💡", "🧩", "📊", "🔐", "🗓", "✨"];
const COVERS = ["gradient-slate", "gradient-amber", "gradient-sage", "gradient-rose"];
const SLASH_TYPES = [
  { kind: "paragraph", badge: "T", title: "Text", desc: "Plain text block" },
  { kind: "h1", badge: "H1", title: "Heading 1", desc: "Big section heading" },
  { kind: "h2", badge: "H2", title: "Heading 2", desc: "Medium section heading" },
  { kind: "h3", badge: "H3", title: "Heading 3", desc: "Small section heading" },
  { kind: "todo", badge: "☑", title: "To-do list", desc: "Track tasks with a checkbox" },
  { kind: "bullet_list", badge: "•", title: "Bulleted list", desc: "Create a simple bulleted list" },
  { kind: "callout", badge: "💡", title: "Callout", desc: "Make writing stand out" },
  { kind: "quote", badge: "❝", title: "Quote", desc: "Capture a quote" },
  { kind: "toggle", badge: "▶", title: "Toggle list", desc: "Toggles hide and show content" },
  { kind: "code", badge: "</>", title: "Code", desc: "Capture a code snippet" },
  { kind: "divider", badge: "—", title: "Divider", desc: "Visually divide blocks" },
];

const state = {
  snapshot: null,
  selectedPageId: null,
  expanded: new Set(),
  slashTargetBlockId: null,
};

function showToast(text) {
  const el = document.getElementById("toast");
  el.textContent = text;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 3200);
}

async function apiGet(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function apiPost(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

function activeRole() {
  return document.getElementById("role-select").value;
}

function retentionDays() {
  return Number(document.getElementById("retention-select").value);
}

async function dispatchAction(payload) {
  const res = await apiPost("/api/action", {
    ...payload,
    actor_role: activeRole(),
    trash_retention_days: retentionDays(),
  });
  state.snapshot = res.snapshot;
  const o = res.outcome;
  if (o.status === "REJECTED") {
    showToast(`Blocked (${o.reason_code})`);
  } else {
    showToast(`${o.reason_code}${o.storage_kb_delta !== "0.00" ? ` · +${o.storage_kb_delta} KB` : ""}`);
  }
  render();
  return o;
}

function currentPage() {
  if (!state.snapshot) return null;
  const pages = state.snapshot.pages;
  return pages.find((p) => p.page_id === state.selectedPageId) || pages.find((p) => Number(p.is_trashed) === 0) || pages[0];
}

function currentWorkspace(page) {
  if (!state.snapshot || !page) return null;
  return state.snapshot.workspaces.find((w) => w.workspace_id === page.workspace_id) || state.snapshot.workspaces[0];
}

function renderSidebar() {
  const pages = state.snapshot.pages;
  const live = pages.filter((p) => Number(p.is_trashed) === 0);
  const trashed = pages.filter((p) => Number(p.is_trashed) === 1);
  const active = currentPage();
  const ws = currentWorkspace(active);

  if (ws) {
    document.getElementById("ws-plan").textContent = ws.plan_tier;
    document.getElementById("quota-text").textContent =
      ws.plan_tier === "FREE" ? `${ws.block_count} / 1000` : `${ws.block_count} (Unlimited)`;
    const pct = ws.plan_tier === "FREE" ? Math.min(100, Math.round((ws.block_count / 1000) * 100)) : 20;
    document.getElementById("quota-fill").style.width = `${pct}%`;
  }

  document.getElementById("trash-count").textContent = String(trashed.length);

  // Favorites
  const favs = live.filter((p) => Number(p.is_favorite) === 1);
  const favSection = document.getElementById("favorites-section");
  const favList = document.getElementById("favorites-list");
  favList.innerHTML = "";
  favSection.classList.toggle("hidden", favs.length === 0);
  for (const p of favs) {
    const row = document.createElement("div");
    row.className = `tree-row${active && active.page_id === p.page_id ? " active" : ""}`;
    row.innerHTML = `<span style="width:18px;text-align:center">${p.icon || "📄"}</span><span class="tree-title"></span>`;
    row.querySelector(".tree-title").textContent = p.title || "Untitled";
    row.onclick = () => selectPage(p.page_id);
    favList.appendChild(row);
  }

  // Nested Tree
  const tree = document.getElementById("page-tree");
  tree.innerHTML = "";
  const byParent = new Map();
  for (const p of live) {
    const parent = p.parent_page_id || "";
    if (!byParent.has(parent)) byParent.set(parent, []);
    byParent.get(parent).push(p);
  }

  function appendNodes(parentId, depth) {
    for (const p of byParent.get(parentId) || []) {
      const children = byParent.get(p.page_id) || [];
      const isOpen = state.expanded.has(p.page_id);
      const row = document.createElement("div");
      row.className = `tree-row${active && active.page_id === p.page_id ? " active" : ""}`;
      row.style.paddingLeft = `${6 + depth * 14}px`;

      const caret = document.createElement("button");
      caret.className = "tree-caret";
      caret.textContent = children.length ? (isOpen ? "▾" : "▸") : "•";
      caret.onclick = (e) => {
        e.stopPropagation();
        if (isOpen) state.expanded.delete(p.page_id);
        else state.expanded.add(p.page_id);
        renderSidebar();
      };

      const icon = document.createElement("span");
      icon.textContent = p.icon || "📄";

      const title = document.createElement("span");
      title.className = "tree-title";
      title.textContent = p.title || "Untitled";

      const actions = document.createElement("div");
      actions.className = "tree-actions";
      const addBtn = document.createElement("button");
      addBtn.className = "mini-plus";
      addBtn.textContent = "＋";
      addBtn.title = "Add subpage";
      addBtn.onclick = async (e) => {
        e.stopPropagation();
        const created = await apiPost("/api/pages/create", {
          workspace_id: p.workspace_id,
          parent_page_id: p.page_id,
          title: "Untitled",
        });
        state.snapshot = created.snapshot;
        state.expanded.add(p.page_id);
        selectPage(created.page_id);
      };
      actions.appendChild(addBtn);

      row.append(caret, icon, title, actions);
      row.onclick = () => selectPage(p.page_id);
      tree.appendChild(row);

      if (children.length && isOpen) {
        appendNodes(p.page_id, depth + 1);
      }
    }
  }
  appendNodes("", 0);
}

function renderBreadcrumbs(page) {
  const nav = document.getElementById("breadcrumbs");
  nav.innerHTML = "";
  const pagesById = new Map(state.snapshot.pages.map((p) => [p.page_id, p]));
  const chain = [];
  let cur = page;
  while (cur) {
    chain.unshift(cur);
    cur = cur.parent_page_id ? pagesById.get(cur.parent_page_id) : null;
  }
  chain.forEach((p, idx) => {
    if (idx > 0) {
      const sep = document.createElement("span");
      sep.className = "crumb-sep";
      sep.textContent = "/";
      nav.appendChild(sep);
    }
    const btn = document.createElement("button");
    btn.className = "crumb-btn";
    btn.innerHTML = `<span>${p.icon || "📄"}</span><span></span>`;
    btn.querySelectorAll("span")[1].textContent = p.title || "Untitled";
    btn.onclick = () => selectPage(p.page_id);
    nav.appendChild(btn);
  });
}

function renderPage(page) {
  renderBreadcrumbs(page);
  document.getElementById("locked-pill").classList.toggle("hidden", Number(page.is_locked) !== 1);
  document.getElementById("fav-btn").textContent = Number(page.is_favorite) === 1 ? "★" : "☆";
  const trashed = Number(page.is_trashed) === 1;
  document.getElementById("trashed-banner").classList.toggle("hidden", !trashed);
  document.getElementById("trashed-days").textContent = String(page.days_in_trash);

  const cover = document.getElementById("page-cover");
  cover.className = `page-cover ${page.cover || "gradient-slate"}`;
  document.getElementById("page-icon-btn").textContent = page.icon || "📄";

  const titleEl = document.getElementById("page-title");
  if (document.activeElement !== titleEl) {
    titleEl.textContent = page.title || "";
  }

  const ws = currentWorkspace(page);
  const props = document.getElementById("page-props");
  props.innerHTML = `
    <div class="prop-key">👤 Owner</div>
    <div class="prop-val"><span class="tag-pill">${page.owner_email || "owner@acme.io"}</span></div>
    <div class="prop-key">🏷 Status</div>
    <div class="prop-val"><span class="tag-pill tag-blue">${page.status_label || "Active"}</span></div>
    <div class="prop-key">🧱 Page Stats</div>
    <div class="prop-val">
      <span class="tag-pill tag-green">${page.block_count} blocks</span>
      <span class="tag-pill tag-amber">rev ${page.revision}</span>
      ${ws ? `<span class="tag-pill">${ws.storage_kb} KB workspace</span>` : ""}
      ${Number(page.public_access) === 1 ? `<span class="tag-pill tag-blue">Public web</span>` : ""}
    </div>
  `;

  const blocks = state.snapshot.blocks.filter((b) => b.page_id === page.page_id);
  const root = document.getElementById("blocks-root");
  root.innerHTML = "";
  for (const b of blocks) {
    root.appendChild(renderBlock(page, b));
  }
}

function renderBlock(page, block) {
  const row = document.createElement("div");
  row.className = `block-row kind-${block.kind}${Number(block.checked) === 1 ? " checked" : ""}`;

  const gutter = document.createElement("div");
  gutter.className = "block-gutter";
  const addBtn = document.createElement("button");
  addBtn.className = "gutter-btn";
  addBtn.textContent = "＋";
  addBtn.title = "Insert block below";
  addBtn.onclick = (e) => openSlashMenu(e.currentTarget, block.block_id);
  gutter.appendChild(addBtn);
  row.appendChild(gutter);

  if (block.kind === "divider") {
    const div = document.createElement("div");
    div.className = "kind-divider";
    row.appendChild(div);
    return row;
  }

  if (block.kind === "database") {
    const props = JSON.parse(block.props_json || "{}");
    const rows = props.rows || [];
    const wrap = document.createElement("div");
    wrap.className = "notion-table-wrap";
    wrap.innerHTML = `
      <table class="notion-table">
        <thead><tr><th>Name</th><th>Status</th><th>Owner</th><th>Due</th></tr></thead>
        <tbody>
          ${rows
            .map(
              (r) =>
                `<tr><td>${r.name}</td><td><span class="tag-pill tag-${r.tone || "blue"}">${r.status}</span></td><td>${r.owner}</td><td>${r.due}</td></tr>`
            )
            .join("")}
        </tbody>
      </table>
    `;
    row.appendChild(wrap);
    return row;
  }

  if (block.kind === "todo") {
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "todo-box";
    cb.checked = Number(block.checked) === 1;
    cb.onchange = () => {
      dispatchAction({
        page_id: page.page_id,
        action: "UPDATE_PAGE",
        content_bytes: 20,
        update_block: { block_id: block.block_id, checked: cb.checked },
      });
    };
    row.appendChild(cb);
  } else if (block.kind === "callout") {
    const props = JSON.parse(block.props_json || "{}");
    const icon = document.createElement("span");
    icon.textContent = props.icon || "💡";
    row.appendChild(icon);
  } else if (block.kind === "toggle") {
    const wrap = document.createElement("div");
    wrap.style.flex = "1";
    const head = document.createElement("div");
    head.className = "kind-toggle-head";
    const tri = document.createElement("button");
    tri.className = "tree-caret";
    const props = JSON.parse(block.props_json || "{}");
    let open = Boolean(props.open);
    tri.textContent = open ? "▼" : "▶";
    const label = document.createElement("span");
    label.textContent = block.content;
    const body = document.createElement("div");
    body.className = `toggle-body${open ? "" : " hidden"}`;
    body.textContent = props.details || "Nested details inside toggle.";
    tri.onclick = () => {
      open = !open;
      tri.textContent = open ? "▼" : "▶";
      body.classList.toggle("hidden", !open);
    };
    head.append(tri, label);
    wrap.append(head, body);
    row.appendChild(wrap);
    return row;
  }

  const editable = document.createElement("div");
  editable.className = "block-content";
  editable.contentEditable = "true";
  editable.textContent = block.content;
  editable.onkeydown = (e) => {
    if (e.key === "/") {
      setTimeout(() => openSlashMenu(editable, block.block_id), 0);
    } else if (e.key === "Enter" && block.kind !== "code") {
      e.preventDefault();
      editable.blur();
      createNewBlock(page, "paragraph", "", block.sort_order + 1);
    }
  };
  editable.onblur = () => {
    if (editable.textContent !== block.content) {
      dispatchAction({
        page_id: page.page_id,
        action: "UPDATE_PAGE",
        content_bytes: new TextEncoder().encode(editable.textContent).length,
        update_block: { block_id: block.block_id, content: editable.textContent },
      });
    }
  };
  row.appendChild(editable);
  return row;
}

async function createNewBlock(page, kind, content, sortOrder) {
  const bytes = Math.max(40, new TextEncoder().encode(content || "New block").length);
  await dispatchAction({
    page_id: page.page_id,
    action: "CREATE_BLOCK",
    block_delta: 1,
    content_bytes: bytes,
    block: {
      block_id: `BLK-${Date.now()}`,
      sort_order: sortOrder,
      kind,
      content,
    },
  });
}

function openSlashMenu(anchorEl, blockId) {
  state.slashTargetBlockId = blockId;
  const menu = document.getElementById("slash-menu");
  const rect = anchorEl.getBoundingClientRect();
  menu.style.left = `${Math.min(window.innerWidth - 280, Math.max(12, rect.left))}px`;
  menu.style.top = `${Math.min(window.innerHeight - 330, rect.bottom + 4)}px`;
  menu.classList.remove("hidden");
}

function selectPage(pageId) {
  state.selectedPageId = pageId;
  render();
}

function render() {
  if (!state.snapshot) return;
  const page = currentPage();
  if (page) {
    state.selectedPageId = page.page_id;
    renderPage(page);
  }
  renderSidebar();
}

function renderTrashModal() {
  const days = retentionDays();
  document.getElementById("trash-window-label").textContent = `${days} days`;
  const trashed = state.snapshot.pages.filter((p) => Number(p.is_trashed) === 1);
  const list = document.getElementById("trash-list");
  if (!trashed.length) {
    list.innerHTML = `<div style="color:var(--text-muted);font-size:13px">Trash is empty.</div>`;
    return;
  }
  list.innerHTML = "";
  for (const p of trashed) {
    const row = document.createElement("div");
    row.className = "trash-row";
    const expired = Number(p.days_in_trash) > days;
    row.innerHTML = `
      <div>
        <span>${p.icon || "📄"} <strong>${p.title}</strong></span>
        <div style="font-size:11.5px;color:var(--text-muted)">
          In trash for ${p.days_in_trash} days · ${expired ? `Expired (>${days}d)` : "Eligible to restore"}
        </div>
      </div>
      <button class="banner-btn">${expired ? "Try restore" : "Restore"}</button>
    `;
    row.querySelector("button").onclick = async () => {
      await dispatchAction({ page_id: p.page_id, action: "RESTORE_PAGE" });
      renderTrashModal();
    };
    list.appendChild(row);
  }
}

function renderShareModal() {
  const page = currentPage();
  if (!page) return;
  document.getElementById("share-page-name").textContent = page.title || "Untitled";
  document.getElementById("public-toggle").checked = Number(page.public_access) === 1;
  const perms = state.snapshot.permissions.filter((p) => p.page_id === page.page_id);
  const list = document.getElementById("perm-list");
  list.innerHTML = perms.length
    ? perms
        .map(
          (p) =>
            `<div class="perm-row"><span>${p.principal}${Number(p.is_guest) ? ' <span class="tag-pill tag-amber">Guest</span>' : ""}</span><span class="tag-pill">${p.role}</span></div>`
        )
        .join("")
    : `<div style="font-size:12.5px;color:var(--text-muted)">Only workspace members have access.</div>`;
}

function wireEvents() {
  const slashRoot = document.getElementById("slash-options");
  for (const opt of SLASH_TYPES) {
    const btn = document.createElement("button");
    btn.className = "slash-option";
    btn.innerHTML = `<span class="slash-badge">${opt.badge}</span><div><div class="slash-title">${opt.title}</div><div class="slash-desc">${opt.desc}</div></div>`;
    btn.onclick = async () => {
      document.getElementById("slash-menu").classList.add("hidden");
      const page = currentPage();
      if (!page) return;
      const blocks = state.snapshot.blocks.filter((b) => b.page_id === page.page_id);
      const maxOrder = blocks.reduce((m, b) => Math.max(m, Number(b.sort_order)), 0);
      await createNewBlock(page, opt.kind, opt.kind === "divider" ? "" : `${opt.title}`, maxOrder + 1);
    };
    slashRoot.appendChild(btn);
  }

  document.addEventListener("click", (e) => {
    if (!e.target.closest("#slash-menu") && !e.target.closest(".gutter-btn")) {
      document.getElementById("slash-menu").classList.add("hidden");
    }
    if (!e.target.closest(".menu-wrap")) {
      document.getElementById("more-menu").classList.add("hidden");
    }
  });

  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.onclick = () => document.getElementById(btn.dataset.close).classList.add("hidden");
  });

  document.getElementById("collapse-sidebar-btn").onclick = () => {
    document.getElementById("sidebar").classList.add("collapsed");
    document.getElementById("expand-sidebar-btn").classList.remove("hidden");
  };
  document.getElementById("expand-sidebar-btn").onclick = () => {
    document.getElementById("sidebar").classList.remove("collapsed");
    document.getElementById("expand-sidebar-btn").classList.add("hidden");
  };

  document.getElementById("theme-btn").onclick = () => {
    document.body.classList.toggle("theme-dark");
    document.body.classList.toggle("theme-light");
  };

  document.getElementById("more-btn").onclick = (e) => {
    e.stopPropagation();
    document.getElementById("more-menu").classList.toggle("hidden");
  };

  document.getElementById("page-title").onblur = (e) => {
    const page = currentPage();
    if (!page) return;
    const next = e.target.textContent.trim() || "Untitled";
    if (next !== page.title) {
      dispatchAction({ page_id: page.page_id, action: "UPDATE_PAGE", title: next, content_bytes: 40 });
    }
  };

  const cycleIcon = () => {
    const page = currentPage();
    if (!page) return;
    const next = ICONS[(ICONS.indexOf(page.icon) + 1) % ICONS.length];
    dispatchAction({ page_id: page.page_id, action: "UPDATE_PAGE", content_bytes: 0, ui_meta: { icon: next } });
  };
  document.getElementById("page-icon-btn").onclick = cycleIcon;
  document.getElementById("cycle-icon-btn").onclick = cycleIcon;

  const cycleCover = () => {
    const page = currentPage();
    if (!page) return;
    const next = COVERS[(COVERS.indexOf(page.cover) + 1) % COVERS.length];
    dispatchAction({ page_id: page.page_id, action: "UPDATE_PAGE", content_bytes: 0, ui_meta: { cover: next } });
  };
  document.getElementById("change-cover-btn").onclick = cycleCover;
  document.getElementById("cycle-cover-btn").onclick = cycleCover;

  document.getElementById("fav-btn").onclick = () => {
    const page = currentPage();
    if (!page) return;
    dispatchAction({
      page_id: page.page_id,
      action: "UPDATE_PAGE",
      content_bytes: 0,
      ui_meta: { is_favorite: Number(page.is_favorite) === 1 ? 0 : 1 },
    });
  };

  document.getElementById("toggle-lock-btn").onclick = () => {
    const page = currentPage();
    if (!page) return;
    document.getElementById("more-menu").classList.add("hidden");
    dispatchAction({
      page_id: page.page_id,
      action: "UPDATE_PAGE",
      content_bytes: 0,
      lock_page: Number(page.is_locked) !== 1,
    });
  };

  document.getElementById("trash-current-btn").onclick = () => {
    const page = currentPage();
    if (!page) return;
    document.getElementById("more-menu").classList.add("hidden");
    dispatchAction({ page_id: page.page_id, action: "TRASH_PAGE" });
  };

  document.getElementById("banner-restore-btn").onclick = () => {
    const page = currentPage();
    if (page) dispatchAction({ page_id: page.page_id, action: "RESTORE_PAGE" });
  };

  document.getElementById("export-md-btn").onclick = () => {
    const page = currentPage();
    if (!page) return;
    const blocks = state.snapshot.blocks.filter((b) => b.page_id === page.page_id);
    const md = [`# ${page.title}`, "", ...blocks.map((b) => b.content)].join("\n");
    const blob = new Blob([md], { type: "text/markdown" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${(page.title || "page").toLowerCase().replace(/\s+/g, "-")}.md`;
    a.click();
  };

  document.getElementById("append-block-btn").onclick = () => {
    const page = currentPage();
    if (!page) return;
    const blocks = state.snapshot.blocks.filter((b) => b.page_id === page.page_id);
    const maxOrder = blocks.reduce((m, b) => Math.max(m, Number(b.sort_order)), 0);
    createNewBlock(page, "paragraph", "New note block", maxOrder + 1);
  };

  const createRootPage = async () => {
    const ws = state.snapshot.workspaces[0];
    const res = await apiPost("/api/pages/create", { workspace_id: ws.workspace_id, title: "Untitled" });
    state.snapshot = res.snapshot;
    selectPage(res.page_id);
  };
  document.getElementById("new-root-page-btn").onclick = createRootPage;
  document.getElementById("add-ws-page-btn").onclick = createRootPage;

  document.getElementById("share-btn").onclick = () => {
    renderShareModal();
    document.getElementById("share-popover").classList.remove("hidden");
  };

  document.getElementById("send-invite-btn").onclick = async () => {
    const page = currentPage();
    const email = document.getElementById("share-email").value.trim();
    if (!page || !email) return;
    await dispatchAction({
      page_id: page.page_id,
      action: "SHARE_PAGE",
      target_principal: email,
      target_role: document.getElementById("share-role").value,
      is_guest: document.getElementById("share-is-guest").checked,
    });
    document.getElementById("share-email").value = "";
    renderShareModal();
  };

  document.getElementById("public-toggle").onchange = async (e) => {
    const page = currentPage();
    if (!page) return;
    await dispatchAction({
      page_id: page.page_id,
      action: "SHARE_PAGE",
      target_principal: "public@web",
      target_role: "VIEWER",
      is_guest: false,
      public_access: e.target.checked,
    });
    renderShareModal();
  };

  document.getElementById("open-trash-btn").onclick = () => {
    renderTrashModal();
    document.getElementById("trash-modal").classList.remove("hidden");
  };

  const openSearch = () => {
    document.getElementById("search-modal").classList.remove("hidden");
    const input = document.getElementById("search-input");
    input.value = "";
    renderSearch("");
    input.focus();
  };
  const renderSearch = (q) => {
    const matches = state.snapshot.pages.filter((p) => (p.title || "").toLowerCase().includes(q.toLowerCase()));
    const box = document.getElementById("search-results");
    box.innerHTML = "";
    for (const p of matches) {
      const item = document.createElement("div");
      item.className = "search-item";
      item.innerHTML = `<span>${p.icon || "📄"} ${p.title}</span><span style="font-size:11.5px;color:var(--text-faint)">${Number(p.is_trashed) ? "Trash" : "Page"}</span>`;
      item.onclick = () => {
        document.getElementById("search-modal").classList.add("hidden");
        selectPage(p.page_id);
      };
      box.appendChild(item);
    }
  };
  document.getElementById("open-search-btn").onclick = openSearch;
  document.getElementById("search-input").oninput = (e) => renderSearch(e.target.value);
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openSearch();
    }
  });

  document.getElementById("open-updates-btn").onclick = () => {
    document.getElementById("info-title").textContent = "Workspace activity ledger";
    document.getElementById("info-body").innerHTML = state.snapshot.events
      .map(
        (ev) =>
          `<div class="perm-row"><span><strong>${ev.action}</strong> on ${ev.page_id}</span><span class="tag-pill">${ev.reason_code}</span></div>`
      )
      .join("");
    document.getElementById("info-modal").classList.remove("hidden");
  };

  document.getElementById("open-settings-btn").onclick = () => {
    const ws = state.snapshot.workspaces[0];
    document.getElementById("info-title").textContent = "Settings & members";
    document.getElementById("info-body").innerHTML = `
      <div class="perm-row"><span>Workspace ID</span><span class="tag-pill">${ws.workspace_id}</span></div>
      <div class="perm-row"><span>Plan tier</span><span class="tag-pill tag-blue">${ws.plan_tier}</span></div>
      <div class="perm-row"><span>Blocks used</span><span>${ws.block_count} / ${ws.plan_tier === "FREE" ? "1000" : "Unlimited"}</span></div>
      <div class="perm-row"><span>Guest seats used</span><span>${ws.guest_count} / ${ws.plan_tier === "FREE" ? "5" : "Unlimited"}</span></div>
      <div class="perm-row"><span>Storage used</span><span>${ws.storage_kb} KB</span></div>
    `;
    document.getElementById("info-modal").classList.remove("hidden");
  };
}

async function boot() {
  wireEvents();
  state.snapshot = await apiGet("/api/workspace");
  for (const p of state.snapshot.pages) {
    if (!p.parent_page_id) state.expanded.add(p.page_id);
  }
  render();
}

boot().catch((err) => showToast(`Failed to load workspace: ${err.message}`));
