"use strict";

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".confirm-action").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
        event.preventDefault();
      }
    });
  });
});
