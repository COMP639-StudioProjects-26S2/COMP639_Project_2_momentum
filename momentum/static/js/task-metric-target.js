(function () {
  "use strict";

  document.querySelectorAll("[data-metric-target-panel]").forEach((panel) => {
    const action = panel.querySelector("[data-metric-target-action]");
    const fields = panel.querySelector("[data-metric-target-fields]");
    const inputs = panel.querySelectorAll("[data-metric-target-input]");
    if (!action || !fields) return;

    function updateTargetFields() {
      const isSettingTarget = action.value === "set";
      fields.hidden = !isSettingTarget;
      inputs.forEach((input) => {
        input.disabled = !isSettingTarget;
        input.required = isSettingTarget && input.name !== "history_mode";
      });
    }

    action.addEventListener("change", updateTargetFields);
    updateTargetFields();
  });
}());
