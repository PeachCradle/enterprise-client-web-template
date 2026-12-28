(function () {
  const root = document.documentElement;
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const stored = localStorage.getItem("theme");
  const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  root.setAttribute("data-theme", stored || (prefersDark ? "dark" : "light"));
  root.classList.add("js");

  /* ---- Liquid Glass Toast System ---- */
  function showToast(message, type) {
    const stack = document.querySelector("[data-toast-stack]");
    if (!stack || !message) return;
    const toast = document.createElement("div");
    toast.className = "toast" + (type ? " " + type : "");
    const dot = document.createElement("span");
    dot.className = "toast-dot";
    dot.setAttribute("aria-hidden", "true");
    const label = document.createElement("span");
    label.textContent = message;
    toast.appendChild(dot);
    toast.appendChild(label);
    stack.appendChild(toast);

    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        toast.classList.add("is-visible");
      });
    });

    const dismiss = () => {
      if (toast.classList.contains("is-leaving")) return;
      toast.classList.add("is-leaving");
      toast.classList.remove("is-visible");
      window.setTimeout(() => toast.remove(), reduceMotion ? 10 : 500);
    };
    toast.addEventListener("click", dismiss);
    window.setTimeout(dismiss, 3200);
  }

  /* ---- Theme Switcher ---- */
  document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      localStorage.setItem("theme", next);
      showToast(next === "dark" ? "已切换至深色外观" : "已切换至浅色外观", "info");
    });
  });

  /* ---- Floating Nav Scroll Elevation ---- */
  const onScroll = () => {
    document.body.classList.toggle("is-scrolled", window.scrollY > 10);
  };
  onScroll();
  window.addEventListener("scroll", onScroll, { passive: true });

  /* ---- Active Link Highlighting ---- */
  const path = location.pathname.replace(/\/$/, "") || "/";
  document.querySelectorAll(".nav-links a, .tabbar a, .side a, .admin-main .segmented a, .admin-main .chips a").forEach((link) => {
    const href = (link.getAttribute("href") || "").replace(/\/$/, "") || "/";
    if (href === path) {
      link.classList.add("is-active");
      link.classList.add("active");
    }
  });

  /* ---- Segmented Control Sliding Glass Indicator ---- */
  function initSegmented(container) {
    const thumb = container.querySelector(".segmented-thumb");
    if (!thumb) return;
    const items = Array.from(container.querySelectorAll(".chip"));
    if (!items.length) return;

    const place = (target, instant) => {
      if (!target) return;
      const cRect = container.getBoundingClientRect();
      const tRect = target.getBoundingClientRect();
      const x = tRect.left - cRect.left;
      const y = tRect.top - cRect.top;
      if (instant) {
        thumb.style.transition = "none";
      }
      thumb.style.width = tRect.width + "px";
      thumb.style.height = tRect.height + "px";
      thumb.style.transform = "translate3d(" + x + "px, " + (y - 4) + "px, 0)";
      container.classList.add("has-thumb");
      if (instant) {
        void thumb.offsetWidth;
        thumb.style.transition = "";
      }
    };

    const getActive = () => container.querySelector(".chip.active");
    const clearThumb = () => { container.classList.remove("has-thumb"); };
    requestAnimationFrame(() => {
      const act = getActive();
      if (act) place(act, true);
      else clearThumb();
    });

    items.forEach((item) => {
      item.addEventListener("mouseenter", () => {
        if (!reduceMotion) place(item, false);
      });
      item.addEventListener("focus", () => {
        if (!reduceMotion) place(item, false);
      });
      item.addEventListener("click", () => {
        items.forEach((el) => el.classList.remove("active"));
        item.classList.add("active");
        place(item, false);
      });
    });

    container.addEventListener("mouseleave", () => {
      const act = getActive();
      if (act) place(act, false);
      else clearThumb();
    });
    window.addEventListener("resize", () => {
      const act = getActive();
      if (act) place(act, true);
      else clearThumb();
    }, { passive: true });
  }

  document.querySelectorAll(".segmented").forEach(initSegmented);

  /* ---- Liquid Glass Modal / Sheet Controller ---- */
  let activeModal = null;
  let lastFocused = null;

  function openModal(id) {
    const modal = document.getElementById(id);
    if (!modal) return;
    lastFocused = document.activeElement;
    activeModal = modal;
    modal.hidden = false;
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        modal.classList.add("is-open");
      });
    });
    const focusTarget = modal.querySelector("[data-modal-close], button, a, input");
    if (focusTarget) focusTarget.focus();
  }

  function closeModal() {
    if (!activeModal) return;
    const closing = activeModal;
    activeModal = null;
    closing.classList.remove("is-open");
    window.setTimeout(() => {
      closing.hidden = true;
      if (lastFocused && typeof lastFocused.focus === "function") {
        lastFocused.focus();
      }
    }, reduceMotion ? 10 : 480);
  }

  document.querySelectorAll("[data-modal-open]").forEach((trigger) => {
    trigger.addEventListener("click", () => {
      openModal(trigger.getAttribute("data-modal-open"));
    });
  });

  document.querySelectorAll("[data-modal-close]").forEach((btn) => {
    btn.addEventListener("click", closeModal);
  });

  document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
    if (backdrop.parentElement !== document.body) {
      document.body.appendChild(backdrop);
    }
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) closeModal();
    });
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && activeModal) closeModal();
  });

  /* ---- Payment Option Selected Ring ---- */
  const payRadios = document.querySelectorAll('.pay-option input[type="radio"]');
  if (payRadios.length) {
    const syncPayOptions = () => {
      payRadios.forEach((radio) => {
        const card = radio.closest(".pay-option");
        if (card) card.classList.toggle("is-selected", radio.checked);
      });
    };
    syncPayOptions();
    payRadios.forEach((radio) => radio.addEventListener("change", syncPayOptions));
  }

  /* ---- Mirror Flash Messages into Liquid Glass Toasts ---- */
  document.querySelectorAll(".flash").forEach((el) => {
    const msg = (el.textContent || "").trim();
    if (!msg) return;
    const kind = el.classList.contains("error")
      ? "error"
      : el.classList.contains("warning")
        ? "warning"
        : "success";
    /* Errors and warnings stay inline so they remain readable; only short
       success confirmations move to the glass toast, so no message shows twice. */
    if (kind !== "success") return;
    if (!document.querySelector("[data-toast-stack]")) return;
    showToast(msg, kind);
    el.classList.add("is-mirrored");
  });

  /* ---- Chart Bars & Meters ---- */
  document.querySelectorAll("[data-width]").forEach((el) => {
    const value = Math.max(0, Math.min(100, Number(el.getAttribute("data-width") || 0)));
    requestAnimationFrame(() => {
      el.style.transform = "scaleX(" + value / 100 + ")";
    });
  });

  document.querySelectorAll("img").forEach((img) => {
    if (reduceMotion) return;
    img.classList.add("media-fade");
  });

  /* ---- Copy to Clipboard + Toast ---- */
  document.querySelectorAll("[data-copy]").forEach((btn) => {
    const origLabel = btn.textContent || "复制";
    btn.addEventListener("click", async () => {
      const value = btn.getAttribute("data-copy") || "";
      try {
        await navigator.clipboard.writeText(value);
        btn.textContent = "已复制";
        showToast("已复制到剪贴板", "success");
        window.setTimeout(() => { btn.textContent = origLabel; }, 1400);
      } catch (e) {
        btn.textContent = "请手动复制";
        showToast("请手动选中并复制", "warning");
        window.setTimeout(() => { btn.textContent = origLabel; }, 2200);
      }
    });
  });

  /* ---- Form Submit Loading & Double-Submit Guard ---- */
  document.querySelectorAll("form").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (typeof form.checkValidity === "function" && !form.checkValidity()) return;
      if (form.dataset.submitting === "1") {
        event.preventDefault();
        return;
      }
      form.dataset.submitting = "1";
      const buttons = form.querySelectorAll('button[type="submit"], input[type="submit"]');
      const active = event.submitter || buttons[0];
      if (active) active.classList.add("is-loading");
      window.setTimeout(() => {
        buttons.forEach((b) => { b.disabled = true; });
      }, 0);
      if (!reduceMotion) document.body.classList.add("is-loading");
    });
  });

  /* ---- Inventory Adjust Preview (设为 / 增减) ---- */
  document.querySelectorAll("form.stock-adjust").forEach((form) => {
    const mode = form.querySelector('select[name="mode"]');
    const input = form.querySelector("[data-stock-input]");
    const preview = form.querySelector("[data-stock-preview]");
    if (!mode || !input || !preview) return;
    const stock = Number(form.getAttribute("data-stock") || 0);
    const unit = form.getAttribute("data-unit") || "";
    const sync = (resetValue) => {
      if (resetValue) {
        input.value = mode.value === "set" ? String(stock) : "1";
        if (mode.value === "set") input.setAttribute("min", "0");
        else input.removeAttribute("min");
      }
      const raw = input.value.trim();
      const value = Number(raw);
      if (raw === "" || !Number.isFinite(value)) {
        preview.textContent = "";
        return;
      }
      const result = mode.value === "set" ? value : stock + value;
      preview.textContent = "→ " + result + " " + unit;
    };
    mode.addEventListener("change", () => sync(true));
    input.addEventListener("input", () => sync(false));
    sync(false);
  });

  /* ---- Payment Countdown ---- */
  const countdown = document.querySelector("[data-expires]");
  if (countdown) {
    const raw = (countdown.getAttribute("data-expires") || "").trim();
    const expires = Date.parse(raw);
    if (Number.isFinite(expires)) {
      let timer = null;
      const tick = () => {
        const left = Math.max(0, expires - Date.now());
        const m = Math.floor(left / 60000);
        const s = Math.floor((left % 60000) / 1000);
        countdown.textContent = left <= 0 ? "已过期" : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
        if (left <= 0) {
          const box = document.querySelector("[data-expired-note]");
          if (box) box.hidden = false;
          if (timer) clearInterval(timer);
        }
      };
      tick();
      timer = setInterval(tick, 1000);
    }
  }

  /* ---- View Transitions API-Aware Page Navigation ---- */
  const supportsMpaViewTransition =
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("view-transition-name: auto") &&
    "onpagereveal" in window;

  function sameOriginNav(anchor) {
    if (!anchor || anchor.target === "_blank" || anchor.hasAttribute("download")) return false;
    const href = anchor.getAttribute("href") || "";
    if (!href || href.startsWith("#") || href.startsWith("mailto:") || href.startsWith("tel:")) return false;
    if (href.includes("/export") || href.includes("/download") || href.includes("/pdf")) return false;
    try {
      const url = new URL(anchor.href, location.href);
      return url.origin === location.origin;
    } catch (e) {
      return false;
    }
  }

  document.addEventListener("click", (event) => {
    if (reduceMotion || event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (document.body.hasAttribute("data-pay-lock")) return;
    const anchor = event.target.closest("a");
    if (!sameOriginNav(anchor)) return;
    const url = new URL(anchor.href, location.href);
    if (url.pathname === location.pathname && url.search === location.search) return;

    if (supportsMpaViewTransition) {
      // Let browser's native @view-transition { navigation: auto } animate smoothly at 60fps
      return;
    }
    event.preventDefault();
    document.body.classList.add("is-leaving");
    document.body.classList.add("is-loading");
    window.setTimeout(() => { location.href = anchor.href; }, 250);
  });

  window.addEventListener("pageshow", () => {
    document.body.classList.remove("is-leaving", "is-loading");
    document.querySelectorAll("form").forEach((form) => {
      delete form.dataset.submitting;
      form.querySelectorAll('button[type="submit"], input[type="submit"]').forEach((b) => {
        b.disabled = false;
        b.classList.remove("is-loading");
      });
    });
  });

  window.addEventListener("beforeunload", (event) => {
    if (document.body.hasAttribute("data-pay-lock")) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  /* ---- Command Palette (Ctrl/Cmd + K) ---- */
  const palette = document.querySelector("[data-cmdk]");
  const paletteInput = document.querySelector("[data-cmdk-input]");
  const paletteList = document.querySelector("[data-cmdk-list]");
  let paletteIndex = 0;
  let paletteItems = [];

  function closePalette() {
    if (!palette) return;
    palette.hidden = true;
  }

  function openPalette() {
    if (!palette || !paletteInput) return;
    palette.hidden = false;
    paletteInput.value = "";
    paletteInput.focus();
    loadPalette("");
  }

  function renderPalette(results) {
    paletteItems = results || [];
    paletteIndex = 0;
    if (!paletteList) return;
    paletteList.replaceChildren();
    paletteItems.forEach((item, index) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cmdk-item" + (index === 0 ? " is-active" : "");
      btn.textContent = item.subtitle ? item.title + " · " + item.subtitle : item.title;
      btn.addEventListener("click", () => {
        location.href = item.url;
      });
      paletteList.appendChild(btn);
    });
  }

  async function loadPalette(q) {
    try {
      const resp = await fetch("/search.json?q=" + encodeURIComponent(q || ""));
      const data = await resp.json();
      renderPalette(data.results || []);
    } catch (_err) {
      renderPalette([]);
    }
  }

  document.querySelectorAll("[data-command-open]").forEach((btn) => {
    btn.addEventListener("click", openPalette);
  });
  palette?.addEventListener("click", (event) => {
    if (event.target === palette) closePalette();
  });
  paletteInput?.addEventListener("input", () => loadPalette(paletteInput.value));
  window.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (palette && !palette.hidden) closePalette();
      else openPalette();
    }
    if (!palette || palette.hidden) return;
    if (event.key === "Escape") closePalette();
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!paletteItems.length) return;
      paletteIndex = event.key === "ArrowDown"
        ? (paletteIndex + 1) % paletteItems.length
        : (paletteIndex - 1 + paletteItems.length) % paletteItems.length;
      paletteList.querySelectorAll(".cmdk-item").forEach((el, idx) => {
        el.classList.toggle("is-active", idx === paletteIndex);
      });
    }
    if (event.key === "Enter" && paletteItems[paletteIndex]) {
      event.preventDefault();
      location.href = paletteItems[paletteIndex].url;
    }
  });
})();
