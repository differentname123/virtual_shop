(function () {
  const rootLang = (document.documentElement.dataset.lang || "zh").toLowerCase() === "en" ? "en" : "zh";
  let toastTimer = null;
  const btnTimers = new WeakMap();

  function applyI18nNodes() {
    const attr = rootLang === "en" ? "data-i18n-en" : "data-i18n-zh";
    document.querySelectorAll("[data-i18n-zh]").forEach((el) => {
      const val = el.getAttribute(attr) || el.getAttribute("data-i18n-zh") || "";
      if (val) el.textContent = val;
    });
    document.querySelectorAll("[data-ph-zh]").forEach((el) => {
      const phAttr = rootLang === "en" ? "data-ph-en" : "data-ph-zh";
      const val = el.getAttribute(phAttr) || el.getAttribute("data-ph-zh") || "";
      if (val) el.setAttribute("placeholder", val);
    });
    document.querySelectorAll("[data-title-zh]").forEach((el) => {
      const tAttr = rootLang === "en" ? "data-title-en" : "data-title-zh";
      const val = el.getAttribute(tAttr) || el.getAttribute("data-title-zh") || "";
      if (val) el.setAttribute("title", val);
    });
  }

  function showToast(msg) {
    const el = document.getElementById("wt-toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 1800);
  }

  function flashButtonCopied(triggerBtn) {
    if (!triggerBtn || typeof triggerBtn.textContent !== "string") return;
    if (!triggerBtn.dataset.wtOrigText) {
      triggerBtn.dataset.wtOrigText = triggerBtn.textContent;
    }
    const prevTimer = btnTimers.get(triggerBtn);
    if (prevTimer) clearTimeout(prevTimer);
    triggerBtn.textContent = rootLang === "en" ? "✓ Copied" : "✓ 已复制";
    triggerBtn.classList.add("btn-copied");
    const timer = setTimeout(() => {
      triggerBtn.textContent = triggerBtn.dataset.wtOrigText || triggerBtn.textContent;
      triggerBtn.classList.remove("btn-copied");
      btnTimers.delete(triggerBtn);
    }, 1200);
    btnTimers.set(triggerBtn, timer);
  }

  async function copyText(text, triggerBtn) {
    const content = String(text ?? "");
    if (!content) {
      showToast(rootLang === "en" ? "Nothing to copy" : "暂无可复制内容");
      return false;
    }
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(content);
      } else {
        const ta = document.createElement("textarea");
        ta.value = content;
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      showToast(rootLang === "en" ? "Copied!" : "已复制");
      if (triggerBtn) flashButtonCopied(triggerBtn);
      return true;
    } catch (_err) {
      showToast(rootLang === "en" ? "Copy failed" : "复制失败");
      return false;
    }
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function initSidebar() {
    const menuBtn = document.getElementById("wt-menu-btn");
    const sidebar = document.getElementById("wt-sidebar");
    const backdrop = document.getElementById("wt-sidebar-backdrop");
    if (!menuBtn || !sidebar || !backdrop) return;

    function setOpen(nextOpen) {
      sidebar.classList.toggle("open", nextOpen);
      backdrop.hidden = !nextOpen;
      menuBtn.setAttribute("aria-expanded", nextOpen ? "true" : "false");
    }

    menuBtn.addEventListener("click", () => setOpen(!sidebar.classList.contains("open")));
    backdrop.addEventListener("click", () => setOpen(false));
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && sidebar.classList.contains("open")) setOpen(false);
    });
  }

  function matchesSearch(haystack, query) {
    const tokens = String(query || "").trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (!tokens.length) return true;
    const hay = String(haystack || "").toLowerCase();
    return tokens.every((tok) => hay.includes(tok));
  }

  function initSwitcher() {
    const switcher = document.getElementById("wt-switcher");
    if (!switcher) return;
    const filterInput = document.getElementById("wt-switcher-filter");
    const items = Array.from(switcher.querySelectorAll(".switcher-item"));
    const groups = Array.from(switcher.querySelectorAll(".switcher-group"));

    function applyFilter() {
      const q = filterInput ? filterInput.value : "";
      items.forEach((item) => {
        const hay = item.dataset.search || item.textContent || "";
        item.style.display = matchesSearch(hay, q) ? "" : "none";
      });
      groups.forEach((grp) => {
        const hasVisible = Array.from(grp.querySelectorAll(".switcher-item")).some(
          (item) => item.style.display !== "none"
        );
        grp.style.display = hasVisible ? "" : "none";
      });
    }

    if (filterInput) {
      filterInput.addEventListener("input", applyFilter);
    }

    switcher.addEventListener("toggle", () => {
      if (switcher.open && filterInput) {
        setTimeout(() => filterInput.focus(), 20);
      }
    });

    document.addEventListener("click", (e) => {
      if (switcher.open && !switcher.contains(e.target)) {
        switcher.open = false;
      }
    });

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        switcher.open = !switcher.open;
        if (switcher.open && filterInput) {
          filterInput.focus();
          filterInput.select();
        }
      } else if (e.key === "Escape" && switcher.open) {
        switcher.open = false;
      }
    });
  }

  function initHubLiveFilter() {
    const searchInput = document.getElementById("hub-search-input");
    const sections = Array.from(document.querySelectorAll(".hub-section"));
    const emptyLive = document.getElementById("hub-empty-live");
    if (!searchInput || !sections.length) return;

    function runFilter() {
      const rawQ = searchInput.value;
      let visibleTotal = 0;
      sections.forEach((sec) => {
        const cards = Array.from(sec.querySelectorAll(".tool-card"));
        let secVisible = 0;
        cards.forEach((card) => {
          const hay = card.dataset.search || card.textContent || "";
          const show = matchesSearch(hay, rawQ);
          card.style.display = show ? "" : "none";
          if (show) {
            secVisible += 1;
            visibleTotal += 1;
          }
        });
        sec.style.display = secVisible > 0 ? "" : "none";
      });
      if (emptyLive) {
        emptyLive.style.display = visibleTotal === 0 ? "block" : "none";
      }
    }

    searchInput.addEventListener("input", runFilter);
  }

  window.WT = {
    lang: rootLang,
    t(zh, en) {
      return rootLang === "en" ? (en || zh) : zh;
    },
    toast: showToast,
    copyText,
    escapeHtml,
    matchesSearch,
    refreshI18n: applyI18nNodes,
  };

  function boot() {
    applyI18nNodes();
    initSidebar();
    initSwitcher();
    initHubLiveFilter();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
