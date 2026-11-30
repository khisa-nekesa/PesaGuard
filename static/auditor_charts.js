// Draws the three charts on the Auditor dashboard.
// The numbers come from the page itself (the data-charts attribute), so this file makes no requests.
(function () {
  var holder = document.getElementById("dash-charts");
  if (!holder || typeof Chart === "undefined") {
    return;
  }
  var data = JSON.parse(holder.getAttribute("data-charts"));

  var statusColours = ["#d97706", "#2563eb", "#b42318", "#6b7280"]; // Open, Under review, Confirmed, Dismissed
  var barColour = "#1f3a5f";
  var whole = { beginAtZero: true, ticks: { precision: 0 } };

  new Chart(document.getElementById("chart-status"), {
    type: "doughnut",
    data: {
      labels: data.status.labels,
      datasets: [{ data: data.status.values, backgroundColor: statusColours }]
    },
    options: {
      maintainAspectRatio: false,
      plugins: { legend: { position: "bottom" } }
    }
  });

  new Chart(document.getElementById("chart-officer"), {
    type: "bar",
    data: {
      labels: data.officer.labels,
      datasets: [{ label: "Flags needing a decision", data: data.officer.values, backgroundColor: barColour }]
    },
    options: {
      indexAxis: "y",
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { x: whole }
    }
  });

  new Chart(document.getElementById("chart-risk"), {
    type: "bar",
    data: {
      labels: data.risk.labels,
      datasets: [{ label: "Flags", data: data.risk.values, backgroundColor: ["#d97706", "#b45309", "#b42318"] }]
    },
    options: {
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { y: whole }
    }
  });
})();