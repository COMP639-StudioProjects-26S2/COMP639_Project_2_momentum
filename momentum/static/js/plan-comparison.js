(function () {
  const preview = document.querySelector("#plan-feature-preview");
  const triggers = Array.from(document.querySelectorAll(".feature-preview-trigger"));

  if (!preview || !triggers.length) return;

  const image = preview.querySelector("img");
  const title = preview.querySelector("h3");
  const copy = preview.querySelector("p");
  const closeButton = preview.querySelector(".plan-feature-preview-close");
  let activeTrigger = null;
  let pinned = false;
  let closeTimer = null;

  // Hover previews close naturally; keyboard focus or a click pins the same
  // panel so it remains usable without relying on pointer hover.
  function clearCloseTimer() {
    if (closeTimer) window.clearTimeout(closeTimer);
    closeTimer = null;
  }

  function positionPreview(trigger) {
    const margin = 16;
    const gap = 14;
    const triggerRect = trigger.getBoundingClientRect();
    const previewRect = preview.getBoundingClientRect();
    let left = triggerRect.right + gap;

    if (left + previewRect.width > window.innerWidth - margin) {
      left = triggerRect.left - previewRect.width - gap;
    }
    if (left < margin) {
      left = Math.min(
        Math.max(margin, triggerRect.left),
        window.innerWidth - previewRect.width - margin
      );
    }

    let top = triggerRect.top - 30;
    top = Math.max(margin, Math.min(top, window.innerHeight - previewRect.height - margin));
    preview.style.left = `${Math.round(left)}px`;
    preview.style.top = `${Math.round(top)}px`;
  }

  function openPreview(trigger, shouldPin) {
    clearCloseTimer();
    if (activeTrigger && activeTrigger !== trigger) {
      activeTrigger.setAttribute("aria-expanded", "false");
    }

    activeTrigger = trigger;
    pinned = Boolean(shouldPin);
    title.textContent = trigger.dataset.previewTitle || "Feature preview";
    copy.textContent = trigger.dataset.previewCopy || "";
    image.src = trigger.dataset.previewImage || "";
    image.alt = trigger.dataset.previewAlt || "";
    preview.hidden = false;
    trigger.setAttribute("aria-expanded", "true");
    positionPreview(trigger);
  }

  function closePreview(options) {
    clearCloseTimer();
    if (activeTrigger) activeTrigger.setAttribute("aria-expanded", "false");
    preview.hidden = true;
    preview.style.left = "";
    preview.style.top = "";
    pinned = false;
    if (options && options.restoreFocus && activeTrigger) activeTrigger.focus();
    activeTrigger = null;
  }

  function scheduleClose() {
    clearCloseTimer();
    if (pinned) return;
    closeTimer = window.setTimeout(() => closePreview(), 140);
  }

  triggers.forEach((trigger) => {
    trigger.addEventListener("mouseenter", () => openPreview(trigger, false));
    trigger.addEventListener("mouseleave", scheduleClose);
    trigger.addEventListener("focus", () => openPreview(trigger, false));
    trigger.addEventListener("blur", scheduleClose);
    trigger.addEventListener("click", () => {
      if (activeTrigger === trigger && pinned) {
        closePreview({ restoreFocus: true });
      } else {
        openPreview(trigger, true);
      }
    });
  });

  preview.addEventListener("mouseenter", clearCloseTimer);
  preview.addEventListener("mouseleave", scheduleClose);
  closeButton.addEventListener("click", () => closePreview({ restoreFocus: true }));

  document.addEventListener("pointerdown", (event) => {
    if (!pinned || preview.contains(event.target) || (activeTrigger && activeTrigger.contains(event.target))) return;
    closePreview();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !preview.hidden) closePreview({ restoreFocus: true });
  });
  window.addEventListener("resize", () => {
    if (activeTrigger && !preview.hidden) positionPreview(activeTrigger);
  });
  window.addEventListener("scroll", () => {
    if (activeTrigger && !preview.hidden) positionPreview(activeTrigger);
  }, true);
}());
