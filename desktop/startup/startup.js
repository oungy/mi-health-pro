const title = document.getElementById("title");
const detail = document.getElementById("detail");
const retry = document.getElementById("retry");

function render(state) {
  title.textContent = state.title;
  detail.textContent = state.detail;
  retry.hidden = !state.retry;
}

window.desktopStartup.onState(render);
void window.desktopStartup.state().then(render);
retry.addEventListener("click", () => { void window.desktopStartup.retry(); });
