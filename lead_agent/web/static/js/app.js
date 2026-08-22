(function () {
  "use strict";

  const panel = document.querySelector("[data-account-panel]");
  const toggles = Array.from(document.querySelectorAll("[data-menu-toggle]"));

  function setMenu(open) {
    if (!panel) return;
    panel.hidden = !open;
    toggles.forEach(function (toggle) {
      toggle.setAttribute("aria-expanded", String(open));
    });
    document.body.classList.toggle("menu-open", open);
  }

  toggles.forEach(function (toggle) {
    toggle.addEventListener("click", function () {
      setMenu(toggle.getAttribute("aria-expanded") !== "true");
    });
  });

  if (panel) {
    panel.addEventListener("click", function (event) {
      if (event.target === panel) setMenu(false);
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") setMenu(false);
  });

  document.body.addEventListener("htmx:responseError", function () {
    const existing = document.querySelector("[data-network-error]");
    if (existing) return;
    const notice = document.createElement("p");
    notice.dataset.networkError = "true";
    notice.setAttribute("role", "alert");
    notice.textContent = "页面更新失败，请检查网络后重试。";
    const main = document.querySelector("#main-content");
    if (main) main.prepend(notice);
  });
})();
