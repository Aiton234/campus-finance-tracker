// Draws the "expenses by category" doughnut from the JSON embedded by Django.
// Re-runs after every HTMX swap so the chart always matches the data.
// Colours come from the CSS variables --c0..--c7, so the chart, the legend dots
// and the transaction avatars always use the same colour for a category.
let expenseChart = null;
if (typeof Chart !== "undefined") Chart.defaults.font.family = "Manrope, Tenge, sans-serif";

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function formatMoney(value, currency) {
  if (currency === "USD") {
    return "$" + value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  return Math.round(value).toLocaleString("ru-RU") + " ₸";
}

function drawChart() {
  const canvas = document.getElementById("expenseChart");
  const dataEl = document.getElementById("chart-data");
  if (expenseChart) { expenseChart.destroy(); expenseChart = null; }
  if (!canvas || !dataEl || typeof Chart === "undefined") return;
  const data = JSON.parse(dataEl.textContent);
  const colors = data.colors.map((i) => cssVar("--c" + i));
  expenseChart = new Chart(canvas, {
    type: "doughnut",
    data: {
      labels: data.labels,
      datasets: [{
        data: data.values,
        backgroundColor: colors,
        borderColor: cssVar("--card"),
        borderWidth: 3,
        borderRadius: 6,
        hoverOffset: 6,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      cutout: "72%",
      animation: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? false : { duration: 500 },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: { label: (ctx) => " " + ctx.label + ": " + formatMoney(ctx.parsed, data.currency) },
        },
      },
    },
  });
}

// Confirmation for plain (non-HTMX) forms, e.g. deleting a category.
// Uses a data attribute because the CSP forbids inline onclick handlers.
document.addEventListener("submit", (event) => {
  const message = event.target.dataset && event.target.dataset.confirm;
  if (message && !window.confirm(message)) event.preventDefault();
});

// When "edit" is clicked on a phone, bring the form into view.
function focusEditForm() {
  const card = document.querySelector("#txform.editing");
  if (!card) return;
  if (window.matchMedia("(max-width: 1020px)").matches) card.scrollIntoView({ behavior: "smooth", block: "start" });
  const amount = card.querySelector("input[name=amount]");
  if (amount) amount.focus({ preventScroll: true });
}

function refresh() {
  drawChart();
  focusEditForm();
}

document.addEventListener("DOMContentLoaded", refresh);
document.body.addEventListener("htmx:afterSwap", () => {
  // Entry animations are for opening a page, not for every small update.
  document.body.classList.add("swapped");
  refresh();
});
// Redraw with the right colours when the system switches between light and dark.
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", drawChart);
