document.addEventListener("DOMContentLoaded", () => {
  const timers = document.querySelectorAll("[data-task-elapsed]");

  function elapsedLabel(startValue) {
    const startedAt = new Date(startValue);
    const elapsedSeconds = Math.max(0, Math.floor((Date.now() - startedAt.getTime()) / 1000));
    const hours = Math.floor(elapsedSeconds / 3600);
    const minutes = Math.floor((elapsedSeconds % 3600) / 60);
    const seconds = elapsedSeconds % 60;
    return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
  }

  function refreshTimers() {
    timers.forEach((timer) => {
      timer.textContent = elapsedLabel(timer.dataset.startAt);
    });
  }

  if (timers.length) {
    refreshTimers();
    window.setInterval(refreshTimers, 1000);
  }
});
